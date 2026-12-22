"""Schwab, on schwab-py. Bring your own developer app; tokens live in the OS keychain.

- The OAuth token is read from and written to the keychain through schwab-py's access
  functions, never a token file.
- The refresh token lasts 7 days. auth_status() shows when it ends and warns inside 24 hours;
  after that every call raises AuthExpired. No cached data is served in its place.
- Fan-out calls share one 16-thread pool, never a thread per refresh.
- An order with children can't be replaced at Schwab: replace() cancels it, waits until Schwab
  confirms it gone, then places the new one; if the old one filled meanwhile, nothing is sent.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

from countersign import keys, options, scan
from countersign.broker.base import Adapter, AuthExpired, BrokerError, OrderRefused, rank
from countersign.broker.schwab import orders as so
from countersign.order.approve import ApprovedTicket
from countersign.types import (SYMBOL, Account, AuthStatus, Bar, BrokerPreview, Capabilities, Chain, Depth, Intent, Listing, OptionIntent,
                               OptionQuote, Order, OrderAck, Position, Quote)

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
CALLBACK = "https://127.0.0.1:8182"
REFRESH_S = 7 * 86400
WARN_S = 86400
POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="schwab")
MINUTES = {30: ("every_thirty_minutes", 270), 15: ("every_fifteen_minutes", 270), 10: ("every_ten_minutes", 270),
           5: ("every_five_minutes", 270), 1: ("every_minute", 48)}


def token_expiry(raw: str | None) -> float | None:
    """When the refresh token ends: 7 days from the token's creation."""
    if not raw:
        return None
    try:
        created = json.loads(raw).get("creation_timestamp")
    except (json.JSONDecodeError, AttributeError):
        return None
    return float(created) + REFRESH_S if created else None


def _ok(resp, what: str):
    if resp.status_code == 401:
        raise AuthExpired("Schwab refused the token (401). Log in again under Keys → Schwab.")
    if resp.status_code not in (200, 201):
        raise BrokerError(f"Schwab {what}: {resp.status_code} {resp.text[:200]}")
    return resp.json() if resp.content else None


def quote_row(sym: str, r: dict) -> Quote | None:
    q = r.get("quote")
    if not q:
        return None
    return Quote(symbol=sym, last=q.get("lastPrice"), bid=q.get("bidPrice"), ask=q.get("askPrice"),
                 bid_size=q.get("bidSize"), ask_size=q.get("askSize"), open=q.get("openPrice"), high=q.get("highPrice"),
                 low=q.get("lowPrice"), prev_close=q.get("closePrice"), volume=q.get("totalVolume"),
                 change_pct=q.get("netPercentChange"), at=(q.get("quoteTime") or 0) / 1000 or None)


def number(v) -> float | None:
    """Schwab writes -999 or NaN where it has no figure."""
    return float(v) if isinstance(v, (int, float)) and v == v and v > -999 else None


def option_row(symbol: str, r: dict) -> OptionQuote:
    """A chain entry, or a quote reply's fields: the two spell bid, ask and last differently."""
    f = lambda *names: next((x for n in names if (x := number(r.get(n))) is not None), None)  # noqa: E731
    iv = f("volatility")
    return OptionQuote(symbol=symbol, bid=f("bid", "bidPrice"), ask=f("ask", "askPrice"), last=f("last", "lastPrice") or None,
                       volume=f("totalVolume"), open_interest=f("openInterest"), iv=iv / 100 if iv and iv > 0 else None,
                       delta=f("delta"), gamma=f("gamma"), theta=f("theta"), vega=f("vega"))


def _no(status: int) -> type[BrokerError]:
    """A 4xx is Schwab saying no; anything else may still have gone through."""
    return OrderRefused if 400 <= status < 500 and status != 408 else BrokerError


