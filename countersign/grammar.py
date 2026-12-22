"""The public agent grammar: what a standing instruction can say, as data.

An agent is a trigger plus an action plus caps. The model writes one at authoring time; code
validates it here and evaluates it in countersign.agents. Inert: imports nothing that can trade.

Triggers (each has "type")
  price      {symbol, op: rises_above|drops_below|crosses, value, on_close: false}
  ma_close   {symbol, ma: sma|ema, length: N, op: closes_above|closes_below, account?}
             the daily close against its N-day moving average
  pct_move   {symbol, basis: prev_close|cost_basis, op: rises_above|drops_below, pct, on_close: false, account?}
             pct is signed: -8 means 8% below the basis
  schedule   {days: [mon..fri], time: "HH:MM"}  New York time
             or {month_day: 1 to 28, time}: that day of every month, or the next weekday after it

  on_close true: judged once a day on the daily close ("closes below 500"); false: on any price.
  symbol "*" on ma_close and pct_move: every stock the user holds, each on its own. Alerts only.
  account on a trigger: look at that account's holdings and cost only. Left out: every account.

Action
  alert_only true                      tell the user; no ticket
  ticket     {account, symbol, side: buy|sell, quantity: {kind, value},
              order_type: market|limit, limit?, tif: day|gtc}
  quantity kind: shares | notional (dollars) | percent_of_position (sells: 50 is half of what the
  account holds when it fires) | percent_of_account (buys: percent of that account's value when it fires)

Caps (required)
  max_fires_per_day  N
  max_notional_per_fire  dollars (every buy needs one; a sell can't be more than the account holds)

mode: once | whenever. state: paused | preview. New agents start paused; none can be armed.
"""
from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SYMBOL = r"^[A-Z][A-Z0-9./]{0,9}$"
SYMBOL_OR_HELD = SYMBOL[:-1] + r"$|^\*$"          # "*": every stock the user holds
DAYS = ("mon", "tue", "wed", "thu", "fri")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PriceTrigger(_Strict):
    type: Literal["price"]
    symbol: str = Field(pattern=SYMBOL)
    op: Literal["rises_above", "drops_below", "crosses"]
    value: float = Field(gt=0)
    on_close: bool = False


class MaCloseTrigger(_Strict):
    type: Literal["ma_close"]
    symbol: str = Field(pattern=SYMBOL_OR_HELD)
    ma: Literal["sma", "ema"] = "sma"
    length: int = Field(ge=2, le=400)
    op: Literal["closes_above", "closes_below"]
    account: str | None = None


class PctMoveTrigger(_Strict):
    type: Literal["pct_move"]
    symbol: str = Field(pattern=SYMBOL_OR_HELD)
    basis: Literal["prev_close", "cost_basis"] = "prev_close"
    op: Literal["rises_above", "drops_below"]
    pct: float = Field(ge=-100, le=1000)
    on_close: bool = False
    account: str | None = None


class ScheduleTrigger(_Strict):
    type: Literal["schedule"]
    days: list[Literal["mon", "tue", "wed", "thu", "fri"]] = []
    month_day: int | None = Field(None, ge=1, le=28)
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")

    @model_validator(mode="after")
    def _one(self) -> ScheduleTrigger:
        if bool(self.days) == (self.month_day is not None):
            raise ValueError("a schedule has either days of the week or a month_day")
        return self


Trigger = Annotated[PriceTrigger | MaCloseTrigger | PctMoveTrigger | ScheduleTrigger, Field(discriminator="type")]


class Quantity(_Strict):
    kind: Literal["shares", "notional", "percent_of_position", "percent_of_account"]
    value: float = Field(gt=0)

    @model_validator(mode="after")
    def _percent(self) -> Quantity:
        if self.kind.startswith("percent") and self.value > 100:
            raise ValueError("a percent can't be over 100")
        return self


class TicketTemplate(_Strict):
    account: str = Field(min_length=1)
    symbol: str = Field(pattern=SYMBOL)
    side: Literal["buy", "sell"]
    quantity: Quantity
    order_type: Literal["market", "limit"] = "market"
    limit: float | None = Field(None, gt=0)
    tif: Literal["day", "gtc"] = "day"

    @model_validator(mode="after")
    def _limit(self) -> TicketTemplate:
        if (self.order_type == "limit") != (self.limit is not None):
            raise ValueError("a limit ticket needs a limit price, and only a limit ticket takes one")
        if self.quantity.kind == {"buy": "percent_of_position", "sell": "percent_of_account"}[self.side]:
            raise ValueError("percent_of_position sizes a sell, percent_of_account sizes a buy")
        return self


