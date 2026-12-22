"""Options arithmetic: contract symbols, Black-Scholes, profit curves, worst loss, coverage.

Pure functions. Legs are anything with .symbol, .action and .ratio. Net prices are per share:
above zero you pay, below zero you collect. Prices assume European exercise and no dividends, so
they are estimates for American contracts; the broker's own bid and ask are what orders use.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
OSI = re.compile(r"^([A-Z]{1,5}\d?) *(\d{6})([CP])(\d{8})$")
MULT = 100
RATE = 0.04             # the yearly interest rate the estimates use


@dataclass(frozen=True)
class Contract:
    root: str
    expiry: dt.date
    right: str                          # "C" or "P"
    strike: float

    @property
    def symbol(self) -> str:
        return f"{self.root}{self.expiry:%y%m%d}{self.right}{round(self.strike * 1000):08d}"

    @property
    def name(self) -> str:
        return f"{self.root} {self.expiry:%b} {self.expiry.day} '{self.expiry:%y} {self.strike:g} {'call' if self.right == 'C' else 'put'}"


def parse(symbol: str) -> Contract:
    """`SPY270115C00500000`, or the padded form brokers print."""
    m = OSI.match(symbol)
    if not m:
        raise ValueError(f"{symbol} is not an option symbol")
    return Contract(m[1], dt.datetime.strptime(m[2], "%y%m%d").date(), m[3], int(m[4]) / 1000)


def belongs(root: str, underlying: str) -> bool:
    """A root is its underlying's ticker, sometimes with a digit (adjusted) or W / P (index weeklies)."""
    base = re.sub(r"[^A-Z]", "", underlying)
    return root == base or (root[:-1] == base and (root[-1].isdigit() or root[-1] in "WP"))


def years(expiry: dt.date, now: dt.datetime | None = None) -> float:
    """Time left to the 4pm New York close on expiry day, in years."""
    end = dt.datetime.combine(expiry, dt.time(16), ET)
    return max(0.0, (end - (now or dt.datetime.now(ET))).total_seconds() / (365 * 86400))


# ---------------------------------------------------------------- pricing
def _cdf(x: float) -> float:
    return (1 + math.erf(x / math.sqrt(2))) / 2


def intrinsic(right: str, strike: float, spot: float) -> float:
    return max(0.0, spot - strike if right == "C" else strike - spot)


def price(right: str, strike: float, spot: float, t: float, iv: float, rate: float = RATE) -> float:
    if t <= 0 or iv <= 0 or spot <= 0:
        return intrinsic(right, strike, max(spot, 0.0))
    s = iv * math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + iv * iv / 2) * t) / s
    k = strike * math.exp(-rate * t)
    if right == "C":
        return spot * _cdf(d1) - k * _cdf(d1 - s)
    return k * _cdf(s - d1) - spot * _cdf(-d1)


def greeks(right: str, strike: float, spot: float, t: float, iv: float, rate: float = RATE) -> dict:
    """Per share: delta and gamma per $1, theta per calendar day, vega per point of volatility."""
    if t <= 0 or iv <= 0 or spot <= 0:
        inside = spot > strike if right == "C" else spot < strike
        return {"delta": (1.0 if right == "C" else -1.0) if inside else 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    s = iv * math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + iv * iv / 2) * t) / s
    pdf, k = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi), strike * math.exp(-rate * t)
    sign = 1 if right == "C" else -1
    theta = -spot * pdf * iv / (2 * math.sqrt(t)) - sign * rate * k * _cdf(sign * (d1 - s))
    return {"delta": _cdf(d1) if right == "C" else _cdf(d1) - 1, "gamma": pdf / (spot * s), "theta": theta / 365,
            "vega": spot * pdf * math.sqrt(t) / 100}


def implied_vol(right: str, strike: float, spot: float, t: float, paid: float, rate: float = RATE) -> float | None:
    """The volatility that explains a price, or None when none does."""
    if t <= 0 or paid <= price(right, strike, spot, t, 1e-4, rate) or paid >= price(right, strike, spot, t, 5, rate):
        return None
    lo, hi = 1e-4, 5.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if price(right, strike, spot, t, mid, rate) < paid else (lo, mid)
    return (lo + hi) / 2


