"""Shared, inert data types. Imported by both zones, so nothing here can reach a broker."""
from __future__ import annotations

import time
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from countersign import options

Side = Literal["buy", "sell", "sell_short", "buy_to_cover"]
OrderType = Literal["market", "limit", "stop", "stop_limit", "trailing_stop", "oco"]
Tif = Literal["day", "gtc", "close"]         # close: the closing auction
Action = Literal["buy_to_open", "sell_to_open", "buy_to_close", "sell_to_close"]
SYMBOL = r"^[A-Z][A-Z0-9./]{0,9}$"


def new_id(prefix: str) -> str:
    """Sortable enough for a journal: millisecond time, then randomness."""
    return f"{prefix}_{int(time.time() * 1000):x}{uuid.uuid4().hex[:8]}"


class Bracket(BaseModel):
    """Exits attached to an opening order. Both are prices; either may be absent, not both."""
    model_config = ConfigDict(frozen=True)
    stop: float | None = Field(None, gt=0)
    target: float | None = Field(None, gt=0)


class Exit(Bracket):
    """One further stop / target pair, for part of the order."""
    qty: int = Field(gt=0)


class OrderIntent(BaseModel):
    """What the user asked for, with every field explicit. Routes nothing by itself.

    `source` has exactly one legal value. Content the program reads (news, pages, model
    output about the world) has no way to produce one: the API builds intents only from
    what the front-end sends, and stamps `text` with what the user typed or clicked.
    """
    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=lambda: new_id("int"))
    source: Literal["user"] = "user"
    text: str = Field(min_length=1, max_length=500)
    account: str
    symbol: str = Field(pattern=SYMBOL)
    side: Side
    qty: int = Field(gt=0)
    type: OrderType = "market"
    limit: float | None = Field(None, gt=0)
    stop: float | None = Field(None, gt=0)
    trail: float | None = Field(None, gt=0)
    trail_unit: Literal["percent", "value"] = "percent"
    tif: Tif = "day"
    session: Literal["regular", "extended"] = "regular"
    bracket: Bracket | None = None
    scale: tuple[Exit, ...] = Field((), max_length=2)       # the bracket covers whatever these leave

    @model_validator(mode="after")
    def _prices_match_type(self) -> OrderIntent:
        need_limit = self.type in ("limit", "stop_limit", "oco")
        need_stop = self.type in ("stop", "stop_limit", "oco")
        if need_limit != (self.limit is not None):
            raise ValueError(f"a {self.type} order " + ("needs a limit price" if need_limit else "takes no limit price"))
        if need_stop != (self.stop is not None):
            raise ValueError(f"a {self.type} order " + ("needs a stop price" if need_stop else "takes no stop price"))
        if (self.type == "trailing_stop") != (self.trail is not None):
            raise ValueError("a trailing stop needs a distance" if self.trail is None else "only a trailing stop takes a trail")
        if self.trail and self.trail_unit == "percent" and self.trail >= 100:
            raise ValueError("a trailing stop must be under 100%")
        if self.session == "extended" and self.type != "limit":
            raise ValueError("extended hours takes limit orders only")
        if self.type == "oco":
            if self.side not in ("sell", "buy_to_cover"):
                raise ValueError("a stop-and-target pair closes a position: sell or buy to cover")
            if (self.limit > self.stop) != (self.side == "sell"):
                raise ValueError(f"the target {self.limit:g} and stop {self.stop:g} are on the wrong sides of each other")
        if self.tif == "close" and (self.type not in ("market", "limit") or self.session != "regular" or self.bracket):
            raise ValueError("the closing auction takes plain market and limit orders only")
        if self.scale and (not self.bracket or sum(x.qty for x in self.scale) >= self.qty):
            raise ValueError("scaled exits must add up to less than the order, with a bracket for the rest")
        if self.bracket:
            if self.side not in ("buy", "sell_short"):
                raise ValueError("a bracket attaches to an opening order (buy or sell short)")
            if self.bracket.stop is None and self.bracket.target is None:
                raise ValueError("a bracket needs a stop, a target or both")
            if self.session != "regular":
                raise ValueError("a bracket needs a regular-session order")
            entry, sign = self.limit or self.stop, (1 if self.side == "buy" else -1)
            for _, b in self.exits:
                if b.stop is None and b.target is None:
                    raise ValueError("every scaled exit needs a stop, a target or both")
                if entry and b.stop and sign * (entry - b.stop) <= 0:
                    raise ValueError(f"the stop {b.stop:g} is not {'below' if sign > 0 else 'above'} the entry {entry:g}")
                if entry and b.target and sign * (b.target - entry) <= 0:
                    raise ValueError(f"the target {b.target:g} is not {'above' if sign > 0 else 'below'} the entry {entry:g}")
        return self

    @property
    def exits(self) -> list[tuple[int, Bracket]]:
        """Every attached stop / target pair with the shares it covers."""
        if not self.bracket:
            return []
        return [(self.qty - sum(x.qty for x in self.scale), self.bracket), *((x.qty, x) for x in self.scale)]

    @property
    def opening(self) -> bool:
        return self.side in ("buy", "sell_short")

    @property
    def buying(self) -> bool:
        return self.side in ("buy", "buy_to_cover")

    def describe(self) -> str:
        p = money
        at = {"market": "at market", "limit": f"limit {p(self.limit or 0)}", "stop": f"stop {p(self.stop or 0)}",
              "stop_limit": f"stop {p(self.stop or 0)} limit {p(self.limit or 0)}",
              "oco": f"at target {p(self.limit or 0)} or stop {p(self.stop or 0)}, whichever comes first",
              "trailing_stop": f"trailing stop {self.trail or 0:g}{'%' if self.trail_unit == 'percent' else ''}"}[self.type]
        tail = "".join((f"; {n} with" if self.scale else ",") + " and".join(
            f" {k} {p(v)}" for k, v in (("stop", b.stop), ("target", b.target)) if v) for n, b in self.exits)
        when = {"gtc": "GTC", "day": "day", "close": "at the close"}[self.tif] + (", extended hours" if self.session == "extended" else "")
        return f"{self.side.replace('_', ' ').capitalize()} {self.qty} {self.symbol} {at}{tail} ({when})"


