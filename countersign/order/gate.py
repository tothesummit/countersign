"""The risk gate: a pure function. Same intent, rules and account in, same answer out.

Checks fail an order; cautions only flag it. A closing order (a sell or cover no larger than
the position) skips the size, symbol and per-day caps, so a cap can never trap you in a
position. Halt blocks everything. No model is involved, and nothing here talks
to a broker: the caller passes in everything the gate needs.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from countersign import options
from countersign.order.rules import for_account
from countersign.types import Account, Bracket, OptionIntent, OptionQuote, OrderIntent, Position, Quote

ET = ZoneInfo("America/New_York")
FAT_FINGER = 0.03       # a limit this far through the market is probably a typo


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class GateResult:
    passed: bool
    checks: list[Check]
    cautions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"passed": self.passed, "checks": [c.__dict__ for c in self.checks], "cautions": self.cautions}


def entry_price(intent: OrderIntent, q: Quote) -> float | None:
    """The price the order most likely fills at, for sizing and caps."""
    side = q.ask if intent.buying else q.bid
    if intent.type == "oco":            # it closes near here; the target and stop are where it might go
        return side or q.last
    return intent.limit or intent.stop or side or q.last


def _standing(intent: OrderIntent | OptionIntent, rules: dict, account: Account | None) -> list[Check]:
    """What every order must pass, closing or not."""
    g = rules["global"]
    return [Check("halt", not g["halt"], "Halted: " + (g.get("halt_reason") or "cleared only by hand") if g["halt"] else "Not halted"),
            Check("account", account is not None, "Known account" if account else f"Unknown account {intent.account}")]


def _opening(intent: OrderIntent | OptionIntent, rules: dict, account: Account | None, amount: float | None, what: str, unknown: str,
             orders_today: int, orders_today_all: int) -> list[Check]:
    """Symbol lists, the size cap and the daily caps: what an order that isn't purely closing must also pass."""
    acct, g, sym = for_account(rules, intent.account), rules["global"], intent.symbol
    allow, deny = [s.upper() for s in acct["allow"]], [s.upper() for s in acct["deny"]]
    listed = "is on this account's deny list" if sym in deny else "is not on this account's allow list" if allow and sym not in allow else None
    cap, per = acct["max_order_pct_of_account"], acct["max_orders_per_day"]
    if amount is None:
        size = Check("size", False, unknown)
    elif account and account.value > 0:
        pct = amount / account.value * 100
        size = Check("size", pct <= cap, f"{what}{pct:.1f}% of the account (cap {cap:g}%)")
    else:
        size = Check("size", False, "The account's value is unknown, so the size cap can't be checked")
    return [Check("symbol", not listed, f"{sym} {listed}" if listed else "Symbol allowed"), size,
            Check("orders_today", orders_today < per, f"{orders_today} of {per} orders today in this account"),
            Check("orders_today_all", orders_today_all < g["max_orders_per_day"],
                  f"{orders_today_all} of {g['max_orders_per_day']} orders today across accounts")]


def check(intent: OrderIntent, rules: dict, account: Account | None, positions: list[Position],
          quote: Quote, orders_today: int, orders_today_all: int, now: dt.datetime | None = None, replacing: bool = False) -> GateResult:
    checks = _standing(intent, rules, account)
    held = sum(p.qty for p in positions if p.account == intent.account and p.symbol == intent.symbol)
    closing = (intent.side == "sell" and 0 < intent.qty <= held) or (intent.side == "buy_to_cover" and 0 < intent.qty <= -held)
    if closing:
        checks.append(Check("closing", True, "Closes part or all of a position: size, symbol and daily caps don't apply"))
    else:
        px = entry_price(intent, quote)
        checks += _opening(intent, rules, account, px * intent.qty if px else None, "",
                           f"No price for {intent.symbol}, so the order's size can't be checked", orders_today, orders_today_all)
    # Some brokers turn "sell more than you hold" into a short. Moving a bracket's exit before its entry fills is fine.
    if not replacing and (wrong := _wrong_way(intent, held)):
        checks.append(Check("holding", False, wrong))
    return GateResult(all(c.ok for c in checks), checks, cautions(intent, quote, positions, now))


def _wrong_way(intent: OrderIntent, held: float) -> str | None:
    """A side that would quietly do something other than its name."""
    s, sym = intent.side, intent.symbol
    if s == "sell" and intent.qty > max(held, 0):
        return f"You hold {max(held, 0):g} {sym}. To open a short, choose Sell short"
    if s == "buy_to_cover" and intent.qty > max(-held, 0):
        return f"You are short {max(-held, 0):g} {sym}. To open a long, choose Buy"
    if s == "sell_short" and held > 0:
        return f"You hold {held:g} {sym}. Sell those first"
    if s == "buy" and held < 0:
        return f"You are short {-held:g} {sym}. Choose Buy to cover"
    return None


