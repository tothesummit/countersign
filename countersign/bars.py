"""Chart intervals: any of them, built from what a broker has.

An interval is minutes (1m to 390m), hours (1h to 6h) or D W M Q Y. A broker supplies a few
native minute sizes and daily bars; the largest native size that divides the interval is
fetched and grouped. Intraday groups start at the 9:30 open, so an hour bar never straddles it.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from collections.abc import Callable
from zoneinfo import ZoneInfo

from countersign import formula
from countersign.types import SYMBOL, Bar

ET = ZoneInfo("America/New_York")
TF = r"^([1-9]\d{0,2}m|[1-6]h|[DWMQY])$"
BACK = ((1, 5), (5, 20), (15, 45), (30, 60), (390, 120))        # minutes up to: calendar days fetched


def minutes_of(tf: str) -> int | None:
    """Minutes in an intraday interval, None for daily and up."""
    if not re.match(TF, tf):
        raise ValueError(f"{tf} isn't an interval. Use 1m to 390m, 1h to 6h, or D W M Q Y")
    if tf in "DWMQY":
        return None
    n = int(tf[:-1]) * (60 if tf[-1] == "h" else 1)
    if n > 390:
        raise ValueError("The longest intraday interval is 390m, one session")
    return n


def group(rows: list[Bar], key: Callable[[Bar], object]) -> list[Bar]:
    """Merge consecutive bars that share key(bar); the merged bar keeps the first one's time."""
    out: list[Bar] = []
    last: object = object()
    for r in rows:
        k = key(r)
        if k != last:
            out.append(r.model_copy())
            last = k
            continue
        b = out[-1]
        b.high, b.low, b.close, b.volume = max(b.high, r.high), min(b.low, r.low), r.close, b.volume + r.volume
    return out


def _slot(minutes: int) -> Callable[[Bar], object]:
    def key(b: Bar) -> tuple:
        e = dt.datetime.fromtimestamp(int(b.time), ET)
        return e.date(), (e.hour * 60 + e.minute - 570) // minutes
    return key


def _period(tf: str) -> Callable[[Bar], object]:
    def key(b: Bar) -> tuple:
        d = dt.date.fromisoformat(str(b.time))
        return {"W": d.isocalendar()[:2], "M": (d.year, d.month), "Q": (d.year, (d.month - 1) // 3), "Y": (d.year,)}[tf]
    return key


def build(tf: str, native: tuple[int, ...], fetch: Callable[[int | None, int], list[Bar]], days: int | None) -> list[Bar]:
    """fetch(minutes or None for daily, calendar days back) → bars at `tf`. `days` trims daily bars to a count."""
    n = minutes_of(tf)
    if n:
        base = max(b for b in native if n % b == 0)
        back = days or next(d for m, d in BACK if n <= m)
        rows = _unique(fetch(base, back))
        return rows if base == n else group(rows, _slot(n))
    back = {"D": int((days or 800) * 1.5) + 5, "W": 3000}.get(tf, 12000)
    rows = _unique(fetch(None, back))
    if tf == "D":
        return rows[-days:] if days else rows
    rows = group(rows, _period(tf))
    return rows[-days:] if days else rows


def _unique(rows: list[Bar]) -> list[Bar]:
    """One bar per time, oldest first: the last one wins when a broker repeats itself."""
    return [b for _, b in sorted({b.time: b for b in rows}.items())]


class Cache:
    """Bars shared for a few seconds, so ten columns over one list fetch once. A failed fetch
    raises: an old answer is never served in place of an error."""

    def __init__(self, adapter):
        self.adapter = adapter
        self._got: dict[tuple, tuple[float, list[Bar]]] = {}
        self._lock = threading.Lock()

    def get(self, symbol: str, tf: str, ext: bool = False) -> list[Bar]:
        key, now = (symbol, tf, ext), time.time()
        keep = 10 if minutes_of(tf) else 30
        with self._lock:
            hit = self._got.get(key)
            if hit and now - hit[0] < keep:
                return hit[1]
        rows = composite(symbol[1:], lambda s: self.get(s, tf, ext)) if symbol.startswith("=") else self.adapter.bars(symbol, tf, ext=ext)
        with self._lock:
            self._got = {k: v for k, v in self._got.items() if now - v[0] < 60}
            self._got[key] = (now, rows)
        return rows


def composite(expr: str, get: Callable[[str], list[Bar]]) -> list[Bar]:
    """`SPY/QQQ` or `2*AAPL - MSFT` as bars, on the times every symbol has.

    The true high of a ratio isn't knowable from each side's bars, so high and low here are the
    larger and smaller of open and close.
    """
    syms = sorted(formula.names(expr))
    if not syms or len(syms) > 5 or any(not re.match(SYMBOL, s) for s in syms):
        raise formula.FormulaError("Combine one to five symbols, like =SPY/QQQ")
    sets = {s: {b.time: b for b in get(s)} for s in syms}
    times = sorted(set.intersection(*(set(v) for v in sets.values())))
    side = lambda k: formula.evaluate(expr, [sets[syms[0]][t] for t in times], {s: [getattr(sets[s][t], k) for t in times] for s in syms})[0]  # noqa: E731
    return [Bar(time=t, open=o, high=max(o, c), low=min(o, c), close=c)
            for t, o, c in zip(times, side("open"), side("close")) if o is not None and c is not None]


def profile(rows: list[Bar], buckets: int = 48) -> dict:
    """Volume by price, each bar's volume spread evenly over its range. An estimate: bars don't
    say where inside them the volume traded. `value` holds the middle 70%."""
    if not rows:
        return {"step": 0, "rows": [], "peak": None, "low": None, "high": None}
    lo, hi = min(b.low for b in rows), max(b.high for b in rows)
    step = max((hi - lo) / buckets, 0.01)
    vol = [0.0] * (int((hi - lo) / step) + 1)
    for b in rows:
        a, z = int((b.low - lo) / step), int((b.high - lo) / step)
        for i in range(a, z + 1):
            vol[i] += b.volume / (z - a + 1)
    peak = max(range(len(vol)), key=vol.__getitem__)
    a = z = peak
    have, want = vol[peak], sum(vol) * 0.7
    while have < want and (a > 0 or z < len(vol) - 1):
        down, up = vol[a - 1] if a > 0 else -1, vol[z + 1] if z < len(vol) - 1 else -1
        if up >= down:
            z, have = z + 1, have + up
        else:
            a, have = a - 1, have + down
    at = lambda i: round(lo + step * i, 4)  # noqa: E731
    return {"step": step, "rows": [[at(i + 0.5), round(v)] for i, v in enumerate(vol)], "peak": at(peak + 0.5), "low": at(a), "high": at(z + 1)}
