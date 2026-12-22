"""How you actually trade, from the journal's own fills.

Fills pair first in, first out, per account and symbol, into round trips. Only fills this
program saw are here: trades placed elsewhere, or filled while it wasn't running, are not.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict, deque
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def round_trips(rows: list[dict]) -> tuple[list[dict], int]:
    """(closed trades oldest first, fills that closed something this journal never saw opened)."""
    lots: dict[tuple, deque] = defaultdict(deque)
    trips: list[dict] = []
    orphans = 0
    for r in rows:
        if r.get("event") != "fill" or not r.get("price") and r.get("price") != 0:
            continue
        sign = 1 if r["side"].startswith("buy") else -1
        closes = r["side"] in ("sell", "buy_to_cover") or r["side"].endswith("to_close")
        key, left = (r["account"], r["symbol"]), float(r["qty"])
        book = lots[key]
        while left and book and book[0]["sign"] != sign:
            lot = book[0]
            n = min(left, lot["qty"])
            pnl = (r["price"] - lot["price"]) * n * lot["sign"] * r.get("mult", 1)
            trips.append({"account": r["account"], "symbol": r["symbol"], "underlying": r.get("underlying") or r["symbol"],
                          "side": "long" if lot["sign"] > 0 else "short", "qty": n, "entry": lot["price"], "exit": r["price"],
                          "opened": lot["at"], "closed": r["at"], "ticket": lot["ticket"], "exit_ticket": r.get("ticket"),
                          "pnl": round(pnl, 2), "pct": round(pnl / (lot["price"] * n * r.get("mult", 1)) * 100, 2) if lot["price"] else None,
                          "minutes": round((dt.datetime.fromisoformat(r["at"]) - dt.datetime.fromisoformat(lot["at"])).total_seconds() / 60, 1)})
            lot["qty"] -= n
            left -= n
            if not lot["qty"]:
                book.popleft()
        if left and closes:
            orphans += 1
        elif left:
            book.append({"sign": sign, "qty": left, "price": r["price"], "at": r["at"], "ticket": r.get("ticket")})
    return trips, orphans


def stats(trips: list[dict]) -> dict:
    wins, losses = [t["pnl"] for t in trips if t["pnl"] > 0], [t["pnl"] for t in trips if t["pnl"] < 0]
    n, total = len(trips), sum(t["pnl"] for t in trips)
    peak = run = drop = 0.0
    for t in sorted(trips, key=lambda t: t["closed"]):
        run += t["pnl"]
        peak = max(peak, run)
        drop = max(drop, peak - run)
    return {"trades": n, "pnl": round(total, 2), "win_rate": round(len(wins) / n * 100, 1) if n else None,
            "avg_win": round(sum(wins) / len(wins), 2) if wins else None, "avg_loss": round(sum(losses) / len(losses), 2) if losses else None,
            "profit_factor": round(sum(wins) / -sum(losses), 2) if losses else None, "expectancy": round(total / n, 2) if n else None,
            "max_drawdown": round(drop, 2)}


def _held(minutes: float) -> str:
    return next(name for top, name in ((15, "under 15 min"), (60, "15 to 60 min"), (390, "1 hour to a session"), (7200, "1 to 5 days"),
                                       (float("inf"), "over 5 days")) if minutes < top)


def review(rows: list[dict], account: str | None = None) -> dict:
    trips, orphans = round_trips([r for r in rows if not account or r.get("account") in (None, account)])
    notes: dict[str, list] = defaultdict(list)
    for r in rows:
        if r.get("event") == "note":
            notes[r["ticket"]].append({"at": r["at"], "text": r["text"], "tags": r.get("tags", [])})
    for t in trips:
        t["notes"] = notes.get(t["ticket"], [])

    def by(key) -> list[dict]:
        groups: dict[str, list] = defaultdict(list)
        for t in trips:
            for k in key(t):
                groups[k].append(t)
        return sorted(({"name": k, **stats(v)} for k, v in groups.items()), key=lambda r: -r["pnl"])
    hour = lambda t: [f"{dt.datetime.fromisoformat(t['opened']).astimezone(ET).hour:02d}:00"]  # noqa: E731
    return {"stats": stats(trips), "orphans": orphans, "trips": list(reversed(trips)),
            "by": {"symbol": by(lambda t: [t["underlying"]]), "side": by(lambda t: [t["side"]]), "hour": sorted(by(hour), key=lambda r: r["name"]),
                   "held": by(lambda t: [_held(t["minutes"])]), "tag": by(lambda t: {g for n in t["notes"] for g in n["tags"]})}}
