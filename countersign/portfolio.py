"""The book in one view: greeks per position, and everything restated in shares of one index.

Beta weighting asks: if the index moves $1, what does each position make? A stock's beta is
measured from a year of daily returns. It describes the past and drifts.
"""
from __future__ import annotations

from countersign import options
from countersign.types import Bar, OptionQuote, Position, Quote

DAYS = 252


def beta(rows: list[Bar], index: list[Bar]) -> float | None:
    """Slope of daily returns on the index's, over the days both traded. None with under 60 of them."""
    a, b = ({str(r.time): r.close for r in x[-DAYS - 1:]} for x in (rows, index))
    days = sorted(a.keys() & b.keys())
    if len(days) < 61:
        return None
    ra, rb = ([s[n] / s[p] - 1 for p, n in zip(days, days[1:])] for s in (a, b))
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    var = sum((y - mb) ** 2 for y in rb)
    return sum((x - ma) * (y - mb) for x, y in zip(ra, rb)) / var if var else None


def view(positions: list[Position], stocks: dict[str, Quote], contracts: dict[str, OptionQuote], betas: dict[str, float | None], index: str) -> dict:
    """One row per position, and totals. Greeks are for the whole position, in dollars or shares."""
    rows = []
    index_px = (q := stocks.get(index)) and q.last
    for p in positions:
        under = p.underlying or p.symbol
        spot = (q := stocks.get(under)) and q.last
        n = p.qty * p.mult
        g: dict = {"delta": n, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
        iv = None
        if p.asset == "option":
            o, c = contracts.get(p.symbol), options.parse(p.symbol)
            iv = o and (o.iv or (spot and o.mark and options.implied_vol(c.right, c.strike, spot, options.years(c.expiry), o.mark)))
            known = options.greeks(c.right, c.strike, spot, options.years(c.expiry), iv) if iv and spot else None
            g = {k: known[k] * n if known else None for k in g}
        b = betas.get(under)
        price = p.price if p.price is not None else spot
        open_pnl = (price - p.avg) * n if price is not None and p.avg else None
        rows.append(p.model_dump() | g | {
            "underlying": under, "price": price, "spot": spot, "iv": iv, "beta": b, "open_pnl": open_pnl,
            "open_pct": open_pnl / abs(p.avg * n) * 100 if open_pnl is not None and p.avg else None,
            "index_delta": g["delta"] * b * spot / index_px if g["delta"] is not None and b is not None and spot and index_px else None})
    total = {k: sum(r[k] for r in rows if r[k] is not None) for k in ("value", "day_pnl", "open_pnl", "theta", "vega", "index_delta")}
    missing = sorted({r["symbol"] for r in rows if r["index_delta"] is None})
    return {"index": index, "index_price": index_px, "rows": rows, "total": total, "missing": missing}