class Action(_Strict):
    alert_only: bool = False
    ticket: TicketTemplate | None = None

    @model_validator(mode="after")
    def _one(self) -> Action:
        if self.alert_only == (self.ticket is not None):
            raise ValueError("an action is either alert_only or a ticket, not both or neither")
        return self


class Caps(_Strict):
    max_fires_per_day: int = Field(1, ge=1, le=20)
    max_notional_per_fire: float | None = Field(None, gt=0)


class AgentSpec(_Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")
    name: str = Field(min_length=1, max_length=60)
    prompt: str = Field(min_length=1, max_length=500)       # the user's words, verbatim
    trigger: Trigger
    mode: Literal["once", "whenever"] = "once"
    action: Action
    caps: Caps = Caps()
    state: Literal["paused", "preview"] = "paused"

    @model_validator(mode="after")
    def _caps(self) -> AgentSpec:
        t = self.action.ticket
        if t and t.side == "buy" and self.caps.max_notional_per_fire is None:
            raise ValueError("a buy needs caps.max_notional_per_fire")
        if t and getattr(self.trigger, "symbol", None) == "*":
            raise ValueError("a trigger on everything you hold can only alert")
        if t and t.quantity.kind == "notional" and self.caps.max_notional_per_fire is not None \
                and t.quantity.value > self.caps.max_notional_per_fire:
            raise ValueError("the ticket's notional is over caps.max_notional_per_fire")
        return self


def validate(doc: dict) -> tuple[AgentSpec | None, list[str]]:
    """(spec, []) or (None, errors). The errors go back to the model once, verbatim."""
    if not isinstance(doc, dict):
        return None, ["the spec must be a JSON object"]
    if doc.get("state") == "armed":
        return None, ["agents can't be armed yet: use paused or preview"]
    try:
        return AgentSpec.model_validate(doc), []
    except ValidationError as e:
        return None, [f"{'.'.join(str(x) for x in err['loc']) or 'spec'}: {err['msg']}" for err in e.errors()]


def describe(spec: AgentSpec) -> str:
    """One plain sentence, for the panel and the journal."""
    t = spec.trigger
    what = "anything you hold" if getattr(t, "symbol", "") == "*" else getattr(t, "symbol", "")
    if getattr(t, "account", None):
        what += f" in {t.account}"
    op = getattr(t, "op", "").replace("_", " ")
    if getattr(t, "on_close", False):
        op = {"rises above": "closes above", "drops below": "closes below", "crosses": "closes across"}[op]
    if isinstance(t, PriceTrigger):
        when = f"{what} {op} {t.value:g}"
    elif isinstance(t, MaCloseTrigger):
        when = f"{what} {op} its {t.length}-day {t.ma.upper()}"
    elif isinstance(t, PctMoveTrigger):
        basis = "the prior close" if t.basis == "prev_close" else "your cost"
        if (t.pct < 0) == (t.op == "drops_below") and t.pct:
            verb = "closes" if t.on_close else "falls" if t.pct < 0 else "rises"
            when = f"{what} {verb} {abs(t.pct):g}% {'below' if t.pct < 0 else 'above'} {basis}"
        else:
            when = f"{what} {op} {t.pct:+g}% from {basis}"
    elif t.month_day:
        when = f"On day {t.month_day} of every month (or the next weekday) at {t.time} New York time"
    else:
        when = f"Every {', '.join(d.capitalize() for d in t.days)} at {t.time} New York time"
    if spec.action.alert_only:
        then = "alert you"
    else:
        k = spec.action.ticket
        assert k is not None
        v = k.quantity.value
        size = {"shares": f"{v:g} shares of", "notional": f"${v:,.0f} of", "percent_of_position": f"{v:.4g}% of your",
                "percent_of_account": f"{v:g}% of the account's value in"}[k.quantity.kind]
        px = f" limit {k.limit:g}" if k.limit else " at market"
        then = f"stage a ticket to {k.side} {size} {k.symbol}{px} in {k.account}"
    every = "each time" if spec.mode == "whenever" else "once per holding" if what.startswith("anything") else "once"
    return f"{'' if isinstance(t, ScheduleTrigger) else 'When '}{when}, {then} ({every}, at most {spec.caps.max_fires_per_day}/day)."


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:30].strip("-") or "agent"
    return s if len(s) > 1 else f"{s}-agent"