def option_risk(intent: OptionIntent, positions: list[Position], net: float, resting: dict[str, float] | None = None) -> tuple[float | None, int, int]:
    """(the most the order's opening legs can lose, uncovered calls now, uncovered calls after).

    Losing is measured at expiry, in dollars, for the whole order; None is no limit. Short calls that
    shares or calls you hold stand behind aren't counted as open-ended. `resting` is contracts your
    working orders would add, so two orders can't both lean on the same 100 shares.
    """
    mine = [p for p in positions if p.account == intent.account and (p.underlying or p.symbol) == intent.symbol]
    held = {p.symbol: p.qty for p in mine if p.asset == "option"}
    shares = sum(p.qty for p in mine if p.asset == "stock")
    for s, q in (resting or {}).items():
        held[s] = held.get(s, 0) + q
    after = dict(held)
    for x in intent.legs:
        after[x.symbol] = after.get(x.symbol, 0) + options.sign(x) * x.ratio * intent.qty
    bare, bare_after = options.uncovered_calls(held, shares), options.uncovered_calls(after, shares)
    opens = [x for x in intent.legs if x.action.endswith("open")]
    if not opens:
        return 0.0, bare, bare_after
    covered = bare_after <= bare
    # Calls you hold cover a new short call only up to their own strike, so test the price there too
    also = tuple(c.strike for s, q in held.items() if q > 0 for c in [options.parse(s)] if c.right == "C") if shares < options.MULT else ()
    loss = options.worst(opens, net, also, covered)
    return None if loss is None else loss * intent.qty, bare, bare_after


def check_option(intent: OptionIntent, rules: dict, account: Account | None, positions: list[Position], quotes: dict[str, OptionQuote],
                 spot: float | None, orders_today: int, orders_today_all: int, now: dt.datetime | None = None,
                 resting: dict[str, float] | None = None) -> GateResult:
    """The same gate for an options order. Size is the most it can lose, not what it costs."""
    checks = _standing(intent, rules, account)
    held = {p.symbol: p.qty for p in positions if p.account == intent.account and p.asset == "option"}
    for x in intent.legs:
        have, want = held.get(x.symbol, 0), x.ratio * intent.qty
        name = options.parse(x.symbol).name
        if x.action == "sell_to_close" and have < want or x.action == "buy_to_close" and -have < want:
            checks.append(Check("holding", False, f"Closing {want} {name}, but you {'hold' if x.action[0] == 's' else 'are short'} {max(0, have if x.action[0] == 's' else -have):g}"))
        if x.action == "sell_to_open" and have > 0 or x.action == "buy_to_open" and have < 0:
            checks.append(Check("holding", False, f"You're {'long' if have > 0 else 'short'} {abs(have):g} {name}: close that first"))
    net = intent.limit if intent.limit is not None else market_price(intent, quotes)
    if intent.closing:
        _, bare, after = option_risk(intent, positions, 0, resting)
        checks.append(Check("closing", True, "Closes contracts you hold: size, symbol and daily caps don't apply"))
    else:
        loss, bare, after = option_risk(intent, positions, net or 0, resting)
        checks += _opening(intent, rules, account, loss if net is not None else None, "Can lose ",
                           "No limit on what this can lose" if net is not None else "No price on every leg, so the loss can't be worked out",
                           orders_today, orders_today_all)
    checks.append(Check("coverage", after <= bare, f"Leaves {after} short call{'s' if after != 1 else ''} with no shares or longer-dated call behind "
                        f"{'them' if after != 1 else 'it'}: the loss has no limit" if after > bare else "No new uncovered calls"))
    return GateResult(all(c.ok for c in checks), checks, _option_cautions(intent, quotes, spot, net, now))


def market_price(intent: OptionIntent, quotes: dict[str, OptionQuote]) -> float | None:
    """The net price that should fill now: buy at each ask, sell at each bid. None without both sides of every leg."""
    total = 0.0
    for x in intent.legs:
        q = quotes.get(x.symbol)
        if q is None or q.bid is None or not q.ask:
            return None
        total += x.ratio * (q.ask if options.sign(x) > 0 else -q.bid)
    return round(total, 4)


