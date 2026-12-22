"""Agents: stored specs, and the loop that evaluates the ones in preview.

The runner is code-zone and deterministic. It reads prices, decides whether a trigger fired,
applies the caps, runs the same risk gate a clicked order meets, and journals what it *would*
have sent. It never routes, never asks for a token, and never changes an agent's state:
only the user does that, through the API.

Triggers are edge-detected: the first reading only arms, and a fire needs an earlier reading on
the other side, so an agent created while a condition already holds does not fire at once. The one
exception is an alert on your cost at the close, which speaks up the first time it holds.
Triggers run only while this process runs: the panel says so on every agent.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import threading
import time
from zoneinfo import ZoneInfo

from countersign import grammar, journal, paths
from countersign.order import gate, rules
from countersign.types import Bar, OrderIntent, Position, Quote

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
EVERY_S = 15
KEEP_LOG = 50
LOOK_S = 600            # how often to look again for a daily close that isn't out yet
_lock = threading.RLock()


# ---------------------------------------------------------------- store
def _load() -> dict:
    f = paths.agents_file()
    return json.loads(f.read_text()) if f.exists() else {"agents": []}


def _save(doc: dict) -> None:
    f = paths.agents_file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1))
    tmp.replace(f)


def list_agents() -> list[dict]:
    with _lock:
        return _load()["agents"]


def save(spec: grammar.AgentSpec) -> dict:
    """Add or replace an agent. Whatever state the spec claims, it is stored paused."""
    row = {"spec": spec.model_dump() | {"state": "paused"}, "runtime": {"fires": [], "log": []},
           "created": time.time()}
    with _lock:
        doc = _load()
        ids = {a["spec"]["id"] for a in doc["agents"]}
        base, n = row["spec"]["id"], 2
        while row["spec"]["id"] in ids:
            row["spec"]["id"] = f"{base[:36]}-{n}"
            n += 1
        doc["agents"].append(row)
        _save(doc)
    journal.write("agent_saved", agent=row["spec"]["id"], prompt=spec.prompt, spec=row["spec"])
    return row


def set_state(agent_id: str, state: str) -> dict:
    """The user's switch. paused and preview only."""
    if state not in ("paused", "preview"):
        raise ValueError("agents are paused or preview: none can be armed yet")
    with _lock:
        doc = _load()
        row = next((a for a in doc["agents"] if a["spec"]["id"] == agent_id), None)
        if row is None:
            raise KeyError(agent_id)
        row["spec"]["state"] = state
        for rt in (row["runtime"], *row["runtime"].get("symbols", {}).values()):
            rt.pop("last_relation", None)               # re-arm from the next reading
        _save(doc)
    journal.write("agent_state", agent=agent_id, state=state, by="user")
    return row


def delete(agent_id: str) -> None:
    with _lock:
        doc = _load()
        doc["agents"] = [a for a in doc["agents"] if a["spec"]["id"] != agent_id]
        _save(doc)
    journal.write("agent_deleted", agent=agent_id)


# ---------------------------------------------------------------- evaluation (pure)
def moving_average(closes: list[float], n: int, kind: str) -> float | None:
    if len(closes) < n:
        return None
    if kind == "sma":
        return sum(closes[-n:]) / n
    k, ema = 2 / (n + 1), sum(closes[:n]) / n
    for c in closes[n:]:
        ema = c * k + ema * (1 - k)
    return ema


def completed_days(bars: list[Bar], now: dt.datetime) -> list[Bar]:
    """Daily bars whose session has closed: today's bar counts only after 16:00 New York."""
    today = now.astimezone(ET).date().isoformat()
    closed = now.astimezone(ET).time() >= dt.time(16, 0)
    return [b for b in bars if str(b.time) < today or (str(b.time) == today and closed)]


def crossed(prev: str | None, cur: str, op: str) -> bool:
    if prev is None:
        return False
    if op in ("rises_above", "closes_above"):
        return prev == "below" and cur == "above"
    if op in ("drops_below", "closes_below"):
        return prev == "above" and cur == "below"
    return prev != cur                                    # crosses


