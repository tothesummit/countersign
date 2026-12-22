"""A simulated broker: in-memory accounts, random-walk quotes and bars, and a small matching engine.

For tests and `countersign up --demo`. Every price here is made up, and the market is always
open, so the demo works at 3am. Nothing leaves the process.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import math
import random
import threading
import time
from zoneinfo import ZoneInfo

from countersign import options
from countersign.broker.base import Adapter, BrokerError, rank
from countersign.order.approve import ApprovedTicket
from countersign.types import (Account, AuthStatus, Bar, BrokerPreview, Capabilities, Chain, Depth, Headline, Intent, Listing,
                               OptionIntent, OptionQuote, Order, OrderAck, OrderIntent, OrderLeg, Position, Quote)

ET = ZoneInfo("America/New_York")
HISTORY_DAYS = 520
INTRADAY_DAYS = 5
TICK_S = 0.5
ENDED = {"filled", "canceled", "rejected", "expired", "replaced"}
SEED_PRICES = {"SPY": 512.0, "QQQ": 441.0, "AAPL": 192.0, "MSFT": 418.0, "NVDA": 121.0, "AMZN": 186.0,
               "TSLA": 228.0, "IWM": 207.0, "GLD": 214.0, "TLT": 92.0, "SGOV": 100.4, "VTI": 262.0}

NAMES = {"SPY": "SPDR S&P 500 ETF", "QQQ": "Invesco QQQ Trust", "AAPL": "Apple Inc.", "MSFT": "Microsoft Corporation", "NVDA": "NVIDIA Corporation",
         "AMZN": "Amazon.com Inc.", "TSLA": "Tesla Inc.", "IWM": "iShares Russell 2000 ETF", "GLD": "SPDR Gold Shares",
         "TLT": "iShares 20+ Year Treasury Bond ETF", "SGOV": "iShares 0-3 Month Treasury Bond ETF", "VTI": "Vanguard Total Stock Market ETF"}


# More to scan. These move and trade harder than the names above, so a demo scan finds something.
LIVELY = {"AMD": "Advanced Micro Devices", "META": "Meta Platforms", "GOOGL": "Alphabet Inc. Class A", "NFLX": "Netflix Inc.", "INTC": "Intel Corporation",
          "MU": "Micron Technology", "AVGO": "Broadcom Inc.", "CRM": "Salesforce Inc.", "ORCL": "Oracle Corporation", "UBER": "Uber Technologies",
          "DIS": "Walt Disney Company", "BA": "Boeing Company", "GE": "GE Aerospace", "F": "Ford Motor Company", "GM": "General Motors", "JPM": "JPMorgan Chase",
          "BAC": "Bank of America", "XOM": "Exxon Mobil", "CVX": "Chevron Corporation", "KO": "Coca-Cola Company", "PEP": "PepsiCo Inc.", "WMT": "Walmart Inc.",
          "COST": "Costco Wholesale", "NKE": "Nike Inc.", "SBUX": "Starbucks Corporation", "PFE": "Pfizer Inc.", "LLY": "Eli Lilly and Company", "PLTR": "Palantir Technologies"}


def _seed(symbol: str) -> int:
    return int(hashlib.sha256(symbol.encode()).hexdigest()[:8], 16)


class _Book:
    """One symbol's simulated market."""

    def __init__(self, symbol: str, now: float):
        self.symbol = symbol
        rng = random.Random(_seed(symbol))
        start = SEED_PRICES.get(symbol, 20 + rng.random() * 300)
        self.vol = (0.012 + rng.random() * 0.012) * (3 if symbol in LIVELY else 1)         # daily volatility
        self.busy = 0.1 * 60 ** rng.random() if symbol in LIVELY else 1.0
        # Daily history: a walk that ends near the seed price
        days, d = [], dt.date.fromtimestamp(now)
        while len(days) < HISTORY_DAYS:
            d -= dt.timedelta(days=1)
            if d.weekday() < 5:
                days.append(d)
        days.reverse()
        px, closes = start * 0.7, []
        drift = math.log(start / px) / len(days)
        for _ in days:
            px *= math.exp(drift + rng.gauss(0, self.vol))
            closes.append(px)
        closes = [c * start / closes[-1] for c in closes]
        self.daily: list[dict] = []
        prev = closes[0]
        for day, c in zip(days, closes):
            o = prev * math.exp(rng.gauss(0, self.vol / 3))
            hi = max(o, c) * (1 + abs(rng.gauss(0, self.vol / 2)))
            lo = min(o, c) * (1 - abs(rng.gauss(0, self.vol / 2)))
            self.daily.append({"time": day.isoformat(), "open": o, "high": hi, "low": lo, "close": c,
                               "volume": float(int(rng.uniform(6e6, 1.6e7)))})
            prev = c
        # Minute history: earlier sessions on the last few weekdays, then "today" running up to now
        self.minutes: list[dict] = []
        sess = [x for x in days[-(INTRADAY_DAYS - 1):]]
        px = self.daily[-INTRADAY_DAYS]["close"]
        for day in sess:
            open_ = dt.datetime.combine(day, dt.time(9, 30), ET).timestamp()
            first = len(self.minutes)
            for m in range(390):
                px = self._walk(rng, px, open_ + m * 60)
            ms = self.minutes[first:]
            row = next(r for r in self.daily if r["time"] == day.isoformat())
            row.update(open=ms[0]["open"], high=max(x["high"] for x in ms), low=min(x["low"] for x in ms),
                       close=ms[-1]["close"], volume=sum(x["volume"] for x in ms))
        today_open = int(now // 60 * 60) - 180 * 60
        self.prev_close = px
        self.day_open = px
        for m in range(180):
            px = self._walk(rng, px, today_open + m * 60)
        self.rng = random.Random(_seed(symbol) ^ int(now))
        self.last = round(px, 2)
        self.spread = max(0.01, round(px * 0.0002, 2))

    def _walk(self, rng: random.Random, px: float, t: float) -> float:
        step = self.vol / math.sqrt(390)
        o = px
        hi = lo = o
        for _ in range(4):
            px *= math.exp(rng.gauss(0, step / 2))
            hi, lo = max(hi, px), min(lo, px)
        self.minutes.append({"time": int(t), "open": o, "high": hi, "low": lo, "close": px,
                             "volume": float(int(rng.uniform(2e3, 6e4) * self.busy))})
        return px

    def tick(self, now: float) -> None:
        step = self.vol / math.sqrt(390 * 120)
        self.last = round(self.last * math.exp(self.rng.gauss(0, step)), 2)
        t = int(now // 60 * 60)
        bar = self.minutes[-1]
        vol = float(int(self.rng.uniform(50, 800)))
        if bar["time"] == t:
            bar.update(high=max(bar["high"], self.last), low=min(bar["low"], self.last), close=self.last,
                       volume=bar["volume"] + vol)
        else:
            self.minutes.append({"time": t, "open": self.last, "high": self.last, "low": self.last,
                                 "close": self.last, "volume": vol})

    @property
    def bid(self) -> float:
        return round(self.last - self.spread / 2, 2)

    @property
    def ask(self) -> float:
        return round(self.last + self.spread / 2 + (0.01 if self.spread < 0.02 else 0), 2)

    def today(self) -> list[dict]:
        out = []
        for b in reversed(self.minutes):
            if out and out[-1]["time"] - b["time"] > 3600:
                break
            out.append(b)
        return list(reversed(out))


class FakeAdapter(Adapter):
    id = "fake"
    name = "Demo"
    poll_s = 0.5
    market_note = f"{len(NAMES | LIVELY)} symbols with made-up prices. A real broker scans the whole US market."
    native = (1,)

    def __init__(self, ticking: bool = True, seed_positions: bool = True):
        self._lock = threading.RLock()
        self._books: dict[str, _Book] = {}
        self._orders: dict[str, dict] = {}
        self._n = 1000
        self._accounts = {"fake:DEMO-1": {"label": "Demo individual", "cash": 100_000.0, "start": 0.0},
                          "fake:DEMO-2": {"label": "Demo IRA", "cash": 25_000.0, "start": 0.0}}
        self._pos: dict[tuple[str, str], dict] = {}
        if seed_positions:
            for acct, sym, qty in (("fake:DEMO-1", "SPY", 40), ("fake:DEMO-1", "AAPL", 25), ("fake:DEMO-2", "VTI", 30)):
                b = self._book(sym)
                cost = round(b.prev_close * 0.97, 2)
                self._pos[(acct, sym)] = {"qty": float(qty), "avg": cost}
                self._accounts[acct]["cash"] -= qty * cost
        for a in self._accounts.values():
            a["start"] = None
        self._stop = threading.Event()
        self._thread = None
        if ticking:
            self._thread = threading.Thread(target=self._run, daemon=True, name="fake-market")
            self._thread.start()

    # ------------------------------------------------------------ market
    def _book(self, symbol: str) -> _Book:
        with self._lock:
            if symbol not in self._books:
                self._books[symbol] = _Book(symbol, time.time())
            return self._books[symbol]

    def _run(self) -> None:
        while not self._stop.wait(TICK_S):
            self.step()

    def step(self, now: float | None = None) -> None:
        """Advance every watched symbol one tick and match resting orders. Tests call this directly."""
        now = now or time.time()
        with self._lock:
            for b in self._books.values():
                b.tick(now)
            self._match()

    def set_price(self, symbol: str, price: float) -> None:
        """Tests: put the market where they need it, then match."""
        with self._lock:
            self._book(symbol).last = price
            self._match()

    def capabilities(self) -> Capabilities:
        return Capabilities(order_types=["market", "limit", "stop", "stop_limit", "trailing_stop"], brackets=True,
                            extended_hours=True, broker_preview=True, depth=True, replace=True, scaled_exits=True,
                            options=True, news=True)

    def auth_status(self) -> AuthStatus:
        return AuthStatus(ok=True, detail="Demo broker: simulated prices, no keys, nothing leaves this machine")

    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        out = {}
        for s in symbols:
            b = self._book(s)
            day = b.today()
            out[s] = Quote(symbol=s, last=b.last, bid=b.bid, ask=b.ask, bid_size=float(b.rng.randint(1, 40) * 100),
                           ask_size=float(b.rng.randint(1, 40) * 100), open=day[0]["open"],
                           high=max(x["high"] for x in day), low=min(x["low"] for x in day), prev_close=b.prev_close,
                           volume=sum(x["volume"] for x in day), change_pct=(b.last / b.prev_close - 1) * 100,
                           at=time.time())
        return out

    def fetch_bars(self, symbol: str, minutes: int | None, days: int, ext: bool) -> list[Bar]:
        """The demo market never closes, so `ext` changes nothing."""
        b = self._book(symbol)
        with self._lock:
            if minutes:
                return [Bar(**m) for m in b.minutes]
            day = b.today()
            today = {"time": dt.date.today().isoformat(), "open": day[0]["open"], "high": max(x["high"] for x in day),
                     "low": min(x["low"] for x in day), "close": b.last, "volume": sum(x["volume"] for x in day)}
            return [Bar(**r) for r in [*b.daily, today]]

    def search(self, text: str) -> list[Listing]:
        return rank(text, [Listing(symbol=s, name=n) for s, n in (NAMES | LIVELY).items()])

    def market(self) -> list[tuple[Listing, Quote]]:
        names = NAMES | LIVELY
        quotes = self.quotes(list(names))
        return [(Listing(symbol=s, name=n), quotes[s]) for s, n in names.items()]

    def news(self, symbol: str) -> list[Headline]:
        now = time.time()
        return [Headline(at=now - 3600 * (i * 7 + 1), text=f"Made-up headline {3 - i} about {symbol}, so the panel has something to show", source="Demo") for i in range(3)]

    def depth(self, symbol: str) -> Depth:
        b = self._book(symbol)
        tick = 0.01 if b.last < 50 else 0.05 if b.last < 200 else 0.1
        r = random.Random(int(time.time() * 2) ^ _seed(symbol))
        bids = [(round(b.bid - i * tick, 2), float(r.randint(1, 60) * 100)) for i in range(12)]
        asks = [(round(b.ask + i * tick, 2), float(r.randint(1, 60) * 100)) for i in range(12)]
        return Depth(symbol=symbol, bids=bids, asks=asks)

    # ------------------------------------------------------------ options
    def expirations(self, symbol: str) -> list[str]:
        """The next six Fridays, then the third Friday of each of the next eight months."""
        today = dt.datetime.now(ET).date()
        friday = today + dt.timedelta(days=(4 - today.weekday()) % 7 or 7)
        out = {friday + dt.timedelta(weeks=i) for i in range(6)}
        for i in range(1, 9):
            first = dt.date(today.year + (today.month + i - 1) // 12, (today.month + i - 1) % 12 + 1, 1)
            out.add(first + dt.timedelta(days=(4 - first.weekday()) % 7 + 14))
        return [d.isoformat() for d in sorted(out)]

    def _option(self, c: options.Contract, underlying: str) -> OptionQuote:
        """A made-up market around a Black-Scholes price, with lower strikes dearer, as in life."""
        b = self._book(underlying)
        spot, t = (b.bid + b.ask) / 2, options.years(c.expiry)
        away = math.log(c.strike / spot)
        iv = max(0.05, b.vol * math.sqrt(252) * (1 - 0.6 * away + 1.5 * away * away))
        mid, g = options.price(c.right, c.strike, spot, t, iv), options.greeks(c.right, c.strike, spot, t, iv)
        half = max(0.01, round(mid * 0.01, 2))
        busy = random.Random(_seed(c.symbol))
        near = math.exp(-30 * away * away)
        return OptionQuote(symbol=c.symbol, bid=max(0.0, round(mid - half, 2)), ask=round(max(mid, 0.01) + half, 2), last=round(mid, 2),
                           volume=int(busy.uniform(5, 4000) * near), open_interest=int(busy.uniform(100, 20000) * near), iv=iv, **g)

    def chain(self, symbol: str, expiry: str) -> Chain:
        if expiry not in self.expirations(symbol):
            raise BrokerError(f"No {symbol} options expire on {expiry}")
        spot, end = self._book(symbol).last, dt.date.fromisoformat(expiry)
        step = next(s for top, s in ((25, 0.5), (100, 1), (250, 2.5), (1e9, 5)) if spot < top)
        mid, root = round(spot / step), symbol.replace(".", "").replace("/", "")
        rows = []
        for k in range(mid - 18, mid + 19):
            if k > 0:
                call, put = (self._option(options.Contract(root, end, r, k * step), symbol) for r in "CP")
                rows.append((k * step, call, put))
        return Chain(symbol=symbol, expiry=expiry, spot=spot, rows=rows)

    def option_quotes(self, symbols: list[str]) -> dict[str, OptionQuote]:
        return {s: self._option(c, c.root) for s in symbols for c in [options.parse(s)]}

    # ------------------------------------------------------------ account
    def accounts(self) -> list[Account]:
        out = []
        with self._lock:
            for aid, a in self._accounts.items():
                mv = sum(x.value for x in self.positions(aid))
                value = a["cash"] + mv
                if a["start"] is None:
                    a["start"] = a["cash"] + sum(x.value - (x.day_pnl or 0) for x in self.positions(aid))
                out.append(Account(id=aid, label=a["label"], value=round(value, 2), cash=round(a["cash"], 2),
                                   buying_power=round(max(a["cash"], 0), 2), day_pnl=round(value - a["start"], 2),
                                   paper=True))
        return out

    def positions(self, account: str | None = None) -> list[Position]:
        out = []
        with self._lock:
            for (acc, s), p in self._pos.items():
                if (account and acc != account) or not p["qty"]:
                    continue
                if p.get("option"):
                    c = options.parse(s)
                    mark = self._option(c, p["option"]).mark or 0
                    out.append(Position(account=acc, symbol=s, qty=p["qty"], avg=round(p["avg"], 4), price=mark, asset="option",
                                        underlying=p["option"], value=round(p["qty"] * mark * options.MULT, 2),
                                        day_pnl=round(p["qty"] * (mark - p["avg"]) * options.MULT, 2)))
                    continue
                b = self._book(s)
                out.append(Position(account=acc, symbol=s, qty=p["qty"], avg=round(p["avg"], 4), price=b.last,
                                    value=round(p["qty"] * b.last, 2), day_pnl=round(p["qty"] * (b.last - b.prev_close), 2)))
        return sorted(out, key=lambda p: -abs(p.value))

    def orders(self, account: str | None = None) -> list[Order]:
        with self._lock:
            return [Order(**{k: v for k, v in o.items() if not k.startswith("_")}) for o in self._orders.values()
                    if not account or o["account"] == account]

    # ------------------------------------------------------------ orders
    def _need(self, account: str) -> None:
        if account not in self._accounts:
            raise BrokerError(f"Unknown account {account}")

    def preview(self, intent: Intent) -> BrokerPreview:
        self._need(intent.account)
        if isinstance(intent, OptionIntent):
            net = intent.limit if intent.limit is not None else self._natural(intent.legs)
            value = round(net * options.MULT * intent.qty, 2)
            cash = self._accounts[intent.account]["cash"]
            return BrokerPreview(rejects=[f"Not enough buying power: the order costs about {value:,.2f} and the account has {cash:,.2f} cash"]
                                 if value > cash else [], commission=0.0, order_value=value,
                                 notes=["Demo broker: simulated fill, no real order"])
        b = self._book(intent.symbol)
        px = intent.limit or intent.stop or (b.ask if intent.buying else b.bid)
        value = round(px * intent.qty, 2)
        rejects = []
        if intent.side == "buy" and value > self._accounts[intent.account]["cash"]:
            rejects.append(f"Not enough buying power: the order is about {value:,.2f} and the account has "
                           f"{self._accounts[intent.account]['cash']:,.2f} cash")
        return BrokerPreview(local_only=False, rejects=rejects, commission=0.0, order_value=value,
                             notes=["Demo broker: simulated fill, no real order"])

    def _natural(self, legs) -> float:
        """The net price that fills now: buy at the ask, sell at the bid."""
        q = self.option_quotes([x.symbol for x in legs])
        return round(sum(x.ratio * ((q[x.symbol].ask or 0) if x.action.startswith("buy") else -(q[x.symbol].bid or 0)) for x in legs), 2)

    def _new_option(self, i: OptionIntent, **over) -> str:
        self._n += 1
        oid = str(self._n)
        net = i.limit if i.limit is not None else self._natural(i.legs)
        self._orders[oid] = {"id": oid, "account": i.account, "symbol": i.symbol, "side": "buy" if net >= 0 else "sell",
                             "qty": float(i.qty), "filled": 0.0, "type": i.type, "limit": i.limit, "stop": None, "trail": None,
                             "tif": i.tif, "status": "working", "fill_price": None, "parent": None, "cancelable": True,
                             "entered": time.time(), "why": None, "legs": [OrderLeg(**x.model_dump()) for x in i.legs],
                             "desc": options.describe(i.legs), "_children": [], "_oco": None} | over
        return oid

    def _new(self, intent: OrderIntent, parent: str | None = None, status: str = "working", **over) -> str:
        self._n += 1
        oid = str(self._n)
        o = {"id": oid, "account": intent.account, "symbol": intent.symbol, "side": intent.side, "qty": float(intent.qty),
             "filled": 0.0, "type": intent.type, "limit": intent.limit, "stop": intent.stop, "trail": intent.trail,
             "tif": intent.tif, "status": status, "fill_price": None, "parent": parent, "cancelable": True,
             "entered": time.time(), "why": None, "_trail_unit": intent.trail_unit, "_peak": None, "_oco": None,
             "_children": []}
        o.update(over)
        self._orders[oid] = o
        return oid

    def _pair(self, i: OrderIntent, side: str, qty: int, target: float | None, stop: float | None, tif: str, **over) -> list[str]:
        """A target and / or a stop, each cancelling the other."""
        base = dict(text=i.text, account=i.account, symbol=i.symbol, side=side, qty=qty, tif=tif)
        ids = [self._new(OrderIntent(**base, type=t, **{t: v}), **over) for t, v in (("limit", target), ("stop", stop)) if v]
        for k in ids:
            self._orders[k]["_oco"] = [x for x in ids if x != k]
        return ids

    def place(self, ticket: ApprovedTicket) -> OrderAck:
        if not isinstance(ticket, ApprovedTicket):
            raise TypeError("place() takes an ApprovedTicket")
        i = ticket.intent
        with self._lock:
            self._need(i.account)
            pv = self.preview(i)
            if pv.rejects:
                oid = (self._new_option if isinstance(i, OptionIntent) else self._new)(i, status="rejected", why=pv.rejects[0], cancelable=False)
                return OrderAck(order_id=oid, status="rejected", detail=pv.rejects[0])
            if isinstance(i, OptionIntent):
                oid = self._new_option(i)
            elif i.type == "oco":
                oid, _ = self._pair(i, i.side, i.qty, i.limit, i.stop, i.tif, group=str(self._n + 1))
            else:
                oid = self._new(i)
                side = "sell" if i.side == "buy" else "buy_to_cover"
                self._orders[oid]["_children"] = [k for n, b in i.exits for k in self._pair(
                    i, side, n, b.target, b.stop, "gtc", parent=oid, status="pending")]
            self._match()
            return OrderAck(order_id=oid, status=self._orders[oid]["status"])

    def replace(self, ticket: ApprovedTicket) -> OrderAck:
        if not isinstance(ticket, ApprovedTicket):
            raise TypeError("replace() takes an ApprovedTicket")
        with self._lock:
            o = self._orders.get(ticket.replaces or "")
            if not o or o["status"] in ENDED:
                raise BrokerError("That order is no longer working")
            i = ticket.intent
            if isinstance(i, OptionIntent):
                o.update(limit=i.limit, qty=float(i.qty))
                self._match()
                return OrderAck(order_id=o["id"], status=o["status"], detail="replaced in place")
            o.update(limit=i.limit, stop=i.stop, qty=float(i.qty))
            for k in o["_children"]:
                self._orders[k]["qty"] = float(i.qty)
            self._match()
            return OrderAck(order_id=o["id"], status=o["status"], detail="replaced in place")

    def cancel(self, account: str, order_id: str) -> bool:
        with self._lock:
            o = self._orders.get(order_id)
            if not o or o["account"] != account or o["status"] in ENDED:
                return False
            o["status"], o["cancelable"] = "canceled", False
            for k in o["_children"]:
                if self._orders[k]["status"] not in ENDED:
                    self._orders[k].update(status="canceled", cancelable=False)
            return True

    def _book_trade(self, account: str, symbol: str, signed: float, price: float, option: str | None = None) -> None:
        """Move a position and its cash. `option` names the underlying of an options trade."""
        p = self._pos.setdefault((account, symbol), {"qty": 0.0, "avg": 0.0, "option": option})
        new = p["qty"] + signed
        if p["qty"] == 0 or (p["qty"] > 0) == (signed > 0):        # opening or adding
            p["avg"] = (abs(p["qty"]) * p["avg"] + abs(signed) * price) / abs(new)
        elif new and (new > 0) != (p["qty"] > 0):                  # flipped through zero
            p["avg"] = price
        p["qty"] = new
        self._accounts[account]["cash"] -= signed * price * (options.MULT if option else 1)

    def _fill_option(self, o: dict, net: float) -> None:
        q = self.option_quotes([x.symbol for x in o["legs"]])
        for x in o["legs"]:
            buy = x.action.startswith("buy")
            x.fill_price = (q[x.symbol].ask if buy else q[x.symbol].bid) or 0.0
            self._book_trade(o["account"], x.symbol, (1 if buy else -1) * x.ratio * o["qty"], x.fill_price, o["symbol"])
        o.update(filled=o["qty"], status="filled", fill_price=net, cancelable=False)

    def _fill(self, o: dict, price: float) -> None:
        price = round(price, 2)
        sign = 1 if o["side"] in ("buy", "buy_to_cover") else -1
        self._book_trade(o["account"], o["symbol"], sign * (o["qty"] - o["filled"]), price)
        o.update(filled=o["qty"], status="filled", fill_price=price, cancelable=False)
        for k in o["_children"]:
            self._orders[k]["status"] = "working"
        for k in o["_oco"] or []:
            if self._orders[k]["status"] not in ENDED:
                self._orders[k].update(status="canceled", cancelable=False, why="the other side of the pair filled")

    def _match(self) -> None:
        for o in list(self._orders.values()):
            if o["status"] != "working":
                continue
            if o.get("legs"):
                net = self._natural(o["legs"])
                if o["type"] == "market" or net <= o["limit"]:
                    self._fill_option(o, net)
                continue
            if o["tif"] == "close" and dt.datetime.now(ET).time() < dt.time(16):
                continue
            b = self._book(o["symbol"])
            buy = o["side"] in ("buy", "buy_to_cover")
            t = o["type"]
            if t == "trailing_stop":
                ref = b.last
                o["_peak"] = ref if o["_peak"] is None else (min(o["_peak"], ref) if buy else max(o["_peak"], ref))
                dist = o["trail"] * (o["_peak"] / 100 if o["_trail_unit"] == "percent" else 1)
                o["stop"] = round(o["_peak"] + dist if buy else o["_peak"] - dist, 2)
            if t in ("stop", "stop_limit", "trailing_stop"):
                if not (b.last >= o["stop"] if buy else b.last <= o["stop"]):
                    continue
                if t == "stop_limit":
                    o["type"] = "limit"
                    t = "limit"
                else:
                    self._fill(o, b.ask if buy else b.bid)
                    continue
            if t == "market":
                self._fill(o, b.ask if buy else b.bid)
            elif t == "limit":
                if buy and b.ask <= o["limit"]:
                    self._fill(o, min(o["limit"], b.ask))
                elif not buy and b.bid >= o["limit"]:
                    self._fill(o, max(o["limit"], b.bid))

    def close(self) -> None:
        self._stop.set()
