"""The broker adapter interface. One class per broker; the rest of the program sees only this.

place() and replace() accept only an ApprovedTicket, which only approve.redeem() can build.
Read methods may raise AuthExpired: the caller shows it and never falls back to cached data.
"""
from __future__ import annotations

import abc
import asyncio
from collections.abc import AsyncIterator

from countersign import bars as intervals
from countersign.order.approve import ApprovedTicket
from countersign.types import (Account, AuthStatus, Bar, BrokerPreview, Capabilities, Chain, Depth, Headline, Intent, Listing,
                               OptionQuote, Order, OrderAck, Position, Quote)


class BrokerError(RuntimeError):
    pass


class OrderRefused(BrokerError):
    """The broker answered and said no. Unlike a timeout, nothing is in doubt."""


class AuthExpired(BrokerError):
    """Credentials are missing or expired. A hard stop: no cached fallback is ever served."""


def rank(text: str, rows: list[Listing], top: int = 12) -> list[Listing]:
    """The exact ticker, then tickers that start with it, then names, the plainest first."""
    t = text.strip().upper()

    def place(r: Listing) -> tuple | None:
        name = r.name.upper()
        n = 0 if r.symbol == t else 1 if r.symbol.startswith(t) else 2 if name.startswith(t) else 3 if f" {t}" in name else None
        return None if n is None else (n, len(name) if n > 1 else 0, len(r.symbol), r.symbol)
    return sorted((r for r in rows if place(r)), key=place)[:top] if t else []


class Adapter(abc.ABC):
    id: str = "base"
    name: str = "Broker"
    poll_s: float = 2.0                 # quote polling interval when there is no push stream
    native: tuple[int, ...] = (1, 5, 15, 30)    # minute bar sizes the broker serves itself
    market_note: str = ""               # what to know about market()'s prices, shown under a scan

    @abc.abstractmethod
    def capabilities(self) -> Capabilities: ...

    @abc.abstractmethod
    def auth_status(self) -> AuthStatus: ...

    @abc.abstractmethod
    def accounts(self) -> list[Account]: ...

    @abc.abstractmethod
    def positions(self, account: str | None = None) -> list[Position]: ...

    @abc.abstractmethod
    def orders(self, account: str | None = None) -> list[Order]:
        """Working orders and today's ended ones."""

    @abc.abstractmethod
    def quotes(self, symbols: list[str]) -> dict[str, Quote]: ...

    def bars(self, symbol: str, tf: str, days: int | None = None, ext: bool = False) -> list[Bar]:
        """Oldest first, at any interval. `days`: calendar days back intraday, a bar count from D up."""
        return intervals.build(tf, self.native, lambda minutes, back: self.fetch_bars(symbol, minutes, back, ext), days)

    @abc.abstractmethod
    def fetch_bars(self, symbol: str, minutes: int | None, days: int, ext: bool) -> list[Bar]:
        """Bars at one native size (None: daily) going back `days` calendar days."""

    def expirations(self, symbol: str) -> list[str]:
        """Option expiry dates, ISO, soonest first."""
        raise BrokerError(f"{self.name} options aren't supported")

    def chain(self, symbol: str, expiry: str) -> Chain:
        raise BrokerError(f"{self.name} options aren't supported")

    def option_quotes(self, symbols: list[str]) -> dict[str, OptionQuote]:
        """Keyed by the unpadded option symbol."""
        raise BrokerError(f"{self.name} options aren't supported")

    def search(self, text: str) -> list[Listing]:
        """Symbols matching a ticker or a company name, best first."""
        return []

    def news(self, symbol: str) -> list[Headline]:
        """Recent headlines, newest first. Shown to the user, never acted on."""
        raise BrokerError(f"{self.name} doesn't supply news")

    def market(self) -> list[tuple[Listing, Quote]]:
        """Every US stock and fund that traded in the latest regular session: its price, change and volume. Slow: callers cache it."""
        raise BrokerError(f"{self.name} can't scan the market")

    def depth(self, symbol: str) -> Depth | None:
        """The order book, where the broker gives one."""
        return None

    @abc.abstractmethod
    def preview(self, intent: Intent) -> BrokerPreview:
        """Broker-side validation. Routes nothing."""

    @abc.abstractmethod
    def place(self, ticket: ApprovedTicket) -> OrderAck: ...

    @abc.abstractmethod
    def replace(self, ticket: ApprovedTicket) -> OrderAck:
        """Move or resize the order ticket.replaces to ticket.intent's price and size."""

    @abc.abstractmethod
    def cancel(self, account: str, order_id: str) -> bool: ...

    async def stream(self, symbols: list[str], depth: str | None) -> AsyncIterator[dict]:
        """Quote changes as {"q": {sym: fields}, "book": {...}}. The default polls quotes()."""
        last: dict[str, dict] = {}
        while True:
            qs = await asyncio.to_thread(self.quotes, symbols)
            moved = {}
            for s, q in qs.items():
                d = q.model_dump(exclude_none=True)
                diff = {k: v for k, v in d.items() if last.get(s, {}).get(k) != v}
                if diff:
                    moved[s] = diff
                last[s] = d
            out: dict = {"q": moved} if moved else {}
            if depth:
                book = await asyncio.to_thread(self.depth, depth)
                if book:
                    out["book"] = book.model_dump()
            yield out
            await asyncio.sleep(self.poll_s)

    def reset(self) -> None:
        """Keys or the login changed: build the next client from the keychain."""

    def close(self) -> None:
        pass