class Leg(BaseModel):
    """One option contract in an order."""
    model_config = ConfigDict(frozen=True)
    symbol: str
    action: Action
    ratio: int = Field(1, ge=1, le=10)

    @model_validator(mode="after")
    def _is_option(self) -> Leg:
        options.parse(self.symbol)
        return self


class OptionIntent(BaseModel):
    """One to four option legs at one net price per share: above zero you pay, below you collect."""
    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=lambda: new_id("int"))
    source: Literal["user"] = "user"
    text: str = Field(min_length=1, max_length=500)
    account: str
    symbol: str = Field(pattern=SYMBOL)         # the underlying: what allow and deny lists read
    legs: tuple[Leg, ...] = Field(min_length=1, max_length=4)
    qty: int = Field(gt=0, le=10_000)
    type: Literal["limit", "market"] = "limit"
    limit: float | None = None
    tif: Literal["day", "gtc"] = "day"

    @model_validator(mode="after")
    def _legs_fit(self) -> OptionIntent:
        if len({x.symbol for x in self.legs}) != len(self.legs):
            raise ValueError("the same contract is in two legs")
        if any(not options.belongs(options.parse(x.symbol).root, self.symbol) for x in self.legs):
            raise ValueError(f"every leg must be an option on {self.symbol}")
        if (self.type == "limit") != (self.limit is not None):
            raise ValueError("a limit order needs a net price" if self.limit is None else "a market order takes no price")
        if len(self.legs) == 1 and self.limit is not None and (self.limit <= 0 if self.legs[0].action.startswith("buy") else self.limit >= 0):
            raise ValueError("buying one contract costs money and selling one collects it: check the price")
        return self

    @property
    def closing(self) -> bool:
        return all(x.action.endswith("close") for x in self.legs)

    def describe(self) -> str:
        one = len(self.legs) == 1
        verb = self.legs[0].action.replace("_", " ").capitalize() if one else "Close" if self.closing else \
            "Trade" if any(x.action.endswith("close") for x in self.legs) else "Open"
        at = "at market" if self.limit is None else "even" if self.limit == 0 else \
            f"{'pay' if self.limit > 0 else 'collect'} {money(abs(self.limit))}"
        return f"{verb} {self.qty} {options.describe(self.legs)}, {at} ({'GTC' if self.tif == 'gtc' else 'day'})"


