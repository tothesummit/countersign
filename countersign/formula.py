"""Countersign's formula language: one expression over price bars.

    fast = ema(close, 9)
    slow = ema(close, 21)
    crosses_above(fast, slow) and volume > 1.5 * sma(volume, 20)

One engine draws chart studies, fills watchlist columns and fires alerts.

Text is parsed to a syntax tree and walked against a whitelist. Nothing is compiled or passed
to eval: no attributes, strings, loops, lambdas, keywords or imports. A shared formula can be
wrong; it can't be dangerous. It also has no way to reach the order path, and a test holds that.

A value is a number, or a series with one number (or None, for "not known yet") per bar.
Comparisons give 1.0 or 0.0. Anything built on an unknown is unknown, and unknown isn't true.
"""
from __future__ import annotations

import ast
import datetime as dt
import math
from collections import deque
from collections.abc import Callable
from itertools import accumulate
from zoneinfo import ZoneInfo

from countersign.types import Bar

ET = ZoneInfo("America/New_York")
MAX_CHARS, MAX_NODES, MAX_LOOKBACK, MAX_PLOTS = 2000, 300, 1000, 6

Series = list[float | None]
Value = float | Series


class FormulaError(ValueError):
    """What's wrong with a formula, in words for the person who wrote it."""


# ---------------------------------------------------------------- arithmetic on series
def _num(v) -> float | None:
    return float(v) if v is not None and not isinstance(v, complex) and math.isfinite(v) else None


def _map(fn: Callable, *xs: Value) -> Value:
    """fn applied bar by bar. An unknown input, or an impossible sum, gives an unknown."""
    def one(args) -> float | None:
        if any(a is None for a in args):
            return None
        try:
            return _num(fn(*args))
        except (ZeroDivisionError, OverflowError, ValueError):
            return None
    n = next((len(x) for x in xs if isinstance(x, list)), None)
    if n is None:
        v = one(xs)
        if v is None:
            raise FormulaError("That works out to no number")
        return v
    return [one(a) for a in zip(*(x if isinstance(x, list) else [x] * n for x in xs))]


def _shift(x: Series, n: int) -> Series:
    return [None] * min(n, len(x)) + x[:len(x) - n] if n else x


# ---------------------------------------------------------------- windows
def _sum(x: Series, n: int) -> Series:
    """Exact windowed sums: a running total would drift, and a gap in the data resets it."""
    out, win = [], deque()
    total = 0.0
    for i, v in enumerate(x):
        if v is None:
            win.clear()
            total = 0.0
            out.append(None)
            continue
        win.append(v)
        total += v
        if len(win) > n:
            total -= win.popleft()
        if i % 500 == 0:
            total = math.fsum(win)
        out.append(total if len(win) == n else None)
    return out


def _sma(x: Series, n: int) -> Series:
    return [None if s is None else s / n for s in _sum(x, n)]


def _smooth(x: Series, n: int, k: float) -> Series:
    """Exponential smoothing seeded with the first n values' average."""
    out: Series = []
    seed: list[float] = []
    e = None
    for v in x:
        if v is None:
            out.append(None)
            continue
        if e is None:
            seed.append(v)
            if len(seed) == n:
                e = sum(seed) / n
        else:
            e = v * k + e * (1 - k)
        out.append(e)
    return out


def _ema(x: Series, n: int) -> Series:
    return _smooth(x, n, 2 / (n + 1))


def _rma(x: Series, n: int) -> Series:
    return _smooth(x, n, 1 / n)


def _wma(x: Series, n: int) -> Series:
    """Linear weights, newest heaviest. weighted(i) = weighted(i-1) + n*x - (sum before it)."""
    plain = _sum(x, n)
    out: Series = []
    w = None
    for i, v in enumerate(x):
        if plain[i] is None or v is None:
            w = None
            out.append(None)
            continue
        w = sum((j + 1) * x[i - n + 1 + j] for j in range(n)) if w is None or i % 500 == 0 else w + n * v - plain[i - 1]
        out.append(w / (n * (n + 1) / 2))
    return out


