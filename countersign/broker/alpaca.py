"""Alpaca, over its REST API. Paper by default; live is the same adapter with live=True.

Alpaca has no broker-side preview, so preview() runs local checks only and says so on the ticket.
Quotes come from the data API (IEX feed by default, which the free plan includes) by polling.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import httpx

from countersign import keys, options, scan
from countersign.broker.base import Adapter, AuthExpired, BrokerError, OrderRefused, rank
from countersign.order.approve import ApprovedTicket
from countersign.types import (Account, AuthStatus, Bar, BrokerPreview, Capabilities, Chain, Headline, Intent, Listing,
                               OptionIntent, OptionQuote, Order, OrderAck, OrderIntent, OrderLeg, Position, Quote)

ET = ZoneInfo("America/New_York")
PAPER = "https://paper-api.alpaca.markets"
LIVE = "https://api.alpaca.markets"
DATA = "https://data.alpaca.markets"
STATUS = {"new": "working", "accepted": "working", "pending_new": "working", "partially_filled": "working",
          "pending_replace": "working", "pending_cancel": "working", "accepted_for_bidding": "working",
          "held": "pending", "calculated": "working", "stopped": "working", "suspended": "working",
          "filled": "filled", "done_for_day": "expired", "canceled": "canceled", "expired": "expired",
          "replaced": "replaced", "rejected": "rejected"}


def px(v: float) -> str:
    """Cents from $1 up, hundredths of a cent below."""
    return f"{v:.2f}" if v >= 1 else f"{v:.4f}"


def _day(at: str | None) -> dt.date | None:
    return dt.datetime.fromisoformat(re.sub(r"\.\d+", "", at).replace("Z", "+00:00")).astimezone(ET).date() if at else None


def option_row(symbol: str, d: dict) -> OptionQuote:
    q, g = d.get("latestQuote") or {}, d.get("greeks") or {}
    return OptionQuote(symbol=symbol, bid=q.get("bp"), ask=q.get("ap"), last=(d.get("latestTrade") or {}).get("p"),
                       volume=(d.get("dailyBar") or {}).get("v"), iv=d.get("impliedVolatility"),
                       **{k: g.get(k) for k in ("delta", "gamma", "theta", "vega")})


def option_body(i: OptionIntent) -> dict:
    """One contract is an ordinary order; two to four legs are one multi-leg order at a signed net price."""
    body: dict = {"qty": str(i.qty), "type": i.type, "time_in_force": i.tif}
    leg = lambda x: {"symbol": x.symbol, "side": x.action.split("_")[0], "position_intent": x.action}  # noqa: E731
    if len(i.legs) == 1:
        body |= leg(i.legs[0])
        if i.limit is not None:
            body["limit_price"] = f"{abs(i.limit):.2f}"
        return body
    body |= {"order_class": "mleg", "legs": [leg(x) | {"ratio_qty": str(x.ratio)} for x in i.legs]}
    if i.limit is not None:
        body["limit_price"] = f"{i.limit:.2f}"
    return body


def order_body(i: Intent) -> dict:
    """An intent as Alpaca's POST /v2/orders body."""
    if isinstance(i, OptionIntent):
        return option_body(i)
    body: dict = {"symbol": i.symbol, "qty": str(i.qty), "side": "buy" if i.buying else "sell",
                  "type": i.type, "time_in_force": "cls" if i.tif == "close" else i.tif}
    if i.type == "oco":
        return body | {"type": "limit", "order_class": "oco", "take_profit": {"limit_price": px(i.limit)},
                       "stop_loss": {"stop_price": px(i.stop)}}
    if i.limit is not None:
        body["limit_price"] = px(i.limit)
    if i.stop is not None:
        body["stop_price"] = px(i.stop)
    if i.trail is not None:
        body["trail_percent" if i.trail_unit == "percent" else "trail_price"] = str(i.trail)
    if i.session == "extended":
        body["extended_hours"] = True
    if i.bracket:
        b = i.bracket
        body["order_class"] = "bracket" if b.stop and b.target else "oto"
        if b.target:
            body["take_profit"] = {"limit_price": px(b.target)}
        if b.stop:
            body["stop_loss"] = {"stop_price": px(b.stop)}
    return body


