"""The order path: intent → gate → broker preview → one-use token → send → journal.

preview_*() describe an action and hand back a token; send() spends the token and is the only
code that calls Adapter.place() or replace(). Every step is journalled under one ticket id.
"""
from __future__ import annotations

import time

from countersign import journal, options
from countersign.broker.base import Adapter, AuthExpired, BrokerError, OrderRefused
from countersign.order import approve, gate, rules
from countersign.order.approve import TOKEN_S, ApprovedTicket, Pending
from countersign.types import Account, Bracket, Intent, Leg, OptionIntent, OrderAck, OrderIntent, new_id


class Refused(Exception):
    """An order the path won't take. `status` is the HTTP code the API answers with."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _account(adapter: Adapter, account: str) -> Account | None:
    return next((a for a in adapter.accounts() if a.id == account), None)


def _numbers(intent: OrderIntent, px: float | None, last: float | None, acct: Account | None) -> dict:
    """What the ticket shows: total, cash after, loss at stop, stop distance. A new position's stop is
    measured from its entry; a stop on something held, from the last price."""
    value = round((px or 0) * intent.qty, 2)
    stops = [(n, b.stop) for n, b in intent.exits if b.stop] or (
        [(intent.qty, intent.stop)] if not intent.opening and intent.type in ("stop", "oco") else [])
    out = {"price": px, "value": value, "cash_after": None, "loss_at_stop": None, "stop_distance": None,
           "pct_of_account": round(value / acct.value * 100, 2) if acct and acct.value else None}
    if acct:
        out["cash_after"] = round(acct.cash - value if intent.buying else acct.cash + value, 2)
    start = px if intent.opening else last or px
    if stops and start:
        out["loss_at_stop"] = round(sum(abs(start - s) * n for n, s in stops), 2)
        out["stop_distance"] = round(max(abs(start - s) for _, s in stops) / start * 100, 2)
    return out


def _option_numbers(adapter: Adapter, i: OptionIntent, acct: Account | None, quotes: dict, spot: float | None, positions: list, resting: dict) -> dict:
    """What the ticket shows for options: cost, the most it can make and lose, break-evens, chance."""
    net = i.limit if i.limit is not None else gate.market_price(i, quotes)
    out = {"price": net, "value": None, "cash_after": None, "loss_at_stop": None, "stop_distance": None, "pct_of_account": None, "option": None}
    if net is None:
        return out
    value = round(net * options.MULT * i.qty, 2)
    out |= {"value": value, "cash_after": round(acct.cash - value, 2) if acct else None}
    if not i.closing:
        loss = gate.option_risk(i, positions, net, resting)[0]
        out["pct_of_account"] = round(loss / acct.value * 100, 2) if loss is not None and acct and acct.value else None
        ivs = {s: q.iv for s, q in quotes.items() if q.iv}
        a = options.analyze(i.legs, i.qty, net, spot, ivs) if spot and len(ivs) == len(i.legs) else {}
        out["option"] = {"max_loss": loss, "max_gain": None if (g := options.best(i.legs, net)) is None else round(g * i.qty, 2),
                         "breakevens": a.get("breakevens", []), "chance": a.get("chance")}
    return out


def _resting_shorts(adapter: Adapter, intent: OptionIntent, replaces: str | None) -> dict[str, float]:
    """Contracts that working orders selling calls on this underlying would add if they filled."""
    out: dict[str, float] = {}
    for o in adapter.orders(intent.account):
        if o.id == replaces or o.symbol != intent.symbol or o.status not in ("working", "pending"):
            continue
        if any(x.action == "sell_to_open" and options.parse(x.symbol).right == "C" for x in o.legs):
            for x in o.legs:
                out[x.symbol] = out.get(x.symbol, 0) + options.sign(x) * x.ratio * (o.qty - o.filled)
    return out


def _option_gate(adapter: Adapter, intent: OptionIntent, replaces: str | None = None):
    acct = _account(adapter, intent.account)
    quotes = adapter.option_quotes([x.symbol for x in intent.legs])
    stock = adapter.quotes([intent.symbol]).get(intent.symbol)
    positions = adapter.positions(intent.account)
    spot = stock.last if stock else None
    resting = _resting_shorts(adapter, intent, replaces)
    result = gate.check_option(intent, rules.load(), acct, positions, quotes, spot,
                               journal.orders_today(intent.account), journal.orders_today(), resting=resting)
    return acct, result, _option_numbers(adapter, intent, acct, quotes, spot, positions, resting)


def _gate(adapter: Adapter, intent: OrderIntent, replacing: bool = False):
    acct = _account(adapter, intent.account)
    quote = adapter.quotes([intent.symbol]).get(intent.symbol)
    if quote is None or not (quote.last or quote.bid or quote.ask):
        raise Refused(400, f"No quote for {intent.symbol}")
    result = gate.check(intent, rules.load(), acct, adapter.positions(intent.account), quote,
                        journal.orders_today(intent.account), journal.orders_today(), replacing=replacing)
    return acct, result, _numbers(intent, gate.entry_price(intent, quote), quote.last, acct)


def _answer(adapter: Adapter, ticket: str, kind: str, intent: Intent, result, pv, summary: str, numbers: dict, **held) -> dict:
    blocked = not result.passed or bool(pv.rejects)
    token = None if blocked else approve.hold(Pending(ticket_id=ticket, kind=kind, account=intent.account,
                                                      intent=intent, summary=summary, at=0, **held))
    journal.write("previewed", ticket=ticket, kind=kind, account=intent.account, summary=summary,
                  gate=result.to_dict(), broker=pv.model_dump(), numbers=numbers, offered=token is not None)
    return {"ticket": ticket, "kind": kind, "token": token, "expires_s": TOKEN_S, "summary": summary,
            "intent": intent.model_dump(), "gate": result.to_dict(), "broker": pv.model_dump(), **numbers,
            "execution": rules.execution_on(intent.account), "broker_name": adapter.name}


def preview_new(adapter: Adapter, intent: OrderIntent) -> dict:
    can = adapter.capabilities()
    if intent.scale and not can.scaled_exits:
        raise Refused(400, f"{adapter.name} takes one stop and target per order. Use a single bracket, or split the entry.")
    return _preview(adapter, intent, _gate)


def preview_option(adapter: Adapter, intent: OptionIntent) -> dict:
    if not adapter.capabilities().options:
        raise Refused(400, f"{adapter.name} options aren't supported")
    return _preview(adapter, intent, _option_gate)


def _preview(adapter: Adapter, intent: Intent, gated) -> dict:
    ticket = new_id("tkt")
    journal.write("intent", ticket=ticket, text=intent.text, source=intent.source, intent=intent.model_dump())
    acct, result, numbers = gated(adapter, intent)
    try:
        pv = adapter.preview(intent)
    except BrokerError as e:
        raise Refused(502, f"{adapter.name} preview failed: {e}")
    return _answer(adapter, ticket, "new", intent, result, pv, f"{intent.describe()} in {_label(acct, intent)}", numbers)


def preview_change(adapter: Adapter, account: str, order_id: str, price: float | None, qty: int | None, text: str) -> dict:
    """Move or resize a working order. A stop-limit's limit keeps its distance from the stop. An
    options order's price is its signed net."""
    rows = adapter.orders(account)
    o = next((x for x in rows if x.id == order_id), None)
    if not o or o.status not in ("working", "pending"):
        raise Refused(409, "That order is no longer working")
    if o.filled:
        raise Refused(409, "That order is part filled. Cancel what is left and place a new one.")
    if o.type == "trailing_stop":
        raise Refused(400, "A trailing stop moves by itself. Cancel it and place a new one to change the distance.")
    if price is None and not qty:
        raise Refused(400, "Nothing to change")
    if o.legs:
        return _change_option(adapter, o, price, qty, text)
    if price is not None and price <= 0:
        raise Refused(400, "A price must be above zero")
    if qty and sum(x.parent == o.id for x in rows) > 2:
        raise Refused(400, "That order has scaled exits. Cancel it and place a new one to change its size.")
    limit, stop = o.limit, o.stop
    if price:
        if o.stop is not None:
            if o.limit is not None:
                limit = round(price + o.limit - o.stop, 4)
            stop = price
        elif o.limit is not None:
            limit = price
        else:
            raise Refused(400, "A market order has no price to move")
    try:
        intent = OrderIntent(text=text, account=account, symbol=o.symbol, side=o.side, qty=qty or int(o.qty),
                             type=o.type, limit=limit, stop=stop, tif=o.tif if o.tif in ("gtc", "close") else "day")
    except ValueError as e:
        raise Refused(400, str(e))
    ticket = new_id("tkt")
    journal.write("intent", ticket=ticket, text=text, source="user", intent=intent.model_dump(), replaces=order_id)
    acct, result, numbers = _gate(adapter, intent, replacing=True)
    pv = adapter.preview(intent)
    if o.side in ("sell", "buy_to_cover") and o.stop and stop and (stop < o.stop if o.side == "sell" else stop > o.stop):
        result.cautions.append("This loosens a protective stop")
    was = " ".join(x for x in (f"stop {o.stop:g}" if o.stop else "", f"limit {o.limit:g}" if o.limit else "") if x)
    summary = f"Change {o.side.replace('_', ' ')} {o.symbol} {was} → {intent.describe()} in {_label(acct, intent)}"
    return _answer(adapter, ticket, "replace", intent, result, pv, summary, numbers, replaces=order_id)