def _hma(x: Series, n: int) -> Series:
    if n < 4:
        raise FormulaError("hma needs a length of 4 or more")
    half, full = _wma(x, n // 2), _wma(x, n)
    return _wma(_map(lambda a, b: 2 * a - b, half, full), int(math.sqrt(n)))


def _extreme(x: Series, n: int, better: Callable[[float, float], bool]) -> Series:
    out: Series = []
    q: deque[int] = deque()
    run = 0
    for i, v in enumerate(x):
        if v is None:
            q.clear()
            run = 0
            out.append(None)
            continue
        run += 1
        while q and not better(x[q[-1]], v):
            q.pop()
        q.append(i)
        if q[0] <= i - n:
            q.popleft()
        out.append(x[q[0]] if run >= n else None)
    return out


def _highest(x: Series, n: int) -> Series:
    return _extreme(x, n, lambda a, b: a > b)


def _lowest(x: Series, n: int) -> Series:
    return _extreme(x, n, lambda a, b: a < b)


def _stdev(x: Series, n: int) -> Series:
    base = next((v for v in x if v is not None), 0.0)       # centred, so large prices keep their digits
    y = [None if v is None else v - base for v in x]
    s, sq = _sum(y, n), _sum([None if v is None else v * v for v in y], n)
    return _map(lambda a, b: math.sqrt(max(0.0, b / n - (a / n) ** 2)), s, sq)


def _linreg(x: Series, n: int) -> Series:
    """Where the least-squares line through the last n values ends."""
    if n < 2:
        raise FormulaError("linreg needs a length of 2 or more")
    s, w = _sma(x, n), _wma(x, n)
    return _map(lambda a, b: 3 * b - 2 * a, s, w)


def _corr(a: Series, b: Series, n: int) -> Series:
    ma, mb, mab = _sma(a, n), _sma(b, n), _sma(_map(lambda x, y: x * y, a, b), n)
    return _map(lambda p, x, y, sx, sy: (p - x * y) / (sx * sy), mab, ma, mb, _stdev(a, n), _stdev(b, n))


def _rsi(x: Series, n: int) -> Series:
    prev = _shift(x, 1)
    up, down = _map(lambda a, b: max(a - b, 0.0), x, prev), _map(lambda a, b: max(b - a, 0.0), x, prev)
    return _map(lambda g, d: 100.0 if d == 0 else 100 - 100 / (1 + g / d), _rma(up, n), _rma(down, n))


def _cum(x: Series) -> Series:
    return list(accumulate((v or 0.0 for v in x)))


def _since(x: Series) -> Series:
    out: Series = []
    k = None
    for v in x:
        k = 0 if v else None if k is None else k + 1
        out.append(None if k is None else float(k))
    return out


# ---------------------------------------------------------------- the bars a formula runs over
class _Run:
    """One evaluation: the series every formula can name, and the functions that need whole bars."""

    def __init__(self, bars: list[Bar]):
        self.bars, self.n = bars, len(bars)
        o, h, l, c = ([getattr(b, k) for b in bars] for k in ("open", "high", "low", "close"))
        self.env: dict[str, Value] = {
            "open": o, "high": h, "low": l, "close": c, "volume": [b.volume for b in bars],
            "hl2": [(a + b) / 2 for a, b in zip(h, l)], "hlc3": [(a + b + d) / 3 for a, b, d in zip(h, l, c)],
            "ohlc4": [(a + b + d + e) / 4 for a, b, d, e in zip(o, h, l, c)],
        }
        self._days: list | None = None

    def get(self, name: str) -> Series:
        return self.env[name]  # type: ignore[return-value]

    def days(self) -> list[tuple[object, int]]:
        """(session date, minutes after 9:30) per bar. A daily bar is its own session."""
        if self._days is None:
            self._days = []
            for b in self.bars:
                if isinstance(b.time, str):
                    self._days.append((b.time, 0))
                else:
                    e = dt.datetime.fromtimestamp(b.time, ET)
                    self._days.append((e.date(), e.hour * 60 + e.minute - 570))
        return self._days

    def session(self, which: str) -> Series:
        """The session so far (day_*), or the whole session before it (prior_*)."""
        out: Series = []
        cur = prior = None
        key: object = object()
        for b, (d, _) in zip(self.bars, self.days()):
            if d != key:
                prior, cur, key = cur, {"open": b.open, "high": b.high, "low": b.low}, d
            cur.update(high=max(cur["high"], b.high), low=min(cur["low"], b.low), close=b.close)
            part, field = which.split("_")
            src = cur if part == "day" else prior
            out.append(src[field] if src else None)
        return out

    def opening(self, minutes: int, field: str) -> Series:
        """The first `minutes` of the session's high or low, once those minutes are over."""
        out: Series = []
        key, best = object(), None
        for b, (d, m) in zip(self.bars, self.days()):
            if d != key:
                key, best = d, None
            if 0 <= m < minutes:
                v = getattr(b, field)
                best = v if best is None else (max if field == "high" else min)(best, v)
            out.append(best if m >= minutes else None)
        return out

    def vwap(self) -> Series:
        out: Series = []
        key: object = object()
        pv = vol = 0.0
        for b, (d, _) in zip(self.bars, self.days()):
            if d != key:
                key, pv, vol = d, 0.0, 0.0
            pv += (b.high + b.low + b.close) / 3 * b.volume
            vol += b.volume
            out.append(pv / vol if vol else None)
        return out

    def vwap_dev(self) -> Series:
        """How far price has strayed from the session's VWAP: volume-weighted standard deviation."""
        out: Series = []
        key: object = object()
        pv = vol = sq = 0.0
        for b, (d, _) in zip(self.bars, self.days()):
            if d != key:
                key, pv, vol, sq = d, 0.0, 0.0, 0.0
            p = (b.high + b.low + b.close) / 3
            pv, vol, sq = pv + p * b.volume, vol + b.volume, sq + p * p * b.volume
            out.append(math.sqrt(max(0.0, sq / vol - (pv / vol) ** 2)) if vol else None)
        return out

    def since_extreme(self, n: int, field: str) -> Series:
        """Bars since the highest high or lowest low of the last n + 1 bars; the latest wins a tie."""
        x, best = self.get(field), max if field == "high" else min
        return [None if i < n else float(next(k for k in range(n + 1) if x[i - k] == best(x[i - n:i + 1]))) for i in range(self.n)]

    def tr(self) -> Series:
        return [b.high - b.low if i == 0 else max(b.high, self.bars[i - 1].close) - min(b.low, self.bars[i - 1].close)
                for i, b in enumerate(self.bars)]

    def atr(self, n: int) -> Series:
        return _rma(self.tr(), n)

    def di(self, n: int, up: bool) -> Series:
        moves: Series = [None]
        for a, b in zip(self.bars, self.bars[1:]):
            u, d = b.high - a.high, a.low - b.low
            moves.append((u if u > d and u > 0 else 0.0) if up else (d if d > u and d > 0 else 0.0))
        return _map(lambda m, t: 100 * m / t, _rma(moves[:self.n], n), _rma([None, *self.tr()[1:]][:self.n], n))

    def adx(self, n: int) -> Series:
        return _rma(_map(lambda p, m: 100 * abs(p - m) / (p + m), self.di(n, True), self.di(n, False)), n)

    def stoch(self, n: int) -> Series:
        return _map(lambda c, h, l: 100 * (c - l) / (h - l), self.get("close"), _highest(self.get("high"), n), _lowest(self.get("low"), n))

    def cci(self, n: int) -> Series:
        p = self.get("hlc3")
        mean = _sma(p, n)
        dev: Series = [None if m is None else sum(abs(v - m) for v in p[i - n + 1:i + 1]) / n for i, m in enumerate(mean)]
        return _map(lambda x, m, d: (x - m) / (0.015 * d), p, mean, dev)

    def mfi(self, n: int) -> Series:
        p, prev = self.get("hlc3"), _shift(self.get("hlc3"), 1)
        flow = lambda sign: _map(lambda a, b, v: a * v if (a - b) * sign > 0 else 0.0, p, prev, self.get("volume"))  # noqa: E731
        return _map(lambda u, d: 100.0 if d == 0 else 100 - 100 / (1 + u / d), _sum(flow(1), n), _sum(flow(-1), n))

    def obv(self) -> Series:
        c = self.get("close")
        return _cum(_map(lambda a, b, v: v * ((a > b) - (a < b)), c, _shift(c, 1), self.get("volume")))

    def supertrend(self, n: int, mult: float) -> Series:
        out: Series = []
        hi = lo = None
        up = True
        for i, (b, a) in enumerate(zip(self.bars, self.atr(n))):
            if a is None:
                out.append(None)
                continue
            mid, was = (b.high + b.low) / 2, self.bars[i - 1].close if i else b.close
            top, bot = mid + mult * a, mid - mult * a
            hi = top if hi is None or top < hi or was > hi else hi
            lo = bot if lo is None or bot > lo or was < lo else lo
            up = b.close > hi if not up else b.close >= lo
            out.append(lo if up else hi)
        return out

    def sar(self, step: float, top: float) -> Series:
        if self.n < 2:
            return [None] * self.n
        b = self.bars
        up = b[1].close >= b[0].close
        at, best, k = (b[0].low, b[0].high, step) if up else (b[0].high, b[0].low, step)
        out: Series = [None]
        for i in range(1, self.n):
            at += k * (best - at)
            near = b[max(0, i - 2):i]
            at = min(at, *(x.low for x in near)) if up else max(at, *(x.high for x in near))
            if (b[i].low < at) if up else (b[i].high > at):
                up, at, best, k = not up, best, (b[i].low if up else b[i].high), step
            elif (b[i].high > best) if up else (b[i].low < best):
                best, k = (b[i].high if up else b[i].low), min(top, k + step)
            out.append(at)
        return out


SERIES = {"open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4"}
SESSION = {"day_open", "day_high", "day_low", "prior_open", "prior_high", "prior_low", "prior_close"}


def _cross(a: Value, b: Value, way: int) -> Value:
    """way 1: up through. way -1: down through. way 0: either."""
    d = _map(lambda x, y: x - y, a, b)
    if not isinstance(d, list):
        raise FormulaError("A cross needs at least one series, like close")
    up, down = (lambda p, n: p <= 0 < n), (lambda p, n: p >= 0 > n)
    return _map(lambda p, n: (way >= 0 and up(p, n)) or (way <= 0 and down(p, n)), _shift(d, 1), d)


# name: (argument kinds, function). s = series, n = whole-number length, f = plain number, v = either.
FUNCS: dict[str, tuple[str, Callable]] = {
    "sma": ("sn", lambda r, x, n: _sma(x, n)), "ema": ("sn", lambda r, x, n: _ema(x, n)),
    "wma": ("sn", lambda r, x, n: _wma(x, n)), "hma": ("sn", lambda r, x, n: _hma(x, n)),
    "rma": ("sn", lambda r, x, n: _rma(x, n)), "linreg": ("sn", lambda r, x, n: _linreg(x, n)),
    "stdev": ("sn", lambda r, x, n: _stdev(x, n)), "sum": ("sn", lambda r, x, n: _sum(x, n)),
    "highest": ("sn", lambda r, x, n: _highest(x, n)), "lowest": ("sn", lambda r, x, n: _lowest(x, n)),
    "rsi": ("sn", lambda r, x, n: _rsi(x, n)),
    "roc": ("sn", lambda r, x, n: _map(lambda a, b: (a / b - 1) * 100, x, _shift(x, n))),
    "change": ("sn", lambda r, x, n: _map(lambda a, b: a - b, x, _shift(x, n))),
    "corr": ("ssn", lambda r, a, b, n: _corr(a, b, n)),
    "count": ("sn", lambda r, x, n: _sum(_map(lambda v: v != 0, x), n)),
    "bars_since": ("s", lambda r, x: _since(x)), "cum": ("s", lambda r, x: _cum(x)),
    "tr": ("", lambda r: r.tr()), "atr": ("n", lambda r, n: r.atr(n)), "vwap": ("", lambda r: r.vwap()), "vwap_dev": ("", lambda r: r.vwap_dev()),
    "since_high": ("n", lambda r, n: r.since_extreme(n, "high")), "since_low": ("n", lambda r, n: r.since_extreme(n, "low")),
    "obv": ("", lambda r: r.obv()), "adx": ("n", lambda r, n: r.adx(n)),
    "di_plus": ("n", lambda r, n: r.di(n, True)), "di_minus": ("n", lambda r, n: r.di(n, False)),
    "stoch": ("n", lambda r, n: r.stoch(n)), "cci": ("n", lambda r, n: r.cci(n)), "mfi": ("n", lambda r, n: r.mfi(n)),
    "supertrend": ("nf", lambda r, n, m: r.supertrend(n, m)), "sar": ("ff", lambda r, a, b: r.sar(a, b)),
    "opening_high": ("n", lambda r, n: r.opening(n, "high")), "opening_low": ("n", lambda r, n: r.opening(n, "low")),
    "crosses_above": ("vv", lambda r, a, b: _cross(a, b, 1)), "crosses_below": ("vv", lambda r, a, b: _cross(a, b, -1)),
    "crosses": ("vv", lambda r, a, b: _cross(a, b, 0)),
    "abs": ("v", lambda r, x: _map(abs, x)), "sqrt": ("v", lambda r, x: _map(math.sqrt, x)),
    "log": ("v", lambda r, x: _map(math.log, x)),
    "max": ("vv", lambda r, a, b: _map(max, a, b)), "min": ("vv", lambda r, a, b: _map(min, a, b)),
    "when": ("vvv", lambda r, c, a, b: _map(lambda x, y, z: y if x else z, c, a, b)),
}
BINARY = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b}
COMPARE = {ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b, ast.Lt: lambda a, b: a < b,
           ast.LtE: lambda a, b: a <= b, ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}


