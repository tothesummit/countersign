"""The formula language: what it computes, and everything it refuses."""
import datetime as dt
import random
import time
from zoneinfo import ZoneInfo

import pytest

from countersign import bars, studies
from countersign.formula import FormulaError, evaluate, last
from countersign.types import Bar


def _bars(closes, **kw):
    return [Bar(time=f"2026-{i // 28 + 1:02d}-{i % 28 + 1:02d}", open=c, high=c + 1, low=c - 1, close=c, volume=100 + i, **kw)
            for i, c in enumerate(closes)]


UP = _bars(range(1, 31))


@pytest.mark.parametrize("src, want", [
    ("sma(close, 5)", 28), ("close[1]", 29), ("highest(high, 10)", 31), ("lowest(low, 10)", 20), ("sum(close, 3)", 87),
    ("wma(close, 3)", (28 + 2 * 29 + 3 * 30) / 6), ("linreg(close, 10)", 30), ("rsi(close, 14)", 100), ("close > 29 and volume > 1", 1),
    ("not close > 29", 0), ("1 < close < 10", 0), ("when(close > 10, 5, 6)", 5), ("change(close, 4)", 4), ("count(close > 20, 15)", 10),
    ("bars_since(close == 25)", 5), ("a = sma(close, 2)\nb = a[1]\na - b", 1), ("corr(close, volume, 10)", 1), ("-close", -30),
    ("atr(14)", 2), ("prior_close", 29), ("stdev(close, 2)", 0.5), ("max(close, 100)", 100), ("close / 0 > 1", None),
])
def test_values(src, want):
    got = last(src, UP)
    assert got is None if want is None else got == pytest.approx(want)


def test_unknown_until_there_is_enough_history():
    got = evaluate("sma(close, 5)", UP)[0]
    assert got[:4] == [None] * 4 and got[4] == 3
    assert last("sma(close, 500) > 1 or close > 0", UP) is None


def test_rolling_windows_match_the_plain_way():
    r = random.Random(1)
    xs = [1000 + r.gauss(0, 5) for _ in range(1200)]
    b = _bars([1.0] * 0) or [Bar(time=i, open=x, high=x, low=x, close=x, volume=1) for i, x in enumerate(xs)]
    win = xs[-20:]
    mean = sum(win) / 20
    assert last("sma(close, 20)", b) == pytest.approx(mean)
    assert last("stdev(close, 20)", b) == pytest.approx((sum((x - mean) ** 2 for x in win) / 20) ** 0.5)
    assert last("wma(close, 20)", b) == pytest.approx(sum((i + 1) * x for i, x in enumerate(win)) / 210)
    assert last("highest(close, 20)", b) == max(win)


def test_crosses():
    b = _bars([5, 5, 5, 9, 9, 2])
    assert evaluate("crosses_above(close, 6)", b)[0] == [None, 0, 0, 1, 0, 0]
    assert evaluate("crosses_below(close, 6)", b)[0][-1] == 1
    assert evaluate("crosses(close, 6)", b)[0] == [None, 0, 0, 1, 0, 1]


@pytest.mark.parametrize("src", [
    "__import__('os').system('true')", "close.__class__", "().__class__", "open('x')", "'text'", "[x for x in close]", "lambda: 1",
    "eval(close)", "close[-1]", "close[close]", "close[99999]", "sma(close, 0)", "sma(close, 2.5)", "sma(close)", "sma(close, n=5)", "sma(*close, 5)",
    "import os", "while 1: pass", "x = 5", "close = 5\nclose", "sma = 5\nsma", "f'{close}'", "close ** 99", "close if close else 1", "{1: 2}",
    "nope", "nope(1)", "sma", "", "1e999", "close, " * 7 + "close", "1 + " * 400 + "1", "x" * 3000, "(" * 500 + "1" + ")" * 500, "True", "close @ close",
    "(x := 5)", "a.b = 5\n1", "a = b = 5\na", "print(close)", "1 / 0"])
def test_refuses(src):
    with pytest.raises(FormulaError):
        evaluate(src, UP)