def _change_option(adapter: Adapter, o, price: float | None, qty: int | None, text: str) -> dict:
    try:
        intent = OptionIntent(text=text, account=o.account, symbol=o.symbol, legs=tuple(Leg(symbol=x.symbol, action=x.action, ratio=x.ratio) for x in o.legs),
                              qty=qty or int(o.qty), limit=o.limit if price is None else price, tif="gtc" if o.tif == "gtc" else "day")
    except ValueError as e:
        raise Refused(400, str(e))
    ticket = new_id("tkt")
    journal.write("intent", ticket=ticket, text=text, source="user", intent=intent.model_dump(), replaces=o.id)
    acct, result, numbers = _option_gate(adapter, intent, replaces=o.id)
    pv = adapter.preview(intent)
    return _answer(adapter, ticket, "replace", intent, result, pv, f"Change working order → {intent.describe()} in {_label(acct, intent)}",
                   numbers, replaces=o.id)


def preview_flatten(adapter: Adapter, account: str, symbol: str, text: str) -> dict:
    held = sum(p.qty for p in adapter.positions(account) if p.symbol == symbol and p.asset == "stock")
    if not held:
        raise Refused(400, f"No {symbol} in this account")
    intent = OrderIntent(text=text, account=account, symbol=symbol, side="sell" if held > 0 else "buy_to_cover",
                         qty=int(abs(held)), type="market")
    ticket = new_id("tkt")
    journal.write("intent", ticket=ticket, text=text, source="user", intent=intent.model_dump(), flatten=True)
    acct, result, numbers = _gate(adapter, intent)
    resting = [o.id for o in adapter.orders(account) if o.symbol == symbol and o.status == "working" and not o.parent and not o.legs]
    pv = adapter.preview(intent)
    first = f"Cancel {len(resting)} resting order{'s' if len(resting) != 1 else ''}, then " if resting else ""
    summary = f"{first}{intent.describe()} in {_label(acct, intent)}"
    return _answer(adapter, ticket, "flatten", intent, result, pv, summary[0].upper() + summary[1:], numbers)