def _option_cautions(intent: OptionIntent, quotes: dict[str, OptionQuote], spot: float | None, net: float | None, now: dt.datetime | None) -> list[str]:
    out: list[str] = []
    today = (now or dt.datetime.now(ET)).astimezone(ET).date()
    cs = [(x, options.parse(x.symbol)) for x in intent.legs]
    soon = min(c.expiry for _, c in cs)
    if soon < today:
        out.append("A leg has already expired")
    elif (soon - today).days <= 1 and not intent.closing:
        out.append(f"Expires {'today' if soon == today else 'tomorrow'}")
    market = market_price(intent, quotes)
    mids = [quotes[x.symbol].mark for x in intent.legs if x.symbol in quotes]
    if market is None:
        out.append("At least one leg has no live bid and ask")
    else:
        mid = sum(options.sign(x) * x.ratio * (m or 0) for x, m in zip(intent.legs, mids))
        gross = sum(x.ratio * (m or 0) for x, m in zip(intent.legs, mids))
        if market - mid > max(0.1, gross * 0.1):
            out.append(f"Wide market: filling now costs {market - mid:.2f} a share more than the middle")
        if intent.limit is not None and intent.limit > market + max(0.05, abs(market) * FAT_FINGER):
            out.append(f"The price gives away {intent.limit - market:.2f} a share: {_side(market)} should fill now")
    if intent.type == "market":
        out.append("A market order on options can fill far from the middle")
    for x, c in cs:
        if x.action == "sell_to_open" and c.right == "P":
            out.append(f"You may have to buy {x.ratio * intent.qty * options.MULT:,} {intent.symbol} at {c.strike:g} (${c.strike * x.ratio * intent.qty * options.MULT:,.0f})")
        if x.action == "sell_to_open" and spot and (spot > c.strike if c.right == "C" else spot < c.strike):
            out.append(f"The {c.strike:g} {'call' if c.right == 'C' else 'put'} you're selling is already in the money: it can be assigned any day")
    if len({c.expiry for _, c in cs}) > 1 and not intent.closing:
        out.append("The legs expire on different days: the profit curve after the first is an estimate")
    if outside_hours(now) and intent.type == "market":
        out.append("The market is closed")
    return out


def _side(v: float) -> str:
    return f"{'paying' if v >= 0 else 'collecting'} {abs(v):.2f}"


def cautions(intent: OrderIntent, q: Quote, positions: list[Position], now: dt.datetime | None = None) -> list[str]:
    """What looks like a typo against the live quote and what the account holds."""
    out: list[str] = []
    buy = intent.buying
    held = sum(p.qty for p in positions if p.account == intent.account and p.symbol == intent.symbol)
    if intent.type == "limit" and buy and q.ask and intent.limit and intent.limit > q.ask * (1 + FAT_FINGER):
        out.append(f"Limit {intent.limit:g} is {intent.limit / q.ask - 1:.1%} above the ask {q.ask:g}")
    if intent.type == "limit" and not buy and q.bid and intent.limit and intent.limit < q.bid * (1 - FAT_FINGER):
        out.append(f"Limit {intent.limit:g} is {1 - intent.limit / q.bid:.1%} below the bid {q.bid:g}")
    if intent.stop and q.last and (intent.stop <= q.last if buy else intent.stop >= q.last):
        out.append(f"Stop {intent.stop:g} is already through the last price {q.last:g}: it fires at once")
    if intent.type == "stop_limit" and intent.limit and intent.stop and (intent.limit < intent.stop if buy else intent.limit > intent.stop):
        out.append("The limit is on the wrong side of the stop, so it may trigger without filling")
    if intent.side == "sell" and intent.qty > max(held, 0):
        out.append(f"You hold {max(held, 0):g} {intent.symbol} in this account")
    if intent.side == "buy_to_cover" and intent.qty > max(-held, 0):
        out.append(f"You are short {max(-held, 0):g} {intent.symbol} in this account")
    if intent.trail and intent.trail_unit == "value" and q.last and intent.trail >= q.last:
        out.append(f"The trail of {intent.trail:g} is more than the price {q.last:g}")
    if intent.type == "oco" and intent.limit and q.last and (q.last >= intent.limit if not buy else q.last <= intent.limit):
        out.append(f"The target {intent.limit:g} is already through the last price {q.last:g}: it fills at once")
    calls = -sum(p.qty for p in positions if p.account == intent.account and p.underlying == intent.symbol and p.qty < 0 and options.parse(p.symbol).right == "C")
    if intent.side == "sell" and calls and held - intent.qty < calls * options.MULT:
        out.append(f"These shares may be covering {calls:g} short call{'s' if calls != 1 else ''}. Buy the calls back first")
    ref = entry_price(intent, q)
    for _, b in intent.exits if ref else []:
        long = intent.side == "buy"
        if b.stop and (b.stop >= ref if long else b.stop <= ref):
            out.append(f"The attached stop {b.stop:g} is already through the price {ref:g}: it fires as soon as the entry fills")
        if b.target and (b.target <= ref if long else b.target >= ref):
            out.append(f"The target {b.target:g} is already through the price {ref:g}: it fills as soon as the entry does")
    if intent.opening and not all(b.stop for _, b in intent.exits or [(0, Bracket())]):
        out.append("No stop attached")
    if intent.type == "market" and intent.tif != "close" and outside_hours(now):
        out.append("The market is closed: a market order waits for the next open and fills at whatever it opens at")
    return out


def outside_hours(now: dt.datetime | None = None) -> bool:
    e = (now or dt.datetime.now(ET)).astimezone(ET)
    return e.weekday() > 4 or not dt.time(9, 30) <= e.time() < dt.time(16, 0)
