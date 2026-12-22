"""Append-only JSONL journal: text → intent → gate → broker preview → approval → ack → fills.

Every record of one order shares its `ticket`. Nothing credential-shaped goes in: callers pass
plain dicts and `write()` refuses keys that look like secrets.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
from collections import deque

from countersign import paths

log = logging.getLogger(__name__)
_lock = threading.Lock()
FORBIDDEN = ("token", "secret", "password", "api_key", "key_id", "authorization")


def _clean(row: dict) -> dict:
    for k in row:
        if any(f in k.lower() for f in FORBIDDEN) and k != "token_hash":
            raise ValueError(f"journal refuses a field named {k!r}")
    return row


def write(event: str, **fields) -> dict:
    row = _clean({"at": dt.datetime.now().astimezone().isoformat(timespec="milliseconds"), "event": event, **fields})
    line = json.dumps(row, default=str)
    with _lock, paths.journal_file().open("a") as f:
        f.write(line + "\n")
    return row


def write_after(event: str, **fields) -> None:
    """For records written after the broker already has the order: a failed write must not
    make a sent order look failed."""
    try:
        write(event, **fields)
    except (OSError, ValueError):
        log.exception("journal write failed: %s", event)


def tail(n: int = 200, ticket: str | None = None) -> list[dict]:
    f = paths.journal_file()
    if not f.exists():
        return []
    rows: deque = deque(maxlen=n)
    with f.open() as fh:
        for line in fh:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ticket is None or r.get("ticket") == ticket:
                rows.append(r)
    return list(rows)


def orders_today(account: str | None = None) -> int:
    """Orders sent today, from the journal: what the per-day caps count."""
    today = dt.date.today().isoformat()
    return sum(1 for r in tail(5000) if r["event"] == "sent" and r["at"][:10] == today
               and (account is None or r.get("account") == account))


def ticket_for(order_id: str | None, *others: str | None) -> str | None:
    """The ticket a broker order came from, for linking fills to their approval."""
    want = {x for x in (order_id, *others) if x}
    for r in reversed(tail(2000)):
        if r["event"] == "sent" and r.get("order_id") in want:
            return r.get("ticket")
    return None