def test_every_shipped_formula_runs():
    r, px, rows = random.Random(2), 100.0, []
    t0 = int(dt.datetime(2026, 12, 14, 9, 30, tzinfo=ZoneInfo("America/New_York")).timestamp())
    for d in range(2):
        for m in range(390):
            px += r.gauss(0, 0.1)
            rows.append(Bar(time=t0 + d * 86400 + m * 60, open=px, high=px + 0.1, low=px - 0.1, close=px + r.gauss(0, 0.05), volume=r.randint(1, 99)))
    for s in studies.LIBRARY + studies.COLUMNS:
        out = evaluate(s["formula"], rows)
        assert out and all(len(x) == len(rows) for x in out), s["name"]
        if "252" not in s["formula"]:
            assert all(x[-1] is not None for x in out), s["name"]
    first = rows[:390]
    assert last("prior_high", rows) == max(b.high for b in first)
    assert last("opening_high(30)", rows) == max(b.high for b in rows[390:420])


def test_formula_and_column_code_cannot_reach_the_order_path():
    from test_invariants import _imports, _modules
    mods = _modules()
    seen, todo = set(), ["countersign.formula", "countersign.bars", "countersign.columns", "countersign.studies", "countersign.options",
                         "countersign.alerts", "countersign.portfolio", "countersign.review"]
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        assert not m.startswith(("countersign.order", "countersign.broker", "countersign.api")), f"reaches {m}"
        for d in _imports(m, mods[m]):
            while d and d not in mods:
                d = d.rpartition(".")[0]
            if d:
                todo.append(d)


# ---------------------------------------------------------------- intervals
def _minutes(day, n=390, start=(9, 30)):
    t0 = int(dt.datetime(*day, *start, tzinfo=ZoneInfo("America/New_York")).timestamp())
    return [Bar(time=t0 + i * 60, open=i, high=i + 1, low=i - 1, close=i, volume=1) for i in range(n)]


def test_intervals_start_at_the_open_and_come_from_the_largest_native_size():
    asked = []

    def fetch(minutes, days):
        asked.append(minutes)
        return bars.group(_minutes((2026, 12, 14)), lambda b: (int(b.time) // 60 - int(_minutes((2026, 12, 14))[0].time) // 60) // minutes)
    h = bars.build("1h", (1, 5, 15, 30), fetch, None)
    assert asked == [30] and len(h) == 7 and h[0].volume == 60 and h[-1].volume == 30
    assert len(bars.build("7m", (1, 5), fetch, None)) == 56 and asked[-1] == 1
    assert len(bars.build("390m", (1, 30), fetch, None)) == 1


def test_long_intervals_group_daily_bars():
    days = [Bar(time=d.isoformat(), open=1, high=2, low=0, close=1, volume=1)
            for d in (dt.date(2025, 11, 1) + dt.timedelta(days=i) for i in range(92))]
    get = lambda m, d: days + days[:3]  # noqa: E731 — repeats are dropped
    assert len(bars.build("D", (1,), get, None)) == 92
    assert [len(bars.build(t, (1,), get, None)) for t in "MQY"] == [3, 2, 2]


@pytest.mark.parametrize("tf", ["0m", "7h", "400m", "5", "X", "1d", "5m; x"])
def test_bad_intervals(tf):
    with pytest.raises(ValueError):
        bars.minutes_of(tf)


def test_composite_and_profile():
    get = lambda s: _bars([10, 20, 30]) if s == "AAA" else _bars([5, 5])  # noqa: E731
    out = bars.composite("AAA/BBB", get)
    assert [b.close for b in out] == [2, 4]
    for bad in ("AAA.x", "1", "sma(AAA, 2)+__x"):
        with pytest.raises(FormulaError):
            bars.composite(bad, get)
    p = bars.profile(_minutes((2026, 12, 14)))
    assert sum(v for _, v in p["rows"]) == pytest.approx(390, abs=30) and p["low"] < p["peak"] < p["high"]


def test_cache_never_hides_a_failure():
    class A:
        fail = False

        def bars(self, *a, **k):
            if self.fail:
                raise RuntimeError("down")
            return UP
    a = A()
    c = bars.Cache(a)
    assert c.get("X", "D") == UP
    a.fail = True
    c._got = {k: (time.time() - 31, v[1]) for k, v in c._got.items()}
    with pytest.raises(RuntimeError):
        c.get("X", "D")