def scheduled(t: grammar.ScheduleTrigger, day: dt.date) -> bool:
    """Whether `day` is one of the schedule's. A month day on a weekend moves to the Monday."""
    if day.weekday() > 4:
        return False
    if t.month_day is None:
        return grammar.DAYS[day.weekday()] in t.days
    back = 2 if day.weekday() == 0 else 0
    return any((day - dt.timedelta(days=i)).day == t.month_day for i in range(back + 1))


def last_session(now: dt.datetime) -> str:
    """The newest weekday whose 16:00 New York close has passed."""
    e = now.astimezone(ET)
    day = e.date() if e.time() >= dt.time(16, 0) else e.date() - dt.timedelta(days=1)
    while day.weekday() > 4:
        day -= dt.timedelta(days=1)
    return day.isoformat()


def cost_of(positions: list[Position], symbol: str) -> float | None:
    """Average cost per share, weighted over every account given."""
    mine = [p for p in positions if p.symbol == symbol and p.avg and p.qty]
    return sum(abs(p.qty) * p.avg for p in mine) / sum(abs(p.qty) for p in mine) if mine else None


def evaluate(spec: grammar.AgentSpec, rt: dict, market, now: dt.datetime, quotes: dict[str, Quote], positions: list[Position]) -> dict:
    """{fired, value, ref, relation, note} for a trigger on one symbol. `rt` is what earlier readings left."""
    t = spec.trigger
    if isinstance(t, grammar.MaCloseTrigger) or t.on_close:
        return _on_close(spec, rt, market, now, positions)
    ev: dict = {"fired": False, "value": None, "ref": None, "relation": None, "note": ""}
    q = quotes.get(t.symbol)
    if not q or not q.last:
        ev["note"] = f"no price for {t.symbol}"
        return ev
    if isinstance(t, grammar.PriceTrigger):
        value, ref = q.last, t.value
        label = f"{t.symbol} {value:.2f} vs {ref:g}"
    else:
        base = q.prev_close if t.basis == "prev_close" else cost_of(positions, t.symbol)
        if not base:
            ev["note"] = f"no {'prior close' if t.basis == 'prev_close' else 'cost basis'} for {t.symbol}"
            return ev
        value, ref = (q.last / base - 1) * 100, t.pct
        label = f"{t.symbol} {value:+.2f}% vs {ref:+g}%"
    rel = "above" if value > ref else "below"
    ev.update(value=round(value, 4), ref=ref, relation=rel, fired=crossed(rt.get("last_relation"), rel, t.op),
              note=label + ("" if rt.get("last_relation") else " (first reading arms)"))
    rt["last_relation"] = rel
    return ev


def _on_close(spec: grammar.AgentSpec, rt: dict, market, now: dt.datetime, positions: list[Position]) -> dict:
    """A trigger judged once per daily close. Bars are fetched when a new close is due, then every
    ten minutes until it shows up, not on every tick."""
    t = spec.trigger
    ev: dict = {"fired": False, "value": None, "ref": None, "relation": None, "note": ""}
    if rt.get("read") and (rt.get("last_day") == last_session(now) or now.timestamp() < rt.get("look_after", 0)):
        return ev | rt["read"]
    need = t.length + 1 if isinstance(t, grammar.MaCloseTrigger) else 2
    days = completed_days(market.bars(t.symbol, "D", need * 3 + 10), now)
    closes = [b.close for b in days]
    if len(closes) < need:
        ev["note"] = f"{t.symbol} has fewer than {need} closed days"
        return ev
    close, before, seen = closes[-1], closes[-2], rt.get("last_day")
    if isinstance(t, grammar.MaCloseTrigger):
        value, ref = close, moving_average(closes, t.length, t.ma)
        prev = _side(before, moving_average(closes[:-1], t.length, t.ma))
        label = f"close {close:.2f} vs {t.length}-day {t.ma.upper()} {ref:.2f}"
    elif isinstance(t, grammar.PriceTrigger):
        value, ref, prev = close, t.value, _side(before, t.value)
        label = f"close {close:.2f} vs {ref:g}"
    else:
        base = before if t.basis == "prev_close" else cost_of(positions, t.symbol)
        if not base:
            ev["note"] = f"no cost basis for {t.symbol}"
            return ev
        value, ref = (close / base - 1) * 100, t.pct
        label = f"close {value:+.2f}% vs {ref:+g}%"
        other = "above" if t.op == "drops_below" else "below"
        if t.basis == "prev_close":
            prev = other                    # every day's move stands alone
        else:
            # Bought today and already through the level tonight: an alert should say so, a ticket waits
            prev = rt.get("last_relation") or (other if spec.action.alert_only else None)
            seen = seen or spec.action.alert_only
    rel, key = _side(value, ref), str(days[-1].time)
    ev.update(value=round(value, 4), ref=round(ref, 4), relation=rel, note=f"{t.symbol} {key} {label}",
              fired=bool(seen) and rt.get("last_day") != key and crossed(prev, rel, t.op))
    rt.update(last_day=key, last_relation=rel, look_after=now.timestamp() + LOOK_S,
              read={k: ev[k] for k in ("value", "ref", "relation", "note")})
    return ev