# ---------------------------------------------------------------- legs
def sign(leg) -> int:
    return 1 if leg.action.startswith("buy") else -1


def kind(legs) -> str:
    """What traders call this set of legs."""
    cs = sorted(((parse(x.symbol), sign(x) * x.ratio) for x in legs), key=lambda p: (p[0].expiry, p[0].strike, p[0].right))
    if len(cs) == 1:
        return "single"
    rights, expiries = {c.right for c, _ in cs}, {c.expiry for c, _ in cs}
    strikes, n = [c.strike for c, _ in cs], [q for _, q in cs]
    flat = sum(n) == 0
    if len(cs) == 2 and abs(n[0]) == abs(n[1]):
        if len(expiries) == 2:
            return "custom" if len(rights) > 1 or not flat else "calendar" if strikes[0] == strikes[1] else "diagonal"
        if len(rights) == 1:
            return "vertical" if flat else "custom"
        if not flat:
            return "straddle" if strikes[0] == strikes[1] else "strangle"
        return "custom"
    if len(expiries) > 1:
        return "custom"
    if len(cs) == 3 and len(rights) == 1 and flat and n[0] == n[2] and strikes[1] - strikes[0] == strikes[2] - strikes[1]:
        return "butterfly"
    if len(cs) == 4 and flat and n[0] == -n[1] == -n[2] == n[3]:
        if len(rights) == 1:
            return "condor"
        if [c.right for c, _ in cs] in (["P", "P", "C", "C"], ["P", "C", "P", "C"]) and cs[0][0].right == "P" and cs[3][0].right == "C":
            return "iron condor" if strikes[1] < strikes[2] else "iron butterfly"
    return "custom"


def describe(legs) -> str:
    cs = [parse(x.symbol) for x in legs]
    k = kind(legs)
    if k == "single":
        return cs[0].name
    side = {1: "+", -1: "-"}
    parts = ", ".join(f"{side[sign(x)]}{x.ratio} {c.strike:g}{c.right}" + (f" {c.expiry:%b} {c.expiry.day}" if len({y.expiry for y in cs}) > 1 else "")
                      for x, c in zip(legs, cs))
    when = "" if len({c.expiry for c in cs}) > 1 else f" {cs[0].expiry:%b} {cs[0].expiry.day} '{cs[0].expiry:%y}"
    return f"{cs[0].root}{when} {k if k != 'custom' else 'spread'} ({parts})"


# ---------------------------------------------------------------- risk
def at_expiry(legs, net: float, spot: float) -> float:
    """Profit per one unit of the order, in dollars, if every leg ended with the stock at `spot`."""
    v = sum(sign(x) * x.ratio * intrinsic((c := parse(x.symbol)).right, c.strike, spot) for x in legs)
    return (v - net) * MULT


def worst(legs, net: float, also: tuple[float, ...] = (), covered: bool = False) -> float | None:
    """The most one unit can lose at expiry, in dollars; None means there is no limit.

    A long leg that ends before a short leg protects nothing, so it is left out. With
    `covered`, what you hold stands behind any extra short calls; `also` adds stock prices to test.
    """
    cs = [(x, parse(x.symbol)) for x in legs]
    ends = max((c.expiry for x, c in cs if sign(x) < 0), default=None)
    kept = [x for x, c in cs if sign(x) < 0 or ends is None or c.expiry >= ends]
    if not covered and sum(sign(x) * x.ratio for x in kept if parse(x.symbol).right == "C") < 0:
        return None
    points = {0.0, *also, *(c.strike for _, c in cs)}
    return max(0.0, -min(at_expiry(kept, net, s) for s in points))


def best(legs, net: float) -> float | None:
    """The most one unit can make at expiry; None means no limit, or not knowable across expiries."""
    cs = [parse(x.symbol) for x in legs]
    if len({c.expiry for c in cs}) > 1 or sum(sign(x) * x.ratio for x, c in zip(legs, cs) if c.right == "C") > 0:
        return None
    return max(at_expiry(legs, net, s) for s in {0.0, *(c.strike for c in cs)})


