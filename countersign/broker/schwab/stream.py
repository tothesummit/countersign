"""Schwab's streaming level-one quotes and order book, shared by every open page.

One background connection, opened when a page starts watching and closed IDLE_S after the
last one leaves. Pages read it through events(), which yields only what changed.
"""
from __future__ import annotations

import asyncio
import logging
import ssl
import threading
import time

from countersign.broker.schwab import orders as so
from countersign.types import Depth

log = logging.getLogger(__name__)
IDLE_S = 30
SILENT_S = 45           # Schwab sends a heartbeat about every 10s; this long without one is a dead socket
PUSH_S = 0.2
FIELDS = {"LAST_PRICE": "last", "BID_PRICE": "bid", "ASK_PRICE": "ask", "BID_SIZE": "bid_size", "ASK_SIZE": "ask_size",
          "OPEN_PRICE": "open", "HIGH_PRICE": "high", "LOW_PRICE": "low", "CLOSE_PRICE": "prev_close",
          "NET_CHANGE_PERCENT": "change_pct", "TOTAL_VOLUME": "volume"}


class SchwabStream:
    def __init__(self, get_client):
        self._get = get_client
        self.quotes: dict[str, dict] = {}                # symbol -> {field: (version, value)}
        self.books: dict[str, tuple[int, dict]] = {}     # symbol -> (version, {"bids", "asks"})
        self._watch: dict[int, tuple[frozenset, str | None]] = {}
        self._version = 0
        self.status = "off"
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stopped = False

    def _bump(self) -> int:
        self._version += 1
        return self._version

    def on_quote(self, msg: dict) -> None:
        for c in msg.get("content", []):
            row = self.quotes.setdefault(so.plain(c["key"]), {})
            for src, name in FIELDS.items():
                if c.get(src) is not None:
                    row[name] = (self._bump(), c[src])

    def on_book(self, msg: dict) -> None:
        for c in msg.get("content", []):
            side = lambda k: [[x[f"{k}_PRICE"], x["TOTAL_VOLUME"]] for x in c.get(f"{k}S") or []]  # noqa: E731
            both = {"bids": side("BID"), "asks": side("ASK")}
            if both["bids"] or both["asks"]:        # the book a name doesn't trade on answers empty
                self.books[so.plain(c["key"])] = (self._bump(), both)

    def book(self, symbol: str) -> Depth | None:
        hit = self.books.get(symbol)
        return Depth(symbol=symbol, **hit[1]) if hit else None

    def _wanted(self) -> tuple[frozenset, frozenset]:
        pages = list(self._watch.values())
        return frozenset().union(*(s for s, _ in pages)), frozenset(d for _, d in pages if d)

    async def _session(self) -> None:
        import certifi
        from schwab.streaming import StreamClient
        sc = StreamClient(self._get(), ssl_context=ssl.create_default_context(cafile=certifi.where()))
        await sc.login()
        sc.add_level_one_equity_handler(self.on_quote)
        sc.add_nasdaq_book_handler(self.on_book)
        sc.add_nyse_book_handler(self.on_book)
        have_q: frozenset = frozenset()
        have_d: frozenset = frozenset()
        idle_since, heard = None, time.time()
        self.status = "live"
        try:
            while not self._stopped:
                want_q, want_d = self._wanted()
                if not want_q:
                    idle_since = idle_since or time.time()
                    if time.time() - idle_since > IDLE_S:
                        return
                else:
                    idle_since = None
                    if want_q != have_q:
                        await sc.level_one_equity_subs(sorted(map(so.stock, want_q)))
                        have_q = want_q
                    if want_d - have_d:         # each name trades on one of the two books; the other stays empty
                        for s in want_d - have_d:
                            self.books.pop(s, None)
                        await sc.nasdaq_book_subs(sorted(map(so.stock, want_d)))
                        await sc.nyse_book_subs(sorted(map(so.stock, want_d)))
                        have_d = want_d
                try:
                    await asyncio.wait_for(sc.handle_message(), 0.5)
                    heard = time.time()
                except asyncio.TimeoutError:
                    if time.time() - heard > SILENT_S:
                        raise ConnectionError("no heartbeat") from None
        finally:
            self.status = "off"
            try:
                await asyncio.wait_for(sc.logout(), 3)
            except Exception:  # noqa: BLE001 — the socket may already be gone
                pass

    def _run(self) -> None:
        wait = 1
        while not self._stopped:
            started = time.time()
            try:
                asyncio.run(self._session())
            except Exception:  # noqa: BLE001
                log.exception("Schwab stream dropped")
            self.quotes.clear()
            self.books.clear()
            with self._lock:
                if not self._watch:
                    self._thread = None
                    return
            self.status = "reconnecting"
            wait = 1 if time.time() - started > 60 else min(wait * 2, 60)
            time.sleep(wait)

    def _start(self) -> None:
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name="schwab-stream")
                self._thread.start()

    def changes(self, symbols: frozenset, depth: str | None, since: int) -> dict:
        q = {}
        for s in symbols:
            moved = {k: v for k, (ver, v) in list(self.quotes.get(s, {}).items()) if ver > since}
            if moved:
                q[s] = moved
        out: dict = {"q": q} if q else {}
        ver, book = self.books.get(depth or "", (0, None))
        if ver > since and book:
            out["book"] = {"symbol": depth, **book}
        return out

    async def events(self, symbols: list[str], depth: str | None):
        page = id(asyncio.current_task())
        self._watch[page] = (frozenset(symbols) | ({depth} if depth else frozenset()), depth)
        self._start()
        since, status = 0, None
        try:
            while True:
                if since > self._version:
                    since = 0
                now, out = self._version, self.changes(self._watch[page][0], depth, since)
                since = now
                if status != self.status:
                    status = out["stream"] = self.status
                yield out
                await asyncio.sleep(PUSH_S)
        finally:
            self._watch.pop(page, None)

    def stop(self) -> None:
        self._stopped = True