def parse_order(o: dict, account: str, parent: str | None = None) -> list[Order]:
    """One row per order, bracket legs after their parent."""
    side = o.get("side", "buy")
    pos_intent = o.get("position_intent") or ""
    s = {"buy": "buy_to_cover" if pos_intent == "buy_to_close" else "buy",
         "sell": "sell_short" if pos_intent == "sell_to_open" else "sell"}[side]
    f = lambda k: float(o[k]) if o.get(k) not in (None, "") else None  # noqa: E731
    t = o.get("type") or o.get("order_type") or "market"
    st = STATUS.get(o.get("status", ""), "working")
    if o.get("order_class") == "mleg" or options.OSI.match(o.get("symbol") or ""):
        return [_option_order(o, account, st, f)]
    rows = [Order(id=o["id"], account=account, symbol=o["symbol"], side=s, qty=f("qty") or 0, filled=f("filled_qty") or 0,
                  type=t if t in ("market", "limit", "stop", "stop_limit", "trailing_stop") else "market",
                  limit=f("limit_price"), stop=f("stop_price"), trail=f("trail_percent") or f("trail_price"),
                  tif="close" if o.get("time_in_force") == "cls" else o.get("time_in_force", "day"), status=st, fill_price=f("filled_avg_price"), parent=parent,
                  cancelable=st in ("working", "pending"),
                  entered=dt.datetime.fromisoformat(o["submitted_at"].replace("Z", "+00:00")).timestamp()
                  if o.get("submitted_at") else None)]
    for leg in o.get("legs") or []:
        rows += parse_order(leg, account, o["id"])
    return rows


def _option_order(o: dict, account: str, status: str, f) -> Order:
    raw = o.get("legs") or [o]
    legs = [OrderLeg(symbol=x["symbol"], action=x.get("position_intent") or f"{x['side']}_to_open",
                     ratio=int(float(x.get("ratio_qty") or 1)), fill_price=float(x["filled_avg_price"]) if x.get("filled_avg_price") else None)
            for x in raw]
    one = len(legs) == 1 and legs[0].action.startswith("sell")      # a single sale is priced unsigned: make it a credit
    net = lambda v: None if v is None else -v if one else v  # noqa: E731
    limit = net(f("limit_price"))
    root = options.parse(legs[0].symbol).root
    return Order(id=o["id"], account=account, symbol=root, side="sell" if one or (limit or 0) < 0 else "buy", qty=f("qty") or 0,
                 filled=f("filled_qty") or 0, type="market" if o.get("type") == "market" else "limit", limit=limit,
                 tif=o.get("time_in_force", "day"), status=status, fill_price=net(f("filled_avg_price")), legs=legs,
                 desc=options.describe(legs), cancelable=status in ("working", "pending"),
                 entered=dt.datetime.fromisoformat(o["submitted_at"].replace("Z", "+00:00")).timestamp() if o.get("submitted_at") else None)