# ---------------------------------------------------------------- reading and walking
def parse(src: str) -> ast.Module:
    if not src.strip():
        raise FormulaError("Write a formula, like: close > sma(close, 50)")
    if len(src) > MAX_CHARS:
        raise FormulaError(f"A formula can be {MAX_CHARS} characters at most")
    try:
        tree = ast.parse("\n".join(line.strip() for line in src.strip().splitlines()))
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise FormulaError(f"Can't read that{f' (line {e.lineno})' if isinstance(e, SyntaxError) and e.lineno else ''}") from None
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise FormulaError("That formula is too long")
    *steps, last = tree.body or [None]
    if not isinstance(last, ast.Expr):
        raise FormulaError("The last line must be the answer, not a named step")
    for s in steps:
        if not (isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name)):
            raise FormulaError("Every line before the last must be a named step, like: fast = ema(close, 9)")
        if s.targets[0].id in SERIES | SESSION | set(FUNCS):
            raise FormulaError(f"{s.targets[0].id} is already a name in the language")
    return tree


def _walk(node: ast.AST, run: _Run) -> Value:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise FormulaError("Only numbers here, no text")
        v = _num(node.value) if abs(node.value) < 1e15 else None
        if v is None:
            raise FormulaError("That number is too large")
        return v
    if isinstance(node, ast.Name):
        if node.id in run.env:
            return run.env[node.id]
        if node.id in SESSION:
            return run.env.setdefault(node.id, run.session(node.id))
        raise FormulaError(f"{node.id} needs brackets, like {node.id}(...)" if node.id in FUNCS else f"Unknown name: {node.id}")
    if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
        return _map(BINARY[type(node.op)], _walk(node.left, run), _walk(node.right, run))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.Not)):
        return _map((lambda x: -x) if isinstance(node.op, ast.USub) else (lambda x: not x), _walk(node.operand, run))
    if isinstance(node, ast.BoolOp):
        join = all if isinstance(node.op, ast.And) else any
        return _map(lambda *xs: join(xs), *(_walk(v, run) for v in node.values))
    if isinstance(node, ast.Compare) and all(type(o) in COMPARE for o in node.ops):
        xs = [_walk(x, run) for x in [node.left, *node.comparators]]
        parts = [_map(COMPARE[type(o)], a, b) for o, a, b in zip(node.ops, xs, xs[1:])]
        return parts[0] if len(parts) == 1 else _map(lambda *p: all(p), *parts)
    if isinstance(node, ast.Subscript):
        x, back = _walk(node.value, run), node.slice
        if isinstance(back, ast.UnaryOp):
            raise FormulaError("[ ] looks back, never ahead: close[1] is the bar before")
        if not isinstance(x, list) or not isinstance(back, ast.Constant) or type(back.value) is not int or back.value > MAX_LOOKBACK:
            raise FormulaError(f"[ ] takes a whole number of bars back, up to {MAX_LOOKBACK}: close[1]")
        return _shift(x, back.value)
    if isinstance(node, ast.Call):
        return _call(node, run)
    raise FormulaError("That isn't part of the formula language")


