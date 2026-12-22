"""Schwab order payloads, as pure functions: build, rebuild, change and read back.

What Schwab needs and won't say plainly:
- Prices go as strings, two decimals from $1 up, four below.
- A bracket is orderStrategyType TRIGGER with the exits as children; a stop plus a target is
  an OCO child holding both.
- An order with children can't be replaced ("replacing order cannot have child orders"): it is
  cancelled, confirmed gone, then placed again. needs_place_again() says when.
- Moving a stop-limit keeps the limit's distance from the stop.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from countersign import options
from countersign.types import BrokerPreview, Intent, OptionIntent, Order, OrderLeg

ENDED = {"FILLED", "CANCELED", "EXPIRED", "REJECTED", "REPLACED"}
WORKING = {"WORKING", "QUEUED", "ACCEPTED", "PENDING_ACTIVATION", "AWAITING_CONDITION", "AWAITING_MANUAL_REVIEW",
           "PENDING_ACKNOWLEDGEMENT", "NEW", "PENDING_REPLACE", "PENDING_CANCEL", "AWAITING_STOP_CONDITION",
           "AWAITING_RELEASE_TIME", "PENDING_RECALL", "AWAITING_UR_OUT"}
SIDE = {"buy": "BUY", "sell": "SELL", "sell_short": "SELL_SHORT", "buy_to_cover": "BUY_TO_COVER"}
SIDE_BACK = {v: k for k, v in SIDE.items()}
TYPE = {"market": "MARKET", "limit": "LIMIT", "stop": "STOP", "stop_limit": "STOP_LIMIT", "trailing_stop": "TRAILING_STOP"}
TYPE_BACK = {v: k for k, v in TYPE.items()} | {"MARKET_ON_CLOSE": "market", "LIMIT_ON_CLOSE": "limit"}
COMPLEX = {"single": "NONE", "vertical": "VERTICAL", "calendar": "CALENDAR", "diagonal": "DIAGONAL", "straddle": "STRADDLE",
           "strangle": "STRANGLE", "butterfly": "BUTTERFLY", "condor": "CONDOR", "iron condor": "IRON_CONDOR"}


def px(v: float) -> str:
    return f"{v:.2f}" if v >= 1 else f"{v:.4f}"


def stock(symbol: str) -> str:
    """Schwab writes share classes with a slash: BRK/B, not BRK.B."""
    return symbol.replace(".", "/")


def plain(symbol: str) -> str:
    """Back from Schwab's spelling to ours, so a holding and an order on it match."""
    return symbol.replace("/", ".")


def _leg(symbol: str, side: str, qty: int) -> dict:
    return {"instruction": side, "quantity": qty, "instrument": {"symbol": stock(symbol), "assetType": "EQUITY"}}


def _single(symbol: str, side: str, qty: int, order_type: str, duration: str, session: str = "NORMAL") -> dict:
    return {"orderType": order_type, "session": session, "duration": duration, "orderStrategyType": "SINGLE",
            "orderLegCollection": [_leg(symbol, side, qty)]}


def padded(symbol: str) -> str:
    """Schwab writes option symbols with the root padded to six characters."""
    c = options.parse(symbol)
    return f"{c.root:<6}{c.symbol[len(c.root):]}"


def _exit_pair(symbol: str, side: str, qty: int, target: float | None, stop: float | None, duration: str) -> dict:
    """A target and / or stop. Both together are one OCO order."""
    kids = []
    if target:
        kids.append(_single(symbol, side, qty, "LIMIT", duration) | {"price": px(target)})
    if stop:
        kids.append(_single(symbol, side, qty, "STOP", duration) | {"stopPrice": px(stop)})
    return {"orderStrategyType": "OCO", "childOrderStrategies": kids} if len(kids) == 2 else kids[0]


def option_payload(i: OptionIntent) -> dict:
    """One leg is priced plainly. More legs go at a net debit, a net credit or even, always unsigned."""
    one = len(i.legs) == 1
    kind = "MARKET" if i.limit is None else "LIMIT" if one else "NET_DEBIT" if i.limit > 0 else "NET_CREDIT" if i.limit < 0 else "NET_ZERO"
    p = {"orderType": kind, "session": "NORMAL", "duration": "GOOD_TILL_CANCEL" if i.tif == "gtc" else "DAY", "orderStrategyType": "SINGLE",
         "complexOrderStrategyType": COMPLEX.get(options.kind(i.legs), "CUSTOM"),
         "orderLegCollection": [{"instruction": x.action.upper(), "quantity": x.ratio * i.qty,
                                 "instrument": {"symbol": padded(x.symbol), "assetType": "OPTION"}} for x in i.legs]}
    if i.limit is not None:
        p["price"] = f"{abs(i.limit):.2f}"
    return p


