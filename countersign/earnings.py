"""The earnings calendar: when companies are expected to report, from Alpha Vantage with the user's own free key.

One request covers every company for three months, so the source never learns which symbols you follow.
Only an entry with a time of day is reliable. The rest are projections that can be more than a week off, and some
companies are missing, so the page says so. Nothing here can fill a ticket.
"""
from __future__ import annotations

import csv
import datetime as dt
import random
import threading
import time
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel

from countersign import keys
from countersign.broker.base import BrokerError
from countersign.types import Listing

URL = "https://www.alphavantage.co/query"
KEY = "data.alphavantage"
ET = ZoneInfo("America/New_York")
RETRY_S = 600                           # a free key gets 25 requests a day
WHEN = {"pre-market": "before open", "post-market": "after close"}
NOTE = "Dates from Alpha Vantage. A projected date is a guess that can be more than a week off, so check the company's own site before you trade around it."


class Report(BaseModel):
    symbol: str
    name: str
    date: dt.date
    when: str = ""                      # "before open", "after close", or empty when the date is only projected
    estimate: float | None = None       # earnings per share


def parse(text: str) -> list[Report]:
    out = []
    for r in csv.DictReader(text.splitlines()):
        try:
            out.append(Report(symbol=r["symbol"], name=r["name"], date=r["reportDate"], when=WHEN.get(r.get("timeOfTheDay") or "", ""), estimate=r["estimate"] or None))
        except (KeyError, ValueError):  # a refusal arrives as a broken table, not as an error
            continue
    return sorted(out, key=lambda x: (x.date, x.symbol))


def fetch(key: str) -> list[Report]:
    """The key travels in the address and a refusal repeats it, so neither may reach an error message."""
    try:
        r = httpx.get(URL, params={"function": "EARNINGS_CALENDAR", "horizon": "3month", "apikey": key}, timeout=30)
    except httpx.HTTPError as e:
        raise BrokerError(f"Couldn't reach Alpha Vantage ({type(e).__name__})") from None
    rows = parse(r.text) if r.status_code == 200 else []
    if not rows:
        raise BrokerError("Alpha Vantage sent no calendar. Either today's 25 free requests are used up or the key is wrong")
    return rows


def made_up(names: list[Listing], today: dt.date) -> list[Report]:
    """For the demo: each company gets a weekday in the next six weeks."""
    out = []
    for x in names:
        if any(w in x.name for w in ("ETF", "Trust", "Shares")):
            continue
        r = random.Random(x.symbol)
        day = today + dt.timedelta(days=r.randint(0, 42))
        day += dt.timedelta(days=max(0, 7 - day.weekday()) if day.weekday() > 4 else 0)
        out.append(Report(symbol=x.symbol, name=x.name, date=day, when=r.choice(["", *WHEN.values()]), estimate=round(r.uniform(-0.5, 6), 2)))
    return sorted(out, key=lambda x: (x.date, x.symbol))


class Calendar:
    """One download serves the day. If a refresh fails, the last one stays up with its own date on it."""

    def __init__(self, demo_names: list[Listing] | None = None):
        self.demo_names = demo_names
        self.rows: list[Report] = []
        self.at = self.tried = 0.0
        self.key = self.error = ""
        self._lock = threading.Lock()

    def get(self) -> dict:
        today = dt.datetime.now(ET).date()
        with self._lock:
            if self.demo_names is not None:
                return self._answer(made_up(self.demo_names, today), time.time(), "Made-up dates for the demo.")
            key = keys.get(KEY)
            if not key:
                return self._answer([], None, "") | {"needs_key": True}
            stale = dt.datetime.fromtimestamp(self.at, ET).date() != today
            if stale and (key != self.key or time.time() - self.tried > RETRY_S):
                self.key, self.tried, self.error = key, time.time(), ""
                try:
                    self.rows, self.at = fetch(key), time.time()
                except BrokerError as e:
                    self.error = str(e)
            if self.error and not self.rows:
                raise BrokerError(self.error)
            return self._answer([r for r in self.rows if r.date >= today], self.at, NOTE) | {"error": self.error}

    @staticmethod
    def _answer(rows: list[Report], at: float | None, note: str) -> dict:
        return {"needs_key": False, "at": at, "note": note, "error": "", "rows": [r.model_dump(mode="json") for r in rows]}