def _call(node: ast.Call, run: _Run) -> Value:
    name = node.func.id if isinstance(node.func, ast.Name) else None
    if name not in FUNCS:
        raise FormulaError(f"Unknown function: {name}" if name else "That isn't part of the formula language")
    kinds, fn = FUNCS[name]
    if node.keywords or len(node.args) != len(kinds) or any(isinstance(a, ast.Starred) for a in node.args):
        raise FormulaError(f"{name} takes {len(kinds) or 'no'} value{'s' if len(kinds) != 1 else ''}")
    args = []
    for kind, a in zip(kinds, node.args):
        v = _walk(a, run)
        if kind == "s" and not isinstance(v, list):
            v = [v] * run.n
        if kind in "nf" and isinstance(v, list):
            raise FormulaError(f"{name} needs a plain number, not a series")
        if kind == "n":
            if v != int(v) or not 1 <= v <= MAX_LOOKBACK:
                raise FormulaError(f"{name} needs a whole number from 1 to {MAX_LOOKBACK}")
            v = int(v)
        args.append(v)
    return fn(run, *args)


def evaluate(src: str, bars: list[Bar], env: dict[str, Series] | None = None) -> list[Series]:
    """Every value the formula ends in, one series each. `env` replaces the named series (composites)."""
    tree = parse(src)
    run = _Run(bars)
    if env is not None:
        run.env = dict(env)
    try:
        for s in tree.body[:-1]:
            run.env[s.targets[0].id] = _walk(s.value, run)  # type: ignore[attr-defined]
        last = tree.body[-1].value  # type: ignore[attr-defined]
        parts = last.elts if isinstance(last, ast.Tuple) else [last]
        if not 1 <= len(parts) <= MAX_PLOTS:
            raise FormulaError(f"A formula can end in {MAX_PLOTS} values at most")
        out = [_walk(p, run) for p in parts]
    except RecursionError:
        raise FormulaError("That formula is too deeply nested") from None
    return [v if isinstance(v, list) else [v] * len(bars) for v in out]


def check(src: str) -> None:
    """Raise FormulaError if the formula could never run. Uses two made-up bars."""
    evaluate(src, [Bar(time=t, open=1, high=2, low=1, close=1.5, volume=1) for t in (0, 60)])


def last(src: str, bars: list[Bar]) -> float | None:
    """The newest bar's value of the first result: what columns and alerts read."""
    if not bars:
        return None
    return evaluate(src, bars)[0][-1]


def names(src: str) -> set[str]:
    """Every name a one-line expression uses, for composite symbols."""
    return {n.id for n in ast.walk(parse(src)) if isinstance(n, ast.Name)}