class SchwabAdapter(Adapter):
    id = "schwab"
    name = "Schwab"
    poll_s = 2.0
    native = tuple(MINUTES)
    market_note = "Regular hours only."

    def __init__(self, client=None):
        self._client = client                   # tests pass a mock
        self._injected = client is not None
        self._lock = threading.Lock()
        self._hashes: dict[str, str] = {}       # account id -> Schwab hashValue
        self._labels: dict[str, str] = {}
        self._stream = None

    # ------------------------------------------------------------ auth
    def _expiry(self) -> float | None:
        return token_expiry(keys.get("schwab.token"))

    def _get(self):
        if self._injected:
            return self._client
        app_key, secret, raw = keys.get("schwab.app_key"), keys.get("schwab.app_secret"), keys.get("schwab.token")
        if not app_key or not secret:
            raise AuthExpired("No Schwab app key and secret. Add them under Keys → Schwab.")
        if not raw:
            raise AuthExpired("Not logged in to Schwab. Log in under Keys → Schwab.")
        exp = token_expiry(raw)
        if exp and time.time() > exp:
            raise AuthExpired("The Schwab login expired (it lasts 7 days). Log in again under Keys → Schwab.")
        with self._lock:
            if self._client is None:
                from schwab.auth import client_from_access_functions
                self._client = client_from_access_functions(
                    app_key, secret, token_read_func=lambda: json.loads(keys.get("schwab.token") or "{}"),
                    token_write_func=lambda tok, *a, **k: keys.put("schwab.token", json.dumps(tok)))
            return self._client

    def reset(self) -> None:
        if not self._injected:
            with self._lock:
                self._client = None
                self._hashes = {}

    def auth_status(self) -> AuthStatus:
        exp = self._expiry()
        if not self._injected and not (keys.get("schwab.app_key") and keys.get("schwab.app_secret")):
            return AuthStatus(ok=False, detail="No Schwab app key and secret")
        if not self._injected and not keys.get("schwab.token"):
            return AuthStatus(ok=False, detail="Not logged in to Schwab")
        if exp and time.time() > exp:
            return AuthStatus(ok=False, detail="The Schwab login expired. Log in again.", expires_at=exp)
        return AuthStatus(ok=True, detail="logged in", expires_at=exp, warn=bool(exp and exp - time.time() < WARN_S))

    @staticmethod
    def auth_url(app_key: str) -> tuple[str, object]:
        from schwab.auth import get_auth_context
        ctx = get_auth_context(app_key, CALLBACK)
        return ctx.authorization_url, ctx

    @staticmethod
    def finish_login(app_key: str, secret: str, ctx, received_url: str) -> None:
        from schwab.auth import client_from_received_url
        client_from_received_url(app_key, secret, ctx, received_url,
                                 lambda tok, *a, **k: keys.put("schwab.token", json.dumps(tok)))

    # ------------------------------------------------------------ accounts
    def _account_map(self) -> None:
        if self._hashes:
            return
        for a in _ok(self._get().get_account_numbers(), "account numbers"):
            num = str(a["accountNumber"])
            aid = f"schwab:{num[-4:]}"
            if self._hashes.get(aid, a["hashValue"]) != a["hashValue"]:
                self._hashes = {}
                raise BrokerError(f"Two of your Schwab accounts end in {num[-4:]}, so an order can't say which it means. Nothing was sent")
            self._hashes[aid] = a["hashValue"]

    def _hash(self, account: str) -> str:
        self._account_map()
        if account not in self._hashes:
            raise BrokerError(f"Unknown Schwab account {account}")
        return self._hashes[account]

    def _raw_accounts(self) -> list[dict]:
        c = self._get()
        return [x["securitiesAccount"] for x in _ok(c.get_accounts(fields=[c.Account.Fields.POSITIONS]), "accounts")]

    def search(self, text: str) -> list[Listing]:
        """Schwab matches a pattern against tickers and, separately, words in names."""
        words = re.sub(r"[^A-Za-z0-9 ./]", "", text).strip()
        if not words:
            return []
        c = self._get()
        P, found = c.Instrument.Projection, {}
        for pattern, how in ((re.escape(so.stock(words.upper())) + ".*", P.SYMBOL_REGEX), (words, P.DESCRIPTION_SEARCH)):
            for x in (_ok(c.get_instruments(pattern, how), "symbol search") or {}).get("instruments") or []:
                if x.get("assetType") in ("EQUITY", "ETF", "COLLECTIVE_INVESTMENT") and re.match(SYMBOL, s := so.plain(x["symbol"])):
                    found[s] = Listing(symbol=s, name=x.get("description") or "")
        return rank(words, list(found.values()))

    def capabilities(self) -> Capabilities:
        return Capabilities(order_types=["market", "limit", "stop", "stop_limit", "trailing_stop"], brackets=True,
                            extended_hours=True, broker_preview=True, depth=True, replace=True, scaled_exits=True, options=True)

    def accounts(self) -> list[Account]:
        out = []
        for a in self._raw_accounts():
            num = str(a["accountNumber"])
            aid = f"schwab:{num[-4:]}"
            bal, start = a.get("currentBalances") or {}, a.get("initialBalances") or {}
            value = bal.get("liquidationValue") or 0
            label = f"Schwab {a.get('type', '').title()} ····{num[-4:]}".replace("  ", " ")
            self._labels[aid] = label
            out.append(Account(id=aid, label=label, value=value, cash=bal.get("cashBalance") or 0,
                               buying_power=bal.get("buyingPower", bal.get("cashAvailableForTrading")) or 0,
                               day_pnl=value - start["liquidationValue"] if start.get("liquidationValue") else None))
        return out

    def positions(self, account: str | None = None) -> list[Position]:
        out = []
        for a in self._raw_accounts():
            aid = f"schwab:{str(a['accountNumber'])[-4:]}"
            if account and aid != account:
                continue
            for p in a.get("positions") or []:
                inst, qty = p["instrument"], p.get("longQuantity", 0) - p.get("shortQuantity", 0)
                option = inst.get("assetType") == "OPTION"
                if not qty or not (option or inst.get("assetType") in ("EQUITY", "COLLECTIVE_INVESTMENT")):
                    continue
                value = p.get("marketValue") or 0
                kind = {"symbol": options.parse(inst["symbol"]).symbol, "asset": "option", "price": value / qty / options.MULT,
                        "underlying": so.plain(inst.get("underlyingSymbol") or options.parse(inst["symbol"]).root)} if option else \
                    {"symbol": so.plain(inst["symbol"]), "price": value / qty}
                out.append(Position(account=aid, **kind, qty=qty,
                                    avg=p.get("taxLotAverageLongPrice") or p.get("averagePrice"),
                                    value=value, day_pnl=p.get("currentDayProfitLoss")))
        return sorted(out, key=lambda p: -abs(p.value))

    def orders(self, account: str | None = None) -> list[Order]:
        now = dt.datetime.now(dt.timezone.utc)
        raw = _ok(self._get().get_orders_for_all_linked_accounts(
            from_entered_datetime=now - dt.timedelta(days=60), to_entered_datetime=now), "orders")
        today = dt.datetime.now(ET).date()
        out = []
        for o in raw or []:
            aid = f"schwab:{str(o.get('accountNumber'))[-4:]}"
            if account and aid != account:
                continue
            for r in so.flatten(o, aid):
                ended = r.status in ("filled", "canceled", "rejected", "expired", "replaced")
                when = dt.datetime.fromtimestamp(r.entered, ET).date() if r.entered else None
                if not ended or when == today:
                    out.append(r)
        return out

    # ------------------------------------------------------------ market data
    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        if not symbols:
            return {}
        raw = _ok(self._get().get_quotes([so.stock(s) for s in symbols]), "quotes") or {}
        return {s: q for s in symbols if (q := quote_row(s, raw.get(so.stock(s)) or {}))}

    def market(self) -> list[tuple[Listing, Quote]]:
        """Schwab can't list the market, so the symbols come from Nasdaq's public file and the prices from Schwab."""
        rows = scan.listed()
        chunks = [[x.symbol for x in rows[i:i + 500]] for i in range(0, len(rows), 500)]
        client, raw = self._get(), {}
        for r in POOL.map(lambda c: client.get_quotes([so.stock(s) for s in c]), chunks):
            raw |= _ok(r, "quotes") or {}
        out = []
        for x in rows:
            d = raw.get(so.stock(x.symbol)) or {}
            if (r := d.get("regular") or {}).get("regularMarketTradeTime"):
                out.append((dt.datetime.fromtimestamp(r["regularMarketTradeTime"] / 1000, ET).date(), x,
                            Quote(symbol=x.symbol, last=r.get("regularMarketLastPrice"), change_pct=r.get("regularMarketPercentChange"),
                                  volume=(d.get("quote") or {}).get("totalVolume"))))
        return scan.today(out)

    def fetch_bars(self, symbol: str, minutes: int | None, days: int, ext: bool) -> list[Bar]:
        name, kept = MINUTES[minutes] if minutes else ("every_day", 12_000)
        end = dt.datetime.now(dt.timezone.utc)
        start = dt.datetime.combine(dt.datetime.now(ET).date() - dt.timedelta(days=min(days, kept)), dt.time(), ET)
        raw = _ok(getattr(self._get(), f"get_price_history_{name}")(so.stock(symbol), start_datetime=start, end_datetime=end,
                                                                  need_extended_hours_data=ext), "bars") or {}
        return [Bar(time=c["datetime"] // 1000 if minutes else dt.datetime.fromtimestamp(c["datetime"] / 1000, dt.timezone.utc).date().isoformat(),
                    **{k: c[k] for k in ("open", "high", "low", "close", "volume")}) for c in raw.get("candles", [])]

    # ------------------------------------------------------------ options
    def expirations(self, symbol: str) -> list[str]:
        raw = _ok(self._get().get_option_expiration_chain(so.stock(symbol)), "expirations") or {}
        return sorted({x["expirationDate"][:10] for x in raw.get("expirationList") or []})

    def chain(self, symbol: str, expiry: str) -> Chain:
        day = dt.date.fromisoformat(expiry)
        raw = _ok(self._get().get_option_chain(so.stock(symbol), from_date=day, to_date=day, include_underlying_quote=True), "option chain") or {}
        rows: dict[float, list] = {}
        for side, field in enumerate(("callExpDateMap", "putExpDateMap")):
            for strikes in (raw.get(field) or {}).values():
                for contracts in strikes.values():
                    for c in contracts:
                        if c.get("nonStandard"):
                            continue            # adjusted contracts don't deliver 100 shares: the arithmetic here would be wrong
                        o = options.parse(c["symbol"])
                        rows.setdefault(o.strike, [None, None])[side] = option_row(o.symbol, c)
        return Chain(symbol=symbol, expiry=expiry, spot=number((raw.get("underlying") or {}).get("last")) or number(raw.get("underlyingPrice")),
                     rows=[(k, *v) for k, v in sorted(rows.items())])

    def option_quotes(self, symbols: list[str]) -> dict[str, OptionQuote]:
        if not symbols:
            return {}
        raw = _ok(self._get().get_quotes([so.padded(s) for s in symbols]), "option quotes") or {}
        return {s: option_row(s, r["quote"]) for k, r in raw.items() if r.get("quote") for s in [options.parse(k).symbol]}

    def depth(self, symbol: str) -> Depth | None:
        return self._stream.book(symbol) if self._stream else None

    async def stream(self, symbols, depth):
        from countersign.broker.schwab.stream import SchwabStream
        if self._stream is None:
            self._stream = SchwabStream(self._get)
        async for out in self._stream.events(symbols, depth):
            yield out

    # ------------------------------------------------------------ orders
    def preview(self, intent: Intent) -> BrokerPreview:
        return so.parse_preview(_ok(self._get().preview_order(self._hash(intent.account), so.build_payload(intent)),
                                    "preview") or {})

    def _place_payload(self, account: str, payload: dict) -> OrderAck:
        resp = self._get().place_order(self._hash(account), payload)
        if resp.status_code not in (200, 201):
            raise _no(resp.status_code)(f"{resp.status_code} {resp.text[:200]}")
        loc = resp.headers.get("Location", "")
        return OrderAck(order_id=loc.rsplit("/", 1)[-1] if loc else None, status="accepted")

    def place(self, ticket: ApprovedTicket) -> OrderAck:
        if not isinstance(ticket, ApprovedTicket):
            raise TypeError("place() takes an ApprovedTicket")
        return self._place_payload(ticket.account, so.build_payload(ticket.intent))

    def _order(self, account: str, order_id: str) -> dict:
        raw = _ok(self._get().get_order(order_id, self._hash(account)), "order")
        o = so.find(raw or {}, order_id)
        if not o:
            raise BrokerError("That order is no longer at Schwab")
        return o

    def replace(self, ticket: ApprovedTicket) -> OrderAck:
        if not isinstance(ticket, ApprovedTicket):
            raise TypeError("replace() takes an ApprovedTicket")
        oid, account, i = ticket.replaces or "", ticket.account, ticket.intent
        o = self._order(account, oid)
        if o.get("status") in so.ENDED:
            raise BrokerError("That order is no longer working")
        if isinstance(i, OptionIntent):
            return self._replace_payload(account, oid, so.option_payload(i))
        old_qty = (o.get("orderLegCollection") or [{}])[0].get("quantity")
        price = i.stop if o.get("stopPrice") else i.limit
        new = so.changed_payload(o, price, i.qty if i.qty != old_qty else None)
        if so.needs_place_again(new):
            return self._place_again(account, oid, new)
        return self._replace_payload(account, oid, new)

    def _replace_payload(self, account: str, oid: str, new: dict) -> OrderAck:
        resp = self._get().replace_order(self._hash(account), oid, new)
        if resp.status_code not in (200, 201):
            raise _no(resp.status_code)(f"{resp.status_code} {resp.text[:200]}. The old order should still be working")
        loc = resp.headers.get("Location", "")
        return OrderAck(order_id=loc.rsplit("/", 1)[-1] if loc else None, status="accepted", detail="replaced")

    def _place_again(self, account: str, oid: str, payload: dict, wait_s: float = 0.5) -> OrderAck:
        """Cancel, see it gone, then place. Never both at once."""
        if not self.cancel(account, oid):
            raise BrokerError("Schwab refused to cancel the old order, so nothing changed")
        for _ in range(10):
            o = self._order(account, oid)
            if o.get("filledQuantity"):
                raise BrokerError("The old order filled before it could be cancelled. The new one was not sent")
            if o.get("status") in so.ENDED:
                break
            time.sleep(wait_s)
        else:
            raise BrokerError("The old order's cancel isn't confirmed, so the new one was not sent")
        try:
            ack = self._place_payload(account, payload)
        except BrokerError as e:
            raise type(e)(f"{e}. The old order is cancelled") from None
        return ack.model_copy(update={"detail": "Schwab can't edit an order with exits attached: cancelled and placed again"})

    def cancel(self, account: str, order_id: str) -> bool:
        resp = self._get().cancel_order(order_id, self._hash(account))
        return resp.status_code in (200, 201, 204)

    def close(self) -> None:
        if self._stream:
            self._stream.stop()
