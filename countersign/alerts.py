"""Alerts on price, session VWAP, the day's move, a drawn line or any formula, checked by this process every few seconds, plus fill and reject notices.

An alert fires once on a cross (the first reading only arms) and then stays in the list as
fired until the user re-arms or removes it. Notices go to the page and, best effort, to the
desktop.
"""
from __future__ import annotations

import json
import logging
import platform
import shutil
import subprocess
import threading
import time
from typing import Literal

from pydantic import BaseModel, Field

from countersign import bars, formula, journal, paths
from countersign.types import SYMBOL, Bar, OrderLeg, new_id

log = logging.getLogger(__name__)
EVERY_S = 5
KEEP_FIRED = 50
_lock = threading.RLock()


class NewAlert(BaseModel):
    symbol: str = Field(pattern=SYMBOL)
    kind: Literal["price", "vwap", "move", "line", "formula"]
    op: Literal["above", "below", "cross"] = "cross"
    value: float | None = None                         # a price, or a percent for "move"
    tf: str = "D"                                      # line and formula
    formula: str = Field("", max_length=2000)
    line: list[tuple[int | str, float]] = []           # two (bar time, price) points
    note: str = Field("", max_length=200)


def _load() -> list[dict]:
    f = paths.alerts_file()
    return json.loads(f.read_text()) if f.exists() else []


def _save(rows: list[dict]) -> None:
    fired = sorted((r for r in rows if r.get("fired_at")), key=lambda r: r["fired_at"])[-KEEP_FIRED:]
    f = paths.alerts_file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps([r for r in rows if not r.get("fired_at")] + fired, indent=1))
    tmp.replace(f)


def list_alerts() -> list[dict]:
    with _lock:
        return _load()


def add(a: NewAlert) -> dict:
    if a.kind == "price" and a.value is None:
        raise ValueError("a price alert needs a price")
    if a.kind == "price" and a.value <= 0:
        raise ValueError("a price must be above zero")
    if a.kind == "move" and not a.value:
        raise ValueError("a move alert needs a percent, like 3 or -3")
    if a.kind in ("line", "formula"):
        bars.minutes_of(a.tf)
    if a.kind == "line" and (len(a.line) != 2 or a.line[0][0] == a.line[1][0]):
        raise ValueError("a line alert needs two points at different times")
    if a.kind == "formula":
        formula.check(a.formula)
    row = a.model_dump() | {"id": new_id("alr"), "created": time.time(), "fired_at": None, "last_relation": None}
    with _lock:
        rows = _load()
        rows.append(row)
        _save(rows)
    return row


def remove(alert_id: str) -> None:
    with _lock:
        _save([r for r in _load() if r["id"] != alert_id])


def rearm(alert_id: str, value: float | None = None) -> None:
    """Watch again, optionally at a new price or percent."""
    with _lock:
        rows = _load()
        for r in rows:
            if r["id"] == alert_id:
                r.update(fired_at=None, last_relation=None)
                if value is not None and r["kind"] in ("price", "move"):
                    r["value"] = value
        _save(rows)


def session_vwap(bars: list[Bar]) -> float | None:
    """VWAP of the latest session: the bars after the last gap of more than an hour."""
    start = 0
    for i in range(1, len(bars)):
        if int(bars[i].time) - int(bars[i - 1].time) > 3600:
            start = i
    pv = vol = 0.0
    for b in bars[start:]:
        pv += (b.high + b.low + b.close) / 3 * b.volume
        vol += b.volume
    return pv / vol if vol else None


def _same(stored: dict, checked: dict) -> bool:
    """Not re-armed or re-priced while its price was being read."""
    return stored.get("value") == checked.get("value") and not stored.get("fired_at")


def line_at(points: list, rows: list[Bar]) -> float | None:
    """Where a line through two bars stands at the newest bar, counted in bars as the chart draws it."""
    at = {b.time: i for i, b in enumerate(rows)}
    (t1, p1), (t2, p2) = points
    if t1 not in at or t2 not in at:
        return None
    return p1 + (p2 - p1) * (len(rows) - 1 - at[t1]) / (at[t2] - at[t1])


def _reading(r: dict, q, cache: bars.Cache) -> tuple[str | None, float | None]:
    """(which side of its level the alert is on, that level). None while it can't be known."""
    if r["kind"] == "formula":
        v = formula.last(r["formula"], cache.get(r["symbol"], r["tf"]))
        return (None if v is None else "true" if v else "false"), None
    here = q.last
    if r["kind"] == "move":
        here, ref = q.change_pct, r["value"]
    elif r["kind"] == "vwap":
        ref = session_vwap(cache.get(r["symbol"], "1m"))
    elif r["kind"] == "line":
        ref = line_at(r["line"], cache.get(r["symbol"], r["tf"]))
        if ref is None:
            raise ValueError("The line's points are older than the history this interval has")
    else:
        ref = r["value"]
    if here is None or ref is None:
        return None, None
    return "above" if here > ref else "below", ref


