"""Watchlist columns: formulas over a list of symbols. Reads prices, places nothing."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from countersign import formula
from countersign.bars import Cache, minutes_of

MAX_SYMBOLS = 200


def evaluate(cache: Cache, symbols: list[str], tf: str, formulas: list[str], ext: bool = False) -> dict:
    """The newest value of each formula for each symbol. A symbol that fails says why and the rest go on."""
    minutes_of(tf)
    for f in formulas:
        formula.check(f)

    def one(symbol: str):
        try:
            rows = cache.get(symbol, tf, ext)
            return symbol, [formula.last(f, rows) for f in formulas], None
        except Exception as e:  # noqa: BLE001 — one bad symbol must not sink the list
            return symbol, None, str(e)[:200]
    with ThreadPoolExecutor(max_workers=8) as pool:
        got = list(pool.map(one, symbols[:MAX_SYMBOLS]))
    return {"rows": {s: v for s, v, _ in got if v is not None}, "errors": {s: e for s, _, e in got if e}}