def build_payload(i: Intent) -> dict:
    """An intent as Schwab's order JSON, brackets included."""
    if isinstance(i, OptionIntent):
        return option_payload(i)
    duration = "GOOD_TILL_CANCEL" if i.tif == "gtc" else "DAY"
    session = "SEAMLESS" if i.session == "extended" else "NORMAL"
    if i.type == "oco":
        return _exit_pair(i.symbol, SIDE[i.side], i.qty, i.limit, i.stop, duration)
    p = _single(i.symbol, SIDE[i.side], i.qty, TYPE[i.type] + ("_ON_CLOSE" if i.tif == "close" else ""), duration, session)
    if i.limit is not None:
        p["price"] = px(i.limit)
    if i.stop is not None:
        p["stopPrice"] = px(i.stop)
    if i.trail is not None:
        p |= {"stopPriceLinkBasis": "BID" if i.side == "sell" else "ASK",
              "stopPriceLinkType": "PERCENT" if i.trail_unit == "percent" else "VALUE", "stopPriceOffset": i.trail}
    if i.bracket:
        exit_side = "SELL" if i.side == "buy" else "BUY_TO_COVER"
        p |= {"orderStrategyType": "TRIGGER", "childOrderStrategies": [
            _exit_pair(i.symbol, exit_side, n, b.target, b.stop, "GOOD_TILL_CANCEL") for n, b in i.exits]}
    return p


def rebuild(o: dict) -> dict:
    """A resting order as the payload that would place it again, children included."""
    out = {k: o[k] for k in ("orderType", "session", "duration", "orderStrategyType", "complexOrderStrategyType",
                             "stopPriceLinkBasis", "stopPriceLinkType", "stopPriceOffset") if k in o}
    for k in ("price", "stopPrice"):
        if o.get(k):
            out[k] = px(float(o[k]))
    legs = [{"instruction": x["instruction"], "quantity": x["quantity"],
             "instrument": {"symbol": x["instrument"]["symbol"], "assetType": x["instrument"]["assetType"]}}
            for x in o.get("orderLegCollection") or []]
    if legs:
        out["orderLegCollection"] = legs
    if o.get("childOrderStrategies"):
        out["childOrderStrategies"] = [rebuild(c) for c in o["childOrderStrategies"]]
    return out


def changed_payload(o: dict, price: float | None, qty: int | None) -> dict:
    """The same order at a new price and / or size. A stop-limit's limit keeps its distance from the stop."""
    p = rebuild(o)
    if price:
        if p.get("stopPrice"):
            if p.get("price"):
                p["price"] = px(price + float(p["price"]) - float(p["stopPrice"]))
            p["stopPrice"] = px(price)
        elif p.get("price"):
            p["price"] = px(price)
        else:
            raise ValueError("A market order has no price to move")

    def resize(x: dict) -> None:
        for leg in x.get("orderLegCollection") or []:
            leg["quantity"] = qty
        for c in x.get("childOrderStrategies") or []:
            resize(c)
    if qty:
        resize(p)
    return p


def needs_place_again(payload: dict) -> bool:
    """Schwab refuses to replace an order that has children: cancel, confirm, place again."""
    return bool(payload.get("childOrderStrategies"))


def find(o: dict, order_id: str) -> dict | None:
    if str(o.get("orderId")) == order_id:
        return o
    return next((hit for c in o.get("childOrderStrategies") or [] if (hit := find(c, order_id))), None)


def fill_price(o: dict) -> float | None:
    legs = [x for act in o.get("orderActivityCollection") or [] for x in act.get("executionLegs") or []]
    qty = sum(x.get("quantity", 0) for x in legs)
    return round(sum(x.get("price", 0) * x.get("quantity", 0) for x in legs) / qty, 4) if qty else None


def _status(st: str) -> str:
    if st in ENDED:
        return {"FILLED": "filled", "CANCELED": "canceled", "EXPIRED": "expired", "REJECTED": "rejected",
                "REPLACED": "replaced"}[st]
    return "pending" if st == "AWAITING_PARENT_ORDER" else "working"