def _label(acct: Account | None, intent: Intent) -> str:
    return acct.label if acct else intent.account


def require_send_allowed(account: str) -> None:
    if rules.halted():
        raise Refused(423, "Countersign is halted. Nothing sends until you clear the halt by hand.")
    if not rules.execution_on(account):
        raise Refused(423, "Execution is off for this account. Turn it on in the account menu, then send.")


def send(adapter: Adapter, token: str) -> dict:
    p = approve.peek(token)
    if p is None:
        raise Refused(409, "That preview expired, was replaced or was already sent. Preview again.")
    require_send_allowed(p.account)
    try:
        t = approve.redeem(token)
    except approve.TokenExpired as e:
        raise Refused(409, str(e))
    journal.write("approved", ticket=t.ticket_id, account=t.account, kind=t.kind, token_hash=t.token_hash,
                  text=t.intent.text, intent=t.intent.model_dump())
    try:
        ack = _route(adapter, t)
    except OrderRefused as e:
        journal.write_after("refused", ticket=t.ticket_id, account=t.account, error=str(e)[:300])
        raise Refused(502, f"{adapter.name} refused it: {str(e)[:250]}")
    except AuthExpired as e:
        # A login that failed can't have carried an order, but a flatten or a change may already have cancelled one
        event = "refused" if t.kind == "new" else "unclear"
        journal.write_after(event, ticket=t.ticket_id, account=t.account, error=str(e)[:300])
        raise Refused(502, f"Not sent: {str(e)[:250]}" + ("" if t.kind == "new" else " Check working orders: one may already be cancelled."))
    except Exception as e:  # noqa: BLE001 — a timeout may still have reached the broker
        journal.write_after("unclear", ticket=t.ticket_id, account=t.account, error=str(e)[:300])
        raise Refused(502, f"{adapter.name} did not confirm it: {str(e)[:250]}. Check working orders before trying again.")
    journal.write_after("sent", ticket=t.ticket_id, account=t.account, order_id=ack.order_id, status=ack.status,
                        detail=ack.detail, summary=t.intent.describe())
    return {"ticket": t.ticket_id, "order_id": ack.order_id, "status": ack.status, "detail": ack.detail,
            "summary": t.intent.describe()}