def _side(value: float, ref: float) -> str:
    return "above" if value > ref else "below"


def shares_for(kind: str, value: float, px: float, held: float, worth: float) -> tuple[int, str]:
    """Whole shares for a size, rounded down, and how it was worked out."""
    if kind == "shares":
        return int(value), ""
    if kind == "percent_of_position":
        n = math.floor(held * value / 100 + 1e-6)
        return n, f"{value:.4g}% of the {held:g} shares held is {n}"
    dollars = value if kind == "notional" else worth * value / 100
    n = math.floor(dollars / px)
    return n, f"{f'{value:g}% of the account, ' if kind != 'notional' else ''}${dollars:,.2f} at {px:.2f} is {n} share{'s' if n != 1 else ''}"


def would_send(spec: grammar.AgentSpec, market, now: dt.datetime) -> dict:
    """The ticket the agent would stage, with the caps and the risk gate applied. Routes nothing."""
    k = spec.action.ticket
    assert k is not None
    q = market.quotes([k.symbol]).get(k.symbol)
    px = (k.limit or (q.ask if k.side == "buy" else q.bid) or q.last) if q else None
    if not px:
        return {"ok": False, "why": f"no price for {k.symbol}"}
    acct = next((a for a in market.accounts() if a.id == k.account), None)
    positions = market.positions(k.account)
    held = sum(p.qty for p in positions if p.symbol == k.symbol)
    qty, how = shares_for(k.quantity.kind, k.quantity.value, px, held, acct.value if acct else 0)
    if k.side == "sell" and (held <= 0 or qty > held):
        return {"ok": False, "why": f"{k.account} holds {max(held, 0):g} {k.symbol}" + (f", not {qty}" if held > 0 else "")}
    if qty < 1:
        return {"ok": False, "why": how or "less than one share"}
    cap = spec.caps.max_notional_per_fire
    if cap is not None and qty * px > cap:
        return {"ok": False, "why": f"{qty} x {px:.2f} = {qty * px:,.2f} is over the agent's cap of {cap:,.2f}"}
    intent = OrderIntent(text=spec.prompt, account=k.account, symbol=k.symbol, side=k.side, qty=qty,
                         type=k.order_type, limit=k.limit, tif=k.tif)
    result = gate.check(intent, rules.load(), acct, positions, q,
                        journal.orders_today(k.account), journal.orders_today(), now)
    return {"ok": result.passed, "summary": intent.describe(), "sizing": how, "intent": intent.model_dump(), "gate": result.to_dict(),
            "why": "" if result.passed else "; ".join(c.detail for c in result.checks if not c.ok)}