def check(rows: list[dict], market, cache: bars.Cache | None = None) -> list[dict]:
    """Update relations and return the alerts that fired. Mutates rows."""
    live = [r for r in rows if not r.get("fired_at")]
    if not live:
        return []
    cache = cache or bars.Cache(market)
    quotes = market.quotes(sorted({r["symbol"] for r in live}))
    fired = []
    for r in live:
        q = quotes.get(r["symbol"])
        if not q or not q.last:
            continue
        r.pop("error", None)
        try:
            rel, ref = _reading(r, q, cache)
        except ValueError as e:         # this alert can't be read; the others still can
            r["error"] = str(e)[:200]
            continue
        prev = r.get("last_relation")
        r["last_relation"] = rel or prev
        if rel is None or prev is None or prev == rel:
            continue
        if rel == "true" or rel != "false" and r["op"] in ("cross", rel):
            r.update(fired_at=time.time(), fired_price=q.last, fired_ref=None if ref is None else round(ref, 4))
            fired.append(r)
    return fired


def say(r: dict) -> str:
    """A fired alert in words."""
    what = {"formula": lambda: f"true on {r['tf']}: {r['formula'].splitlines()[-1]}", "price": lambda: f"{r['last_relation']} {r['value']:g}",
            "move": lambda: f"{r['last_relation']} {r['value']:+g}% on the day", "vwap": lambda: f"{r['last_relation']} VWAP {r['fired_ref']:.2f}",
            "line": lambda: f"{r['last_relation']} your line at {r['fired_ref']:.2f}"}[r["kind"]]()
    return f"{r['symbol']} {what} (last {r['fired_price']:.2f})" + (f": {r['note']}" if r["note"] else "")


def desktop(title: str, text: str) -> None:
    """Best effort. Never raises."""
    try:
        if platform.system() == "Darwin" and shutil.which("osascript"):
            subprocess.run(["osascript", "-e", f"display notification {json.dumps(text)} with title {json.dumps(title)}"],
                           timeout=5, capture_output=True)
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", title, text], timeout=5, capture_output=True)
    except Exception:  # noqa: BLE001
        log.debug("desktop notification failed", exc_info=True)


class Watcher:
    """Alerts every EVERY_S; order states every poll, so a fill or reject becomes a notice."""

    def __init__(self, market, notify, every_s: float = EVERY_S, desktop_on: bool = True):
        self.market, self.notify, self.every_s, self.desktop_on = market, notify, every_s, desktop_on
        self._stop = threading.Event()
        self.cache = bars.Cache(market)
        self._seen: dict[str, str] | None = None

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="alerts").start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.every_s):
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("alert tick failed")

    def _say(self, kind: str, title: str, text: str) -> None:
        self.notify({"kind": kind, "title": title, "text": text})
        if self.desktop_on:
            desktop(title, text)

    def tick(self) -> None:
        rows = list_alerts()
        fired = check(rows, self.market, self.cache)
        if rows:                        # prices were read without the lock: keep what the user changed meanwhile
            seen = {r["id"]: r for r in rows}
            with _lock:
                _save([seen[r["id"]] if r["id"] in seen and _same(r, seen[r["id"]]) else r for r in _load()])
        for r in fired:
            text = say(r)
            journal.write("alert", alert=r["id"], symbol=r["symbol"], text=text)
            self._say("alert", "Countersign alert", text)
        self.check_orders()

    def check_orders(self) -> None:
        orders = self.market.orders()
        now = {o.id: o.status for o in orders}
        if self._seen is None:                  # first look: what's already there is not news
            self._seen = now
            return
        for o in orders:
            before = self._seen.get(o.id)
            if before == o.status or o.status not in ("filled", "rejected"):
                continue
            ticket = journal.ticket_for(o.id, o.parent, o.group)
            what = f"{o.qty:g} {o.desc}" if o.legs else f"{o.side.replace('_', ' ')} {o.qty:g} {o.symbol}"
            if o.status == "filled":
                price = "" if o.fill_price is None else f" at {'a credit of ' if o.legs and o.fill_price < 0 else ''}{abs(o.fill_price):.2f}"
                text = f"Filled: {what}{price}"
                # one record per contract, so the review can match each leg with its own close
                for x in o.legs or [OrderLeg(symbol=o.symbol, action="buy_to_open", fill_price=o.fill_price)]:
                    journal.write("fill", ticket=ticket, order_id=o.id, account=o.account, symbol=x.symbol, qty=o.qty * x.ratio, price=x.fill_price,
                                  text=text, **({"side": x.action, "underlying": o.symbol, "mult": 100} if o.legs else {"side": o.side}))
            else:
                text = f"Rejected: {what}" + (f" ({o.why})" if o.why else "")
                journal.write("reject", ticket=ticket, order_id=o.id, account=o.account, symbol=o.symbol, why=o.why, text=text)
            self._say("fill" if o.status == "filled" else "reject", "Countersign", text)
        self._seen = now