def _option_order(o: dict, account: str, parent: str | None) -> Order:
    raw, qty = o["orderLegCollection"], float(o.get("quantity") or 0)
    filled = {x.get("legId"): x.get("price") for act in o.get("orderActivityCollection") or [] for x in act.get("executionLegs") or []}
    qty = qty or min(float(x["quantity"]) for x in raw)
    legs = [OrderLeg(symbol=options.parse(x["instrument"]["symbol"]).symbol, action=x["instruction"].lower(),
                     ratio=max(1, round(float(x["quantity"]) / qty)), fill_price=filled.get(x.get("legId"))) for x in raw]
    t, net = o.get("orderType", ""), o.get("price")
    credit = t == "NET_CREDIT" or (len(legs) == 1 and legs[0].action.startswith("sell"))
    spent = [options.sign(x) * x.ratio * x.fill_price for x in legs if x.fill_price is not None]
    entered = o.get("enteredTime")
    return Order(id=str(o.get("orderId")), account=account, symbol=plain(raw[0]["instrument"].get("underlyingSymbol") or options.parse(legs[0].symbol).root),
                 side="sell" if credit else "buy", qty=qty, filled=float(o.get("filledQuantity") or 0),
                 type="market" if t == "MARKET" else "limit", limit=None if net is None else -float(net) if credit else float(net),
                 tif="gtc" if o.get("duration") == "GOOD_TILL_CANCEL" else "day", status=_status(o.get("status", "")),
                 fill_price=round(sum(spent), 4) if len(spent) == len(legs) else None, parent=parent, legs=legs, desc=options.describe(legs),
                 cancelable=bool(o.get("cancelable")), why=o.get("statusDescription"),
                 entered=dt.datetime.strptime(entered, "%Y-%m-%dT%H:%M:%S%z").timestamp() if entered else None)


def flatten(o: dict, account: str, parent: str | None = None, group: str | None = None) -> list[Order]:
    """One row per order, bracket children after their parent; OCO wrappers are skipped."""
    rows: list[Order] = []
    legs = o.get("orderLegCollection") or []
    if legs and all(x["instrument"].get("assetType") == "OPTION" for x in legs):
        rows.append(_option_order(o, account, parent))
    elif legs and legs[0]["instrument"].get("assetType") in ("EQUITY", "COLLECTIVE_INVESTMENT"):
        leg = legs[0]
        st = o.get("status", "")
        t = TYPE_BACK.get(o.get("orderType", ""), "market")
        entered = o.get("enteredTime")
        rows.append(Order(
            id=str(o.get("orderId")), account=account, symbol=plain(leg["instrument"]["symbol"]),
            side=SIDE_BACK.get(leg["instruction"], "buy"), qty=float(leg.get("quantity") or 0),
            filled=float(o.get("filledQuantity") or 0), type=t,
            limit=float(o["price"]) if o.get("price") is not None else None,
            stop=float(o["stopPrice"]) if o.get("stopPrice") is not None else None,
            trail=float(o["stopPriceOffset"]) if o.get("stopPriceOffset") is not None else None,
            tif="close" if o.get("orderType", "").endswith("_ON_CLOSE") else "gtc" if o.get("duration") == "GOOD_TILL_CANCEL" else "day",
            status=_status(st), fill_price=fill_price(o), parent=parent, group=group, cancelable=bool(o.get("cancelable")),
            entered=dt.datetime.strptime(entered, "%Y-%m-%dT%H:%M:%S%z").timestamp() if entered else None,
            why=o.get("statusDescription")))
    me = str(o.get("orderId")) if legs else parent
    for c in o.get("childOrderStrategies") or []:
        rows += flatten(c, account, me, str(o.get("orderId")) if not legs and not parent else None)
    return rows


def _messages(rows: Any) -> list[str]:
    return [str(r.get("activityMessage") or r.get("message") or r) if isinstance(r, dict) else str(r) for r in rows or []]


def parse_preview(d: dict) -> BrokerPreview:
    """Schwab previewOrder → rejects, warnings and notes. Rejects block the token."""
    bal, val = d.get("orderBalance") or {}, d.get("orderValidationResult") or {}
    fee = (d.get("commissionAndFee") or {}).get("commission") or {}
    total = None
    try:
        total = sum(float(v.get("value", 0)) for leg in fee.get("commissionLegs", [])
                    for v in leg.get("commissionValues", []))
    except (TypeError, ValueError, AttributeError):
        total = None
    return BrokerPreview(local_only=False, rejects=_messages(val.get("rejects")), warnings=_messages(val.get("warns")),
                         notes=_messages(val.get("alerts")) + _messages(val.get("reviews")),
                         commission=total, order_value=bal.get("orderValue"))