Intent = OrderIntent | OptionIntent


def money(v: float) -> str:
    return f"{v:.2f}" if v >= 1 else f"{v:.4f}".removesuffix("00")


class OptionQuote(BaseModel):
    symbol: str
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    volume: float | None = None
    open_interest: float | None = None
    iv: float | None = None             # 0.25 is 25%
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None

    @property
    def mark(self) -> float | None:
        return round((self.bid + self.ask) / 2, 4) if self.bid is not None and self.ask else self.last


class Chain(BaseModel):
    """One expiry's contracts. Each row is a strike; a side the broker doesn't list is None."""
    symbol: str
    expiry: str
    spot: float | None = None
    rows: list[tuple[float, OptionQuote | None, OptionQuote | None]] = []       # strike, call, put


class Quote(BaseModel):
    symbol: str
    last: float | None = None
    bid: float | None = None
    ask: float | None = None
    bid_size: float | None = None
    ask_size: float | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    prev_close: float | None = None
    volume: float | None = None
    change_pct: float | None = None
    at: float | None = None             # unix seconds


class Bar(BaseModel):
    time: int | str                     # unix seconds intraday, ISO date daily
    open: float
    high: float
    low: float
    close: float
    volume: float = 0


class Account(BaseModel):
    id: str                             # "<broker>:<label>", the key rules.yaml uses
    label: str                          # what the user sees; never a full account number
    value: float = 0
    cash: float = 0
    buying_power: float = 0
    day_pnl: float | None = None
    paper: bool = False


class Position(BaseModel):
    account: str
    symbol: str
    qty: float
    avg: float | None = None
    value: float = 0
    day_pnl: float | None = None
    asset: Literal["stock", "option"] = "stock"
    underlying: str | None = None       # options only
    price: float | None = None          # what one share is worth now

    @property
    def mult(self) -> int:
        return options.MULT if self.asset == "option" else 1


class OrderLeg(BaseModel):
    symbol: str
    action: Action
    ratio: int = 1
    fill_price: float | None = None


class Order(BaseModel):
    id: str
    account: str
    symbol: str
    side: Side
    qty: float
    filled: float = 0
    type: OrderType
    limit: float | None = None
    stop: float | None = None
    trail: float | None = None
    tif: str = "day"
    status: Literal["working", "pending", "filled", "canceled", "rejected", "expired", "replaced"]
    fill_price: float | None = None
    parent: str | None = None
    group: str | None = None            # one-cancels-other pairs placed together share this
    legs: list[OrderLeg] = []           # an options order: symbol is the underlying, limit is the signed net price
    desc: str | None = None             # an options order in words
    cancelable: bool = True
    entered: float | None = None
    why: str | None = None


class Listing(BaseModel):
    """A symbol search hit."""
    symbol: str
    name: str = ""


class Headline(BaseModel):
    """News to look at. Nothing here can become an order: no order or model code reads this type."""
    at: float | None = None
    text: str
    source: str = ""
    url: str | None = Field(None, pattern=r"^https?://")


class Depth(BaseModel):
    symbol: str
    bids: list[tuple[float, float]] = []
    asks: list[tuple[float, float]] = []


class BrokerPreview(BaseModel):
    """What the broker says about an order before it exists. Places nothing."""
    local_only: bool = False            # True when the broker has no preview endpoint
    rejects: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []
    commission: float | None = None
    order_value: float | None = None


class OrderAck(BaseModel):
    order_id: str | None
    status: str = "accepted"
    detail: str = ""


class Capabilities(BaseModel):
    order_types: list[OrderType]
    brackets: bool = True
    extended_hours: bool = True
    broker_preview: bool = False
    depth: bool = False
    replace: bool = True
    fractional: bool = False
    on_close: bool = True
    scaled_exits: bool = False
    options: bool = False
    news: bool = False


class AuthStatus(BaseModel):
    ok: bool
    detail: str = ""
    expires_at: float | None = None     # unix seconds; Schwab's refresh token
    warn: bool = False                  # under 24h left