class AlpacaAdapter(Adapter):
    id = "alpaca"
    name = "Alpaca"
    poll_s = 2.0
    market_note = "Regular hours only, 15 minutes old: Alpaca's free full-market feed."

    def __init__(self, live: bool = False, feed: str = "iex", client: httpx.Client | None = None):
        self.live, self.feed = live, feed
        self.base = LIVE if live else PAPER
        self.name = "Alpaca" if live else "Alpaca paper"
        self.account_id = f"alpaca:{'live' if live else 'paper'}"
        self._client = client
        self._injected = client is not None
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="alpaca")
        self._lock = threading.Lock()
        self._label: str | None = None
        self._listed: list[Listing] = []
        self._otc: set[str] = set()

    # ------------------------------------------------------------ http
    def _http(self) -> httpx.Client:
        with self._lock:
            if self._client is None:
                kid, sec = keys.get("alpaca.key_id"), keys.get("alpaca.secret")
                if not kid or not sec:
                    raise AuthExpired("No Alpaca keys. Add them under Keys (they go to the OS keychain).")
                self._client = httpx.Client(timeout=15, headers={"APCA-API-KEY-ID": kid, "APCA-API-SECRET-KEY": sec})
            return self._client

    def _req(self, method: str, url: str, **kw) -> httpx.Response:
        r = self._http().request(method, url, **kw)
        # On an order, 403 is an answer about the order (too little buying power, no such shares), not about the keys
        if r.status_code == 401 or r.status_code == 403 and method == "GET":
            raise AuthExpired(f"Alpaca refused the keys ({r.status_code}). Check them under Keys.")
        return r

    def _json(self, method: str, url: str, **kw):
        r = self._req(method, url, **kw)
        if method in ("POST", "PATCH") and 400 <= r.status_code < 500 and r.status_code != 408:
            try:
                why = r.json()["message"]
            except (ValueError, KeyError, TypeError):
                why = r.text[:200]
            raise OrderRefused(f"{why} ({r.status_code})")
        if r.status_code >= 300:
            raise BrokerError(f"Alpaca {method} {url.split('.markets')[-1]}: {r.status_code} {r.text[:200]}")
        return r.json() if r.content else None

    # ------------------------------------------------------------ read
    def capabilities(self) -> Capabilities:
        return Capabilities(order_types=["market", "limit", "stop", "stop_limit", "trailing_stop"], brackets=True,
                            extended_hours=True, broker_preview=False, depth=False, replace=True, fractional=True, options=True, news=True)

    def auth_status(self) -> AuthStatus:
        try:
            self._json("GET", f"{self.base}/v2/account")
        except AuthExpired as e:
            return AuthStatus(ok=False, detail=str(e))
        except (BrokerError, httpx.HTTPError) as e:
            return AuthStatus(ok=False, detail=f"Alpaca unreachable: {e}")
        return AuthStatus(ok=True, detail="paper trading" if not self.live else "LIVE trading")

    def accounts(self) -> list[Account]:
        a = self._json("GET", f"{self.base}/v2/account")
        if self._label is None:
            num = str(a.get("account_number") or "")
            self._label = f"{self.name} ····{num[-4:]}" if num else self.name
        f = lambda k: float(a.get(k) or 0)  # noqa: E731
        return [Account(id=self.account_id, label=self._label, value=f("equity"), cash=f("cash"),
                        buying_power=f("buying_power"), day_pnl=f("equity") - f("last_equity") if a.get("last_equity") else None,
                        paper=not self.live)]

    def positions(self, account: str | None = None) -> list[Position]:
        if account and account != self.account_id:
            return []
        rows = self._json("GET", f"{self.base}/v2/positions")
        return [Position(account=self.account_id, symbol=p["symbol"], qty=float(p["qty"]),
                         avg=float(p["avg_entry_price"]), value=float(p["market_value"] or 0),
                         price=float(p["current_price"]) if p.get("current_price") else None,
                         **({"asset": "option", "underlying": options.parse(p["symbol"]).root} if p.get("asset_class") == "us_option" else {}),
                         day_pnl=float(p.get("unrealized_intraday_pl") or 0)) for p in rows]

    def orders(self, account: str | None = None) -> list[Order]:
        if account and account != self.account_id:
            return []
        since = dt.datetime.combine(dt.datetime.now(ET).date(), dt.time(), ET).isoformat()
        working = self._pool.submit(self._json, "GET", f"{self.base}/v2/orders",
                                    params={"status": "open", "nested": "true", "limit": 500})
        today = self._pool.submit(self._json, "GET", f"{self.base}/v2/orders",
                                  params={"status": "closed", "nested": "true", "after": since, "limit": 500})
        seen, out = set(), []
        for o in (working.result() or []) + (today.result() or []):
            if o["id"] not in seen:
                seen.add(o["id"])
                out += parse_order(o, self.account_id)
        return out

    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        if not symbols:
            return {}
        snap = self._json("GET", f"{DATA}/v2/stocks/snapshots", params={"symbols": ",".join(symbols), "feed": self.feed})
        out = {}
        for s, d in (snap or {}).items():
            if not d:
                continue
            t, q, day, prev = d.get("latestTrade") or {}, d.get("latestQuote") or {}, d.get("dailyBar") or {}, d.get("prevDailyBar") or {}
            last = t.get("p") or day.get("c")
            pc = prev.get("c")
            out[s] = Quote(symbol=s, last=last, bid=q.get("bp") or None, ask=q.get("ap") or None,
                           bid_size=q.get("bs"), ask_size=q.get("as"), open=day.get("o"), high=day.get("h"),
                           low=day.get("l"), prev_close=pc, volume=day.get("v"),
                           change_pct=(last / pc - 1) * 100 if last and pc else None, at=time.time())
        return out

    def _assets(self) -> list[Listing]:
        if not self._listed:
            rows = self._json("GET", f"{self.base}/v2/assets", params={"status": "active", "asset_class": "us_equity"})
            self._listed = [Listing(symbol=a["symbol"], name=a.get("name") or "") for a in rows if a.get("tradable")]
            self._otc = {a["symbol"] for a in rows if a.get("exchange") == "OTC"}
        return self._listed

    def search(self, text: str) -> list[Listing]:
        return rank(text, self._assets())

    def market(self) -> list[tuple[Listing, Quote]]:
        """The free IEX feed sees about 2% of volume, so a scan uses the full-market feed, which is free 15 minutes late."""
        rows = [x for x in self._assets() if x.symbol not in self._otc and scan.ordinary(x)]
        get = lambda i: self._json("GET", f"{DATA}/v2/stocks/snapshots", params={  # noqa: E731
            "symbols": ",".join(x.symbol for x in rows[i:i + 1000]), "feed": "delayed_sip"})
        snaps: dict[str, dict] = {}
        for part in self._pool.map(get, range(0, len(rows), 1000)):
            snaps |= {s: d for s, d in (part or {}).items() if d and d.get("dailyBar") and d.get("prevDailyBar")}
        out = []
        for x in rows:
            if d := snaps.get(x.symbol):
                day, was = d["dailyBar"], d["prevDailyBar"]["c"]
                out.append((_day(day["t"]), x, Quote(symbol=x.symbol, last=day["c"], prev_close=was, change_pct=(day["c"] / was - 1) * 100 if was else None, volume=day["v"])))
        return scan.today(out)

    def news(self, symbol: str) -> list[Headline]:
        d = self._json("GET", f"{DATA}/v1beta1/news", params={"symbols": symbol, "limit": 30})
        return [Headline(at=dt.datetime.fromisoformat(n["created_at"].replace("Z", "+00:00")).timestamp(), text=n["headline"], source=n.get("source") or "",
                         url=n["url"] if (n.get("url") or "").startswith(("https://", "http://")) else None) for n in d.get("news") or []]

    def _pages(self, url: str, params: dict, field: str):
        while True:
            d = self._json("GET", url, params=params) or {}
            yield d.get(field) or {}
            if not d.get("next_page_token"):
                return
            params = params | {"page_token": d["next_page_token"]}

    def fetch_bars(self, symbol: str, minutes: int | None, days: int, ext: bool) -> list[Bar]:
        start = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
        out: list[Bar] = []
        for page in self._pages(f"{DATA}/v2/stocks/{symbol}/bars", {"timeframe": f"{minutes}Min" if minutes else "1Day", "start": start,
                                "limit": 10000, "adjustment": "split", "feed": self.feed}, "bars"):
            for b in page:
                at = dt.datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(ET)
                if minutes and not ext and not dt.time(9, 30) <= at.time() < dt.time(16, 0):
                    continue
                out.append(Bar(time=int(at.timestamp()) if minutes else at.date().isoformat(),
                               open=b["o"], high=b["h"], low=b["l"], close=b["c"], volume=b["v"]))
        return out

    # ------------------------------------------------------------ options
    def expirations(self, symbol: str) -> list[str]:
        """Read off the calls within a quarter of the price: every expiry lists some."""
        last = (q := self.quotes([symbol]).get(symbol)) and q.last
        if not last:
            raise BrokerError(f"No price for {symbol}")
        today = dt.datetime.now(ET).date()
        params = {"underlying_symbols": symbol, "type": "call", "expiration_date_gte": today.isoformat(),
                  "expiration_date_lte": (today + dt.timedelta(days=1100)).isoformat(), "limit": 10000,
                  "strike_price_gte": f"{last * 0.75:.2f}", "strike_price_lte": f"{last * 1.25:.2f}"}
        return sorted({c["expiration_date"] for page in self._pages(f"{self.base}/v2/options/contracts", params, "option_contracts") for c in page})

    def chain(self, symbol: str, expiry: str) -> Chain:
        stock = self._pool.submit(self.quotes, [symbol])
        listed = self._pool.submit(lambda: [c for page in self._pages(
            f"{self.base}/v2/options/contracts", {"underlying_symbols": symbol, "expiration_date": expiry, "limit": 10000}, "option_contracts") for c in page])
        rows: dict[float, list] = {}
        quotes = {s: option_row(s, d) for page in self._pages(f"{DATA}/v1beta1/options/snapshots/{symbol}",
                  {"expiration_date": expiry, "feed": "indicative", "limit": 1000}, "snapshots") for s, d in page.items()}
        for c in listed.result():
            o = options.parse(c["symbol"])
            q = quotes.get(c["symbol"]) or OptionQuote(symbol=c["symbol"])
            q.open_interest = float(c["open_interest"]) if c.get("open_interest") else None
            rows.setdefault(o.strike, [None, None])[o.right == "P"] = q
        spot = stock.result().get(symbol)
        return Chain(symbol=symbol, expiry=expiry, spot=spot.last if spot else None, rows=[(k, *v) for k, v in sorted(rows.items())])

    def option_quotes(self, symbols: list[str]) -> dict[str, OptionQuote]:
        out: dict[str, OptionQuote] = {}
        for i in range(0, len(symbols), 100):
            for page in self._pages(f"{DATA}/v1beta1/options/snapshots", {"symbols": ",".join(symbols[i:i + 100]), "feed": "indicative"}, "snapshots"):
                out |= {s: option_row(s, d) for s, d in page.items()}
        return out

    # ------------------------------------------------------------ orders
    def preview(self, intent: Intent) -> BrokerPreview:
        notes = ["Alpaca has no preview endpoint: only Countersign's own checks ran"]
        if not self.live:
            notes.append("Paper account: simulated fills")
        rejects = ["Alpaca takes day orders only on options"] if isinstance(intent, OptionIntent) and intent.tif != "day" else []
        return BrokerPreview(local_only=True, notes=notes, rejects=rejects)

    def place(self, ticket: ApprovedTicket) -> OrderAck:
        if not isinstance(ticket, ApprovedTicket):
            raise TypeError("place() takes an ApprovedTicket")
        body = order_body(ticket.intent) | {"client_order_id": ticket.ticket_id[:48]}
        o = self._json("POST", f"{self.base}/v2/orders", json=body)
        return OrderAck(order_id=o["id"], status=o.get("status", "accepted"))

    def replace(self, ticket: ApprovedTicket) -> OrderAck:
        if not isinstance(ticket, ApprovedTicket):
            raise TypeError("replace() takes an ApprovedTicket")
        i = ticket.intent
        body: dict = {"qty": str(i.qty)}
        if i.limit is not None:
            body["limit_price"] = px(i.limit) if isinstance(i, OrderIntent) else f"{abs(i.limit) if len(i.legs) == 1 else i.limit:.2f}"
        if isinstance(i, OrderIntent) and i.stop is not None:
            body["stop_price"] = px(i.stop)
        o = self._json("PATCH", f"{self.base}/v2/orders/{ticket.replaces}", json=body)
        return OrderAck(order_id=o["id"], status=o.get("status", "accepted"), detail="replaced")

    def cancel(self, account: str, order_id: str) -> bool:
        r = self._req("DELETE", f"{self.base}/v2/orders/{order_id}")
        return r.status_code in (200, 204)

    def reset(self) -> None:
        if not self._injected:
            with self._lock:
                self._client = None

    def close(self) -> None:
        self._pool.shutdown(wait=False)
        if self._client:
            self._client.close()
