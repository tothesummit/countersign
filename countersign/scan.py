"""The market scanner: every US stock and fund, filtered by price, change on the day and volume.

Change is measured over regular hours only: one stray trade after the close can show a fund up 100%.
It finds symbols to look at. It never ranks them as trades, and nothing here can fill a ticket.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from countersign.broker.base import Adapter, BrokerError
from countersign.types import Listing, Quote

LISTED = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt"
FRESH_S = 60
# A fifth letter marks Nasdaq's warrants, rights, units, preferreds and notes. The name confirms it.
ODD = re.compile(r"\b(warrants?|rights?|units?|preferred|notes?|debentures?)\b", re.I)


class Filters(BaseModel):
    min_price: float | None = Field(None, ge=0)
    max_price: float | None = Field(None, ge=0)
    min_change: float | None = None         # percent on the day
    max_change: float | None = None
    min_volume: float | None = Field(None, ge=0)
    sort: Literal["up", "down", "volume"] = "up"


def ordinary(x: Listing) -> bool:
    """Common shares, share classes and funds."""
    return bool(re.fullmatch(r"[A-Z]{1,5}(\.[A-C])?", x.symbol)) and not (len(x.symbol) == 5 and "." not in x.symbol and ODD.search(x.name))


def parse_listed(text: str) -> list[Listing]:
    """Nasdaq's daily file of everything traded on US exchanges."""
    rows = (line.split("|") for line in text.splitlines()[1:])
    out = [Listing(symbol=r[1], name=r[2].strip()) for r in rows if len(r) > 7 and r[0] == "Y" and r[7] == "N"]
    if not out:
        raise BrokerError("Nasdaq's symbol list came back empty")
    return [x for x in out if ordinary(x)]


_listed: tuple[dt.date, list[Listing]] | None = None


def listed() -> list[Listing]:
    """For brokers that can't list the market themselves. Fetched at most once a day; the request carries nothing about you."""
    global _listed
    today = dt.date.today()
    if _listed is None or _listed[0] != today:
        try:
            r = httpx.get(LISTED, timeout=20)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise BrokerError(f"Couldn't get the list of US symbols from Nasdaq: {e}")
        _listed = (today, parse_listed(r.text))
    return _listed[1]


def today(rows: list[tuple[dt.date, Listing, Quote]]) -> list[tuple[Listing, Quote]]:
    """Drops what didn't trade in the latest session: its change would be an old day's."""
    latest = max((d for d, _, _ in rows), default=None)
    return [(x, q) for d, x, q in rows if d == latest]


def run(rows: list[tuple[Listing, Quote]], f: Filters, top: int = 100) -> dict:
    def keep(q: Quote) -> bool:
        return all((f.min_price is None or q.last >= f.min_price, f.max_price is None or q.last <= f.max_price,
                    f.min_change is None or q.change_pct >= f.min_change, f.max_change is None or q.change_pct <= f.max_change,
                    f.min_volume is None or (q.volume or 0) >= f.min_volume))
    usable = [(x, q) for x, q in rows if q.last is not None and q.change_pct is not None]
    hits = [(x, q) for x, q in usable if keep(q)]
    hits.sort(key={"up": lambda h: -h[1].change_pct, "down": lambda h: h[1].change_pct, "volume": lambda h: -(h[1].volume or 0)}[f.sort])
    return {"scanned": len(usable), "matched": len(hits),
            "rows": [{"symbol": x.symbol, "name": x.name, "last": q.last, "change_pct": q.change_pct, "volume": q.volume} for x, q in hits[:top]]}


class Market:
    """One download of the market serves every scan for a minute."""

    def __init__(self, adapter: Adapter):
        self.adapter, self.at, self.rows = adapter, 0.0, []
        self._lock = threading.Lock()

    def scan(self, f: Filters) -> dict:
        with self._lock:
            if time.time() - self.at > FRESH_S:
                self.rows, self.at = self.adapter.market(), time.time()
            return run(self.rows, f) | {"at": self.at, "note": self.adapter.market_note}