def uncovered_calls(held: dict[str, float], shares: float) -> int:
    """Short calls with nothing behind them. held: option symbol → signed contracts. A long call
    covers one short call it outlasts; 100 shares cover one. The longest shorts are matched first."""
    calls = [(parse(s), q) for s, q in held.items() if q]
    shorts = sorted((c.expiry for c, q in calls if c.right == "C" and q < 0 for _ in range(int(-q))), reverse=True)
    longs = sorted((c.expiry for c, q in calls if c.right == "C" and q > 0 for _ in range(int(q))), reverse=True)
    bare = 0
    for end in shorts:
        if longs and longs[0] >= end:
            longs.pop(0)
        else:
            bare += 1
    return max(0, bare - max(0, int(shares // MULT)))


# ---------------------------------------------------------------- the picture
def analyze(legs, qty: int, net: float, spot: float, ivs: dict[str, float], *, shares: float = 0, share_cost: float = 0,
            days: float = 0, iv_shift: float = 0, now: dt.datetime | None = None, steps: int = 160) -> dict:
    """Profit against stock price at the first expiry and on a chosen day, with the numbers traders
    read off it. `iv_shift` is in points. `shares` adds stock held alongside."""
    now = now or dt.datetime.now(ET)
    cs = [(x, parse(x.symbol), max(0.01, ivs.get(x.symbol, 0.3) + iv_shift / 100)) for x in legs]
    first = min(years(c.expiry, now) for _, c, _ in cs)
    then = min(first, days / 365)

    def value(s: float, gone: float) -> float:
        opt = sum(sign(x) * x.ratio * price(c.right, c.strike, s, max(0.0, years(c.expiry, now) - gone), v) for x, c, v in cs)
        return (opt - net) * MULT * qty + shares * (s - share_cost)

    iv = sum(v for *_, v in cs) / len(cs)
    sd = iv * math.sqrt(max(first, 1 / 365))
    strikes = [c.strike for _, c, _ in cs]
    lo = max(0.01, min(spot * math.exp(-3 * sd), min(strikes) * 0.95))
    hi = max(spot * math.exp(3 * sd), max(strikes) * 1.05)
    xs = sorted({*(lo + (hi - lo) * i / steps for i in range(steps + 1)), *strikes, spot})
    end = [value(s, first) for s in xs]
    even = [a + (b - a) * -p / (q - p) for a, b, p, q in zip(xs, xs[1:], end, end[1:]) if p * q < 0]
    even += [s for s, a, p, b in zip(xs[1:], end, end[1:], end[2:]) if p == 0 and a and b]      # a flat run at zero is not a break-even

    # Chance: the stock's lognormal spread at the first expiry, in 400 equal slices of probability
    wins = 0
    if first > 0:
        from statistics import NormalDist
        z = NormalDist()
        mean = math.log(spot) + (RATE - iv * iv / 2) * first
        wins = sum(value(math.exp(mean + iv * math.sqrt(first) * z.inv_cdf((i + 0.5) / 400)), first) > 0 for i in range(400)) / 400
    sums = {"delta": shares, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    for x, c, v in cs:
        for k, g in greeks(c.right, c.strike, spot, years(c.expiry, now) - then, v).items():
            sums[k] += sign(x) * x.ratio * qty * MULT * g
    loss, gain = worst(legs, net), best(legs, net)
    r = lambda v: None if v is None else round(v, 2)  # noqa: E731
    return {"points": [[round(s, 4), r(value(s, then)), r(e)] for s, e in zip(xs, end)], "spot": spot,
            "now": r(value(spot, then)), "breakevens": [round(s, 2) for s in sorted(set(even))],
            "max_loss": None if shares else r(loss and loss * qty), "max_gain": None if shares else r(gain and gain * qty),
            "unlimited_loss": not shares and loss is None, "mixed": len({c.expiry for _, c, _ in cs}) > 1,
            "chance": round(wins, 3) if first > 0 else None, "days": round(first * 365, 2), "iv": round(iv * 100, 2),
            "one_sd": [round(spot * math.exp(-sd), 2), round(spot * math.exp(sd), 2)], "greeks": {k: round(v, 4) for k, v in sums.items()}}