def step(row: dict, market, now: dt.datetime) -> list[dict]:
    """Evaluate one agent in preview. Returns its new fire records. Never touches spec.state."""
    spec, errs = grammar.validate(row["spec"])
    if spec is None:
        row["runtime"]["error"] = "; ".join(errs)
        return []
    rt, t = row["runtime"], spec.trigger
    at = now.isoformat(timespec="seconds")
    if isinstance(t, grammar.ScheduleTrigger):
        e = now.astimezone(ET)
        due = scheduled(t, e.date()) and e.strftime("%H:%M") >= t.time
        done = any(f["at"][:10] == e.date().isoformat() for f in rt.get("fires", []))
        ev = {"fired": due and not done, "value": None, "ref": None, "relation": None,
              "note": "already fired today" if due and done else "due" if due else "waiting for its day and time"}
        rt["last_check"] = {"at": at, **ev}
        return [r for r in [_fire(spec, rt, ev, market, now)] if r] if ev["fired"] else []
    positions = market.positions(getattr(t, "account", None))
    everything = t.symbol == "*"
    symbols = sorted({p.symbol for p in positions if p.asset == "stock" and p.qty > 0}) if everything else [t.symbol]
    seen = {s: rt.get("symbols", {}).get(s, {}) for s in symbols} if everything else {t.symbol: rt}
    live = not isinstance(t, grammar.MaCloseTrigger) and not t.on_close
    quotes = market.quotes(symbols) if live and symbols else {}
    out = []
    for s in symbols:
        one = spec.model_copy(update={"trigger": t.model_copy(update={"symbol": s})})
        ev = evaluate(one, seen[s], market, now, quotes, positions)
        if ev["fired"] and (rec := _fire(one, rt, ev, market, now, s if everything else None)):
            out.append(rec)
    if everything:
        rt["symbols"] = seen
        ev = {"fired": bool(out), "value": None, "ref": None, "relation": None,
              "note": f"{len(symbols)} holding{'s' if len(symbols) != 1 else ''} checked" if symbols else "you hold no stocks"}
    rt["last_check"] = {"at": at, **ev}
    return out


def _fire(spec: grammar.AgentSpec, rt: dict, ev: dict, market, now: dt.datetime, symbol: str | None = None) -> dict | None:
    """Apply mode and caps to a fired trigger, and record it. `symbol`: which holding, for a trigger on all of them."""
    fires = rt.setdefault("fires", [])
    today = now.astimezone(ET).date().isoformat()
    fires_today = sum(1 for f in fires if f["at"][:10] == today and f.get("counted", True))
    rec: dict = {"at": now.astimezone(ET).isoformat(timespec="seconds"), "value": ev["value"], "note": ev["note"]}
    if symbol:
        rec["symbol"] = symbol
    if spec.mode == "once" and any(f.get("counted", True) and f.get("symbol") == symbol for f in fires):
        return None
    if fires_today >= spec.caps.max_fires_per_day:
        rec.update(counted=False, result="capped", why=f"already fired {fires_today} of {spec.caps.max_fires_per_day} today")
    elif spec.action.alert_only:
        rec.update(result="alert")
    else:
        w = would_send(spec, market, now)
        rec.update(result="would_send" if w["ok"] else "blocked", **{k: v for k, v in w.items() if k != "ok"})
    fires.append(rec)
    rt["log"] = (rt.get("log", []) + [rec])[-KEEP_LOG:]
    journal.write("agent_preview", agent=spec.id, prompt=spec.prompt, **{k: v for k, v in rec.items() if k != "at"})
    return rec


class Runner:
    """Background loop. Halt stops evaluation; only the user's switch starts or stops an agent."""

    def __init__(self, market, notify, every_s: float = EVERY_S):
        self.market, self.notify, self.every_s = market, notify, every_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="agents")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.every_s):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 — one bad read must not stop the loop
                log.exception("agent tick failed")

    def tick(self, now: dt.datetime | None = None) -> list[dict]:
        if rules.halted():
            return []
        now = now or dt.datetime.now(dt.timezone.utc)
        fired = []
        with _lock:
            doc = _load()
            for row in doc["agents"]:
                if row["spec"].get("state") != "preview":
                    continue
                try:
                    recs = step(row, self.market, now)
                    row["runtime"].pop("error", None)
                except Exception as e:  # noqa: BLE001
                    row["runtime"]["error"] = str(e)[:200]
                    continue
                fired += [{"agent": row["spec"]["id"], "name": row["spec"]["name"], **rec} for rec in recs]
            _save(doc)
        for f in fired:
            self.notify({"kind": "agent", "title": f"Agent {f['name']}",
                         "text": f.get("summary") and f"Would have sent: {f['summary']}" or f.get("why") or f["note"],
                         "result": f["result"]})
        return fired
