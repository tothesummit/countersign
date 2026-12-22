"""Approval: the one place an ApprovedTicket is built.

A preview parks what it showed under a random token. The token is single-use, expires after
TOKEN_S, and is dropped when a newer preview replaces it. `redeem()` pops the token and is
the only caller of the ApprovedTicket constructor; a test fails the build if any other
module calls it. Broker adapters accept nothing else for place() and replace().
"""
from __future__ import annotations

import dataclasses
import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Literal

from countersign.types import Intent

TOKEN_S = 60            # a preview older than this describes another market
Kind = Literal["new", "replace", "flatten"]

_SEAL = object()        # private: the constructor refuses to run without it


@dataclass(frozen=True)
class ApprovedTicket:
    """An order the user approved, exactly as previewed. Immutable."""
    ticket_id: str
    kind: Kind
    account: str
    intent: Intent
    approved_at: float
    token_hash: str                     # links the approval record to the preview, without the token
    replaces: str | None = None         # broker order id, for kind == "replace"
    extra: dict = field(default_factory=dict)
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEAL:
            raise TypeError("ApprovedTicket is built only by countersign.order.approve.redeem()")


@dataclass
class Pending:
    ticket_id: str
    kind: Kind
    account: str
    intent: Intent
    summary: str
    at: float
    replaces: str | None = None
    extra: dict = field(default_factory=dict)


class TokenExpired(Exception):
    pass


_PENDING: dict[str, Pending] = {}
_LOCK = threading.Lock()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def hold(p: Pending, now: float | None = None) -> str:
    """Park a previewed action and hand back its token. Any earlier token is dropped:
    the approval panel shows one ticket, and only that one can be sent."""
    token = secrets.token_urlsafe(24)
    with _LOCK:
        _PENDING.clear()
        p.at = time.time() if now is None else now
        _PENDING[token] = p
    return token


def peek(token: str) -> Pending | None:
    with _LOCK:
        return _PENDING.get(token)


def drop_all() -> None:
    with _LOCK:
        _PENDING.clear()


def redeem(token: str, now: float | None = None) -> ApprovedTicket:
    """Spend a token. Raises TokenExpired if it is unknown, used, replaced or older than TOKEN_S."""
    now = time.time() if now is None else now
    with _LOCK:
        p = _PENDING.pop(token, None)
    if p is None or now - p.at > TOKEN_S:
        raise TokenExpired("That preview expired, was replaced or was already sent. Preview again.")
    return ApprovedTicket(ticket_id=p.ticket_id, kind=p.kind, account=p.account, intent=p.intent,
                          approved_at=now, token_hash=_hash(token), replaces=p.replaces,
                          extra=dict(p.extra), _seal=_SEAL)


def narrow(t: ApprovedTicket, qty: int) -> ApprovedTicket:
    """The same approved ticket for fewer shares (a flatten whose position shrank). Never more."""
    if not 0 < qty <= t.intent.qty:
        raise ValueError("an approved ticket can only shrink")
    return dataclasses.replace(t, intent=t.intent.model_copy(update={"qty": qty}))
