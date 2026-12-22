"""The study library. Every entry is a formula the user can read, copy and change.

pane: "price" draws over the candles, "own" gets its own strip. style gives each value a shape.
"""
from __future__ import annotations


def _s(name: str, formula: str, pane: str = "price", style: list[str] | None = None, levels: list[float] | None = None) -> dict:
    return {"name": name, "formula": formula, "pane": pane, "style": style or [], "levels": levels or []}


LIBRARY = [
    _s("SMA 20", "sma(close, 20)"), _s("SMA 50", "sma(close, 50)"), _s("SMA 200", "sma(close, 200)"),
    _s("EMA 9", "ema(close, 9)"), _s("EMA 21", "ema(close, 21)"), _s("Hull 20", "hma(close, 20)"),
    _s("VWAP", "vwap()"),
    _s("VWAP bands", "mid = vwap()\nmid + 2 * vwap_dev(), mid + vwap_dev(), mid, mid - vwap_dev(), mid - 2 * vwap_dev()"),
    _s("Weighted 20", "wma(close, 20)"), _s("Volume-weighted 20", "sum(close * volume, 20) / sum(volume, 20)"),
    _s("Double EMA 20", "e = ema(close, 20)\n2 * e - ema(e, 20)"),
    _s("Triple EMA 20", "a = ema(close, 20)\nb = ema(a, 20)\n3 * a - 3 * b + ema(b, 20)"),
    _s("EMA ribbon", "ema(close, 8), ema(close, 13), ema(close, 21), ema(close, 34), ema(close, 55)"),
    _s("Ichimoku", "turn = (highest(high, 9) + lowest(low, 9)) / 2\nbase = (highest(high, 26) + lowest(low, 26)) / 2\n"
       "ahead = (turn + base) / 2\nturn, base, ahead[26], ((highest(high, 52) + lowest(low, 52)) / 2)[26]"),
    _s("Chandelier stop", "highest(high, 22) - 3 * atr(22), lowest(low, 22) + 3 * atr(22)"),
    _s("Pivot points", "p = (prior_high + prior_low + prior_close) / 3\nspan = prior_high - prior_low\np + span, 2 * p - prior_low, p, 2 * p - prior_high, p - span"),
    _s("52-week high / low", "highest(high, 252), lowest(low, 252)"),
    _s("Bollinger Bands", "mid = sma(close, 20)\nwide = 2 * stdev(close, 20)\nmid + wide, mid, mid - wide"),
    _s("Keltner Channels", "mid = ema(close, 20)\nwide = 1.5 * atr(20)\nmid + wide, mid, mid - wide"),
    _s("Donchian Channel", "highest(high, 20)[1], lowest(low, 20)[1]"),
    _s("Linear regression", "mid = linreg(close, 50)\nwide = 2 * stdev(close - mid, 50)\nmid + wide, mid, mid - wide"),
    _s("Supertrend", "supertrend(10, 3)"), _s("Parabolic SAR", "sar(0.02, 0.2)", style=["dots"]),
    _s("Prior day high / low / close", "prior_high, prior_low, prior_close"),
    _s("Opening range, 30 min", "opening_high(30), opening_low(30)"),
    _s("RSI 14", "rsi(close, 14)", "own", levels=[30, 70]),
    _s("MACD", "line = ema(close, 12) - ema(close, 26)\nsignal = ema(line, 9)\nline, signal, line - signal", "own", ["line", "line", "hist"]),
    _s("Stochastic", "k = sma(stoch(14), 3)\nk, sma(k, 3)", "own", levels=[20, 80]),
    _s("ADX", "adx(14), di_plus(14), di_minus(14)", "own", levels=[25]),
    _s("ATR 14", "atr(14)", "own"), _s("CCI 20", "cci(20)", "own", levels=[-100, 100]),
    _s("Money flow", "mfi(14)", "own", levels=[20, 80]), _s("On-balance volume", "obv()", "own"),
    _s("Relative volume", "volume / sma(volume, 20)[1]", "own", ["hist"], [1]),
    _s("Stochastic RSI", "r = rsi(close, 14)\nk = sma(100 * (r - lowest(r, 14)) / (highest(r, 14) - lowest(r, 14)), 3)\nk, sma(k, 3)", "own", levels=[20, 80]),
    _s("Williams %R", "-100 * (highest(high, 14) - close) / (highest(high, 14) - lowest(low, 14))", "own", levels=[-80, -20]),
    _s("Aroon", "100 * (25 - since_high(25)) / 25, 100 * (25 - since_low(25)) / 25", "own", levels=[30, 70]),
    _s("Rate of change 12", "roc(close, 12)", "own", levels=[0]),
    _s("Awesome oscillator", "sma(hl2, 5) - sma(hl2, 34)", "own", ["hist"]),
    _s("TRIX 15", "t = ema(ema(ema(log(close), 15), 15), 15)\nx = 10000 * change(t, 1)\nx, ema(x, 9)", "own", levels=[0]),
    _s("Chaikin money flow", "flow = when(high > low, ((close - low) - (high - close)) / max(high - low, 0.0001), 0) * volume\nsum(flow, 20) / sum(volume, 20)", "own", levels=[0]),
    _s("Force index 13", "ema(change(close, 1) * volume, 13)", "own", levels=[0]),
    _s("Vortex 14", "sum(abs(high - low[1]), 14) / sum(tr(), 14), sum(abs(low - high[1]), 14) / sum(tr(), 14)", "own", levels=[1]),
    _s("Choppiness 14", "100 * log(sum(tr(), 14) / (highest(high, 14) - lowest(low, 14))) / log(14)", "own", levels=[38.2, 61.8]),
    _s("Bollinger width %", "400 * stdev(close, 20) / sma(close, 20)", "own"),
    _s("Bollinger %B", "(close - sma(close, 20)) / (4 * stdev(close, 20)) + 0.5", "own", levels=[0, 1]),
    _s("Historical volatility 20", "100 * sqrt(252) * stdev(change(log(close), 1), 20)", "own"),
    _s("Z-score 20", "(close - sma(close, 20)) / stdev(close, 20)", "own", levels=[-2, 2]),
]
COLUMNS = [
    {"name": "RVol", "formula": "volume / sma(volume, 20)[1]"}, {"name": "RSI", "formula": "rsi(close, 14)"},
    {"name": "From 52w high %", "formula": "(close / highest(high, 252) - 1) * 100"},
    {"name": "vs 50-day %", "formula": "(close / sma(close, 50) - 1) * 100"},
    {"name": "ATR %", "formula": "atr(14) / close * 100"},
]