def _route(adapter: Adapter, t: ApprovedTicket):
    if t.kind == "new":
        return adapter.place(t)
    if t.kind == "replace":
        return adapter.replace(t)
    # flatten: cancel what rests, see it gone, then close. The size is read again after the
    # cancels, and never exceeds what was approved.
    rest = [o for o in adapter.orders(t.account)
            if o.symbol == t.intent.symbol and o.status == "working" and not o.parent and not o.legs]
    for o in rest:
        # a broker may drop the other half of a pair along with this one
        if not adapter.cancel(t.account, o.id) and not o.group:
            raise BrokerError(f"the broker refused to cancel order {o.id}, so nothing was sold")
    for _ in range(10):
        if not any(o.status == "working" and o.symbol == t.intent.symbol and not o.parent and not o.legs
                   for o in adapter.orders(t.account)):
            break
        time.sleep(0.5)
    else:
        raise BrokerError("resting orders are still working after the cancel, so nothing was sold")
    held = sum(p.qty for p in adapter.positions(t.account) if p.symbol == t.intent.symbol)
    if not held or (held > 0) != (t.intent.side == "sell"):
        return OrderAck(order_id=None, status="nothing to do", detail="the position closed while this was on screen")
    try:
        return adapter.place(approve.narrow(t, int(abs(held))) if abs(held) < t.intent.qty else t)
    except BrokerError as e:
        if not rest:
            raise
        raise type(e)(f"{e}. Your resting {t.intent.symbol} orders, stops included, were already cancelled") from None


def cancel(adapter: Adapter, account: str, order_id: str, text: str) -> dict:
    require_send_allowed(account)
    ok = adapter.cancel(account, order_id)
    journal.write_after("cancel", account=account, order_id=order_id, ok=ok, text=text)
    if not ok:
        raise Refused(502, f"{adapter.name} refused the cancel. It may have filled already.")
    return {"ok": True}


def cancel_all(adapter: Adapter, account: str, symbol: str | None, text: str) -> dict:
    require_send_allowed(account)
    rows = [o for o in adapter.orders(account) if o.status in ("working", "pending") and not o.parent
            and (not symbol or o.symbol == symbol)]
    n = sum(1 for o in rows if adapter.cancel(account, o.id))
    journal.write_after("cancel_all", account=account, symbol=symbol, cancelled=n, text=text)
    return {"cancelled": n}


def parse_bracket(stop: float | None, target: float | None) -> Bracket | None:
    return Bracket(stop=stop, target=target) if stop or target else None
