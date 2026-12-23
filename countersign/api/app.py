"""The local API and the static UI. One process, bound to 127.0.0.1.

Every mutating route checks that the request came from this page: the Host must be this
machine, the Origin (when a browser sends one) must be this server, and the request must
carry the X-Countersign header, which a cross-site form or fetch cannot add without a
preflight this server never grants.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
import time
from importlib import resources
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from countersign import __version__, alerts, bars as intervals, columns, earnings, formula, grammar, journal, keys, options, paths, portfolio, scan, studies
from countersign import review as reviews
from countersign.agents import runner as agents
from countersign.broker.base import Adapter, AuthExpired, BrokerError
from countersign.model.compile import CompileError, ModelSettings, compile_text
from countersign.order import approve, route, rules
from countersign.types import SYMBOL, Exit, Leg, OptionIntent, OrderIntent

log = logging.getLogger(__name__)
BOARD = {"alert", "fill", "reject", "unclear", "refused", "agent_preview", "halt", "sent"}       # journal events the message board shows
DEFAULT_LISTS = {"lists": [{"name": "Main", "symbols": ["SPY", "QQQ", "IWM", "AAPL", "MSFT", "NVDA", "AMZN", "TSLA"]}]}


class Hub:
    """Notices for every open page: fills, rejects, alerts, agent previews, halt."""

    def __init__(self) -> None:
        self.queues: set[asyncio.Queue] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def publish(self, notice: dict) -> None:
        notice = {"at": time.time(), **notice}
        if self.loop is None:
            return
        for q in list(self.queues):
            self.loop.call_soon_threadsafe(q.put_nowait, notice)


class TicketBody(BaseModel):
    text: str = Field("", max_length=500)       # what the user typed, or a description of the click
    account: str
    symbol: str
    side: Literal["buy", "sell", "sell_short", "buy_to_cover"]
    qty: int = Field(gt=0)
    type: Literal["market", "limit", "stop", "stop_limit", "trailing_stop", "oco"] = "market"
    limit: float | None = None
    stop: float | None = None
    trail: float | None = None
    trail_unit: Literal["percent", "value"] = "percent"
    tif: Literal["day", "gtc", "close"] = "day"
    session: Literal["regular", "extended"] = "regular"
    bracket_stop: float | None = None
    bracket_target: float | None = None
    scale: list[Exit] = []

class OptionBody(BaseModel):
    text: str = Field("", max_length=500)
    account: str
    symbol: str
    legs: list[Leg]
    qty: int = Field(gt=0)
    type: Literal["limit", "market"] = "limit"
    limit: float | None = None
    tif: Literal["day", "gtc"] = "day"

class Analyze(BaseModel):
    symbol: str
    legs: list[Leg] = Field(min_length=1, max_length=12)
    qty: int = Field(1, ge=1, le=10_000)
    price: float                                # net per share; above zero was paid
    shares: float = 0
    share_cost: float = 0
    days: float = Field(0, ge=0, le=3000)
    iv_shift: float = Field(0, ge=-200, le=200)

class ChartBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=80)
    tf: str = "5m"
    ext: bool = False
    studies: list[str] = Field([], max_length=20)
    profile: bool = False

class Evaluate(BaseModel):
    symbols: list[str] = Field(max_length=columns.MAX_SYMBOLS)
    tf: str = "D"
    formulas: list[str] = Field(min_length=1, max_length=12)

class Rearm(BaseModel):
    value: float | None = None

class Note(BaseModel):
    ticket: str = Field(pattern=r"^tkt_[0-9a-f]{8,40}$")
    text: str = Field("", max_length=2000)
    tags: list[str] = Field([], max_length=10)

class Library(BaseModel):
    """What the user wrote: studies and columns, each a name and a formula."""
    studies: list[dict] = Field([], max_length=100)
    columns: list[dict] = Field([], max_length=50)

class Change(BaseModel):
    account: str
    order_id: str = Field(min_length=1, max_length=64)
    price: float | None = None                  # above zero for stock; signed net for options
    qty: int | None = Field(None, gt=0)
    text: str = Field("", max_length=500)

class Flatten(BaseModel):
    account: str
    symbol: str = Field(pattern=SYMBOL)

class Send(BaseModel):
    token: str = Field(min_length=10, max_length=100)

class Cancel(BaseModel):
    account: str
    order_id: str | None = None
    symbol: str | None = None

class Compile(BaseModel):
    text: str = Field(min_length=2, max_length=500)

class Execution(BaseModel):
    account: str
    on: bool
    confirm: str = ""

class Halt(BaseModel):
    on: bool
    reason: str = Field("", max_length=200)
    confirm: str = ""

class Lists(BaseModel):
    lists: list[dict]

class State(BaseModel):
    state: Literal["paused", "preview", "armed"]

class KeyBody(BaseModel):
    name: str
    value: str = Field(min_length=1, max_length=4000)

class Received(BaseModel):
    url: str = Field(min_length=10, max_length=4000)


def create_app(adapter: Adapter, demo: bool = False, port: int = 8765, background: bool = True) -> FastAPI:
    app = FastAPI(title="Countersign", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    hub = Hub()
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", "testserver"}
    allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    pending_login: dict = {}
    cache = intervals.Cache(adapter)
    market = scan.Market(adapter)
    calendar = earnings.Calendar([x for x, _ in adapter.market()] if demo else None)
    workers: list = []

    # ------------------------------------------------------------ guards
    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.headers.get("host", "") not in allowed_hosts:
            return JSONResponse({"detail": "Countersign answers only on this machine"}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and origin not in allowed_origins:
                return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
            if request.headers.get("x-countersign") != "1":
                return JSONResponse({"detail": "Missing X-Countersign header"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(route.Refused)
    async def refused(_: Request, e: route.Refused):
        return JSONResponse({"detail": e.detail}, status_code=e.status)

    @app.exception_handler(AuthExpired)
    async def expired(_: Request, e: AuthExpired):
        return JSONResponse({"detail": str(e), "auth": False}, status_code=401)

    @app.exception_handler(BrokerError)
    async def broker_error(_: Request, e: BrokerError):
        return JSONResponse({"detail": str(e)}, status_code=502)

    @app.exception_handler(formula.FormulaError)
    async def bad_formula(_: Request, e: formula.FormulaError):
        return JSONResponse({"detail": str(e)}, status_code=400)

    def model_settings() -> ModelSettings:
        """The user's choice; with none, the demo uses the built-in reader so it works with no key."""
        saved = _settings().get("model") or {}
        return ModelSettings(**({"provider": "stub"} if demo and not saved else saved))

    def need_account(account: str) -> None:
        if account not in {a.id for a in adapter.accounts()}:
            raise HTTPException(400, f"Unknown account {account}")

    def size_order(out: dict, accts: list) -> None:
        """Turn a drafted order's dollars or percent into whole shares, from the book. The model never sees the book."""
        o = out["order"]
        acct = next((a for a in accts if a.id == o["account"]), accts[0] if len(accts) == 1 else None)
        if acct is None:
            out.update(order=None, questions=[f"Which account: {', '.join(a.label for a in accts)}?"])
            return
        kind = next(k for k in ("qty", "notional", "percent_of_position", "percent_of_account") if o[k])
        held = abs(sum(p.qty for p in adapter.positions(acct.id) if p.symbol == o["symbol"]))
        if kind != "qty":
            q = adapter.quotes([o["symbol"]]).get(o["symbol"])
            px = o["limit"] or o["stop"] or (q and ((q.ask if o["side"] in ("buy", "buy_to_cover") else q.bid) or q.last))
            if not px and kind != "percent_of_position":
                out.update(order=None, errors=[f"No price for {o['symbol']}, so it can't be sized"])
                return
            n, how = agents.shares_for(kind, o[kind], px or 0, held, acct.value)
            if n < 1:
                out.update(order=None, errors=[f"{acct.label} holds no {o['symbol']}" if kind == "percent_of_position" and not held else f"{how}. Nothing to send"])
                return
            o["qty"] = n
            out["assumptions"].append(how)
        out["order"] = {k: v for k, v in o.items() if k not in ("notional", "percent_of_position", "percent_of_account")} | {"account": acct.id}

    # ------------------------------------------------------------ lifecycle
    @app.on_event("startup")
    async def start() -> None:
        hub.loop = asyncio.get_running_loop()
        if background:
            w = alerts.Watcher(adapter, hub.publish, every_s=2 if demo else alerts.EVERY_S)
            r = agents.Runner(adapter, hub.publish, every_s=5 if demo else agents.EVERY_S)
            w.start()
            r.start()
            workers.extend([w, r])

    @app.on_event("shutdown")
    async def stop() -> None:
        for w in workers:
            w.stop()
        adapter.close()

    # ------------------------------------------------------------ status
    @app.get("/api/status")
    def status():
        auth = adapter.auth_status()
        doc = rules.load()
        accts = []
        if auth.ok:
            try:
                accts = [a.model_dump() | {"execution": rules.for_account(doc, a.id)["execution"],
                                           "rules": rules.for_account(doc, a.id)} for a in adapter.accounts()]
            except AuthExpired as e:
                auth = auth.model_copy(update={"ok": False, "detail": str(e)})
        p, model, _ = model_settings().resolved()
        return {"version": __version__, "demo": demo, "broker": {"id": adapter.id, "name": adapter.name},
                "auth": auth.model_dump(), "capabilities": adapter.capabilities().model_dump(), "accounts": accts,
                "halt": doc["global"]["halt"], "halt_reason": doc["global"].get("halt_reason", ""),
                "keys": keys.status(), "model": {"provider": p, "model": model}, "token_s": approve.TOKEN_S,
                "rules_file": str(paths.rules_file()), "journal_file": str(paths.journal_file())}

    @app.get("/api/accounts")
    def accounts():
        return [a.model_dump() for a in adapter.accounts()]

    @app.get("/api/positions")
    def positions(account: str | None = None):
        return [p.model_dump() for p in adapter.positions(account)]

    @app.get("/api/orders")
    def orders(account: str | None = None):
        return [o.model_dump() for o in sorted(adapter.orders(account), key=lambda o: -(o.entered or 0))]

    # ------------------------------------------------------------ market data
    def _syms(symbols: str) -> list[str]:
        out = sorted({s.strip().upper() for s in symbols.split(",") if s.strip()})[:200]
        bad = [s for s in out if not re.match(SYMBOL, s)]
        if bad:
            raise HTTPException(400, f"Not a symbol: {bad[0]}")
        return out

    @app.get("/api/quotes")
    def quotes(symbols: str = Query(..., max_length=1500)):
        return {s: q.model_dump() for s, q in adapter.quotes(_syms(symbols)).items()}

    @app.get("/api/search")
    def search(q: str = Query(..., min_length=1, max_length=40)):
        return [x.model_dump() for x in adapter.search(q)]

    @app.post("/api/scan")
    def scan_market(f: scan.Filters):
        return market.scan(f)

    @app.get("/api/earnings")
    def earnings_calendar():
        return calendar.get()

    @app.get("/api/news/{symbol}")
    def news(symbol: str):
        """Headlines to read. They go to the page and nowhere else."""
        return [x.model_dump() for x in adapter.news(_syms(symbol)[0])]

    def _tf(tf: str) -> str:
        try:
            intervals.minutes_of(tf)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return tf

    @app.get("/api/bars/{symbol}")
    def bars(symbol: str, tf: str = "5m", days: int | None = Query(None, ge=1, le=12000), ext: bool = False):
        s = _syms(symbol)[0]
        return [b.model_dump() for b in adapter.bars(s, _tf(tf), days, ext)]

    @app.post("/api/chart")
    def chart(c: ChartBody):
        """Bars with every study worked out over them. A study that fails says why; the chart still draws."""
        sym = c.symbol.strip().upper() if c.symbol.startswith("=") else _syms(c.symbol)[0]
        rows = cache.get(sym, _tf(c.tf), c.ext)
        out = []
        for f in c.studies:
            try:
                out.append({"plots": formula.evaluate(f, rows)})
            except formula.FormulaError as e:
                out.append({"plots": [], "error": str(e)})
        return {"bars": [b.model_dump() for b in rows], "studies": out, "profile": intervals.profile(rows) if c.profile else None}

    @app.get("/api/profile/{symbol}")
    def profile(symbol: str):
        """Volume by price over the latest session's one-minute bars, for the ladder."""
        rows = cache.get(_syms(symbol)[0], "1m")
        start = next((i + 1 for i in range(len(rows) - 2, -1, -1) if int(rows[i + 1].time) - int(rows[i].time) > 3600), 0)
        return intervals.profile(rows[start:], 120)

    @app.post("/api/evaluate")
    def evaluate(e: Evaluate):
        """Formulas over a list: the watchlist columns."""
        return columns.evaluate(cache, _syms(",".join(e.symbols)), _tf(e.tf), e.formulas)

    @app.get("/api/library")
    def library():
        f = paths.library_file()
        mine = json.loads(f.read_text()) if f.exists() else Library().model_dump()
        return {"builtin": {"studies": studies.LIBRARY, "columns": studies.COLUMNS}, "mine": mine,
                "functions": sorted(formula.FUNCS), "series": sorted(formula.SERIES | formula.SESSION)}

    @app.put("/api/library")
    def save_library(body: Library):
        for row in [*body.studies, *body.columns]:
            row["name"] = str(row.get("name") or "Untitled")[:60]
            formula.check(str(row.get("formula", "")))
        paths.library_file().write_text(json.dumps(body.model_dump(), indent=1))
        return {"ok": True}

    # ------------------------------------------------------------ options
    @app.get("/api/options/{symbol}/expirations")
    def expirations(symbol: str):
        return adapter.expirations(_syms(symbol)[0])

    @app.get("/api/options/{symbol}/chain")
    def chain(symbol: str, expiry: str = Query(pattern=r"^\d{4}-\d\d-\d\d$")):
        out = adapter.chain(_syms(symbol)[0], expiry).model_dump()
        out["days"] = round(options.years(dt.date.fromisoformat(expiry)) * 365, 2)
        return out

    @app.post("/api/options/analyze")
    def analyze(a: Analyze):
        sym = _syms(a.symbol)[0]
        quotes = adapter.option_quotes([x.symbol for x in a.legs])
        q = adapter.quotes([sym]).get(sym)
        if not q or not q.last:
            raise HTTPException(400, f"No price for {sym}")
        ivs = {s: o.iv for s, o in quotes.items() if o.iv}
        out = options.analyze(a.legs, a.qty, a.price, q.last, ivs, shares=a.shares, share_cost=a.share_cost, days=a.days, iv_shift=a.iv_shift)
        return out | {"kind": options.kind(a.legs), "quotes": {s: o.model_dump() | {"mark": o.mark} for s, o in quotes.items()},
                      "no_iv": [x.symbol for x in a.legs if x.symbol not in ivs]}

    @app.post("/api/option/preview")
    def option_preview(t: OptionBody):
        need_account(t.account)
        try:
            fields = dict(account=t.account, symbol=t.symbol.upper(), legs=tuple(t.legs), qty=t.qty, type=t.type, limit=t.limit, tif=t.tif)
            intent = OptionIntent(text=t.text.strip() or f"options ticket: {OptionIntent(text='-', **fields).describe()}", **fields)
        except (ValidationError, ValueError) as e:
            raise HTTPException(400, _err(e))
        return route.preview_option(adapter, intent)

    # ------------------------------------------------------------ the book and the record
    @app.get("/api/portfolio")
    def book(account: str | None = None, index: str = Query("SPY", pattern=SYMBOL)):
        pos = adapter.positions(account)
        contracts = [p.symbol for p in pos if p.asset == "option"]
        names = sorted({p.underlying or p.symbol for p in pos} | {index})
        quotes = adapter.quotes(names)

        def daily(s: str):
            try:
                return cache.get(s, "D")
            except AuthExpired:
                raise
            except BrokerError:
                return []
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = dict(zip(names, pool.map(daily, names)))
        betas = {s: 1.0 if s == index else portfolio.beta(r, rows[index]) for s, r in rows.items()}
        return portfolio.view(pos, quotes, adapter.option_quotes(contracts) if contracts else {}, betas, index)

    @app.get("/api/review")
    def trade_review(account: str | None = None):
        return reviews.review(journal.tail(1_000_000), account)

    @app.post("/api/review/note")
    def add_note(n: Note):
        tags = sorted({t.strip().lower()[:30] for t in n.tags if t.strip()})
        if not n.text.strip() and not tags:
            raise HTTPException(400, "Write a note or a tag")
        return journal.write("note", ticket=n.ticket, text=n.text.strip(), tags=tags)

    @app.get("/api/depth/{symbol}")
    def depth(symbol: str):
        d = adapter.depth(_syms(symbol)[0])
        return d.model_dump() if d else None

    @app.get("/api/stream")
    async def stream(request: Request, symbols: str = Query(..., max_length=1500), depth: str | None = None):
        syms = _syms(symbols)
        d = _syms(depth)[0] if depth else None

        async def gen():
            beat = 0.0
            try:
                async for out in adapter.stream(syms, d):
                    if await request.is_disconnected():
                        return
                    if out or time.time() - beat > 10:
                        beat = time.time()
                        yield f"data: {json.dumps(out)}\n\n"
            except AuthExpired as e:
                yield f"data: {json.dumps({'error': str(e), 'auth': False})}\n\n"
            except Exception as e:  # noqa: BLE001
                yield f"data: {json.dumps({'error': str(e)[:200]})}\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.get("/api/events")
    async def events(request: Request):
        q: asyncio.Queue = asyncio.Queue()
        hub.queues.add(q)

        async def gen():
            try:
                yield f"data: {json.dumps({'kind': 'hello'})}\n\n"
                while not await request.is_disconnected():
                    try:
                        n = await asyncio.wait_for(q.get(), 10)
                        yield f"data: {json.dumps(n, default=str)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": beat\n\n"
            finally:
                hub.queues.discard(q)
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------ orders

    @app.post("/api/order/preview")
    def preview(t: TicketBody):
        need_account(t.account)
        try:
            fields = dict(account=t.account, symbol=t.symbol.upper(), side=t.side, qty=t.qty, type=t.type,
                          limit=t.limit, stop=t.stop, trail=t.trail, trail_unit=t.trail_unit, tif=t.tif,
                          session=t.session, bracket=route.parse_bracket(t.bracket_stop, t.bracket_target),
                          scale=tuple(t.scale))
            draft = OrderIntent(text="-", **fields)
            intent = OrderIntent(text=t.text.strip() or f"ticket: {draft.describe()}", **fields)
        except (ValidationError, ValueError) as e:
            raise HTTPException(400, _err(e))
        return route.preview_new(adapter, intent)

    @app.post("/api/order/change")
    def change(c: Change):
        need_account(c.account)
        what = " ".join(x for x in (f"to {c.price:g}" if c.price is not None else "", f"size {c.qty}" if c.qty else "") if x)
        return route.preview_change(adapter, c.account, c.order_id, c.price, c.qty,
                                    c.text or f"move order {c.order_id} {what}")

    @app.post("/api/order/flatten")
    def flatten(f: Flatten):
        need_account(f.account)
        return route.preview_flatten(adapter, f.account, f.symbol, f"flatten {f.symbol}")

    @app.post("/api/order/send")
    def send(s: Send):
        return route.send(adapter, s.token)

    @app.post("/api/order/cancel")
    def cancel(c: Cancel):
        need_account(c.account)
        if not c.order_id:
            raise HTTPException(400, "Which order?")
        return route.cancel(adapter, c.account, c.order_id, f"cancel order {c.order_id}")

    @app.post("/api/order/cancel-all")
    def cancel_all(c: Cancel):
        need_account(c.account)
        return route.cancel_all(adapter, c.account, c.symbol.upper() if c.symbol else None,
                                f"cancel all{' ' + c.symbol.upper() if c.symbol else ''}")

    @app.post("/api/compile")
    def compile_(c: Compile):
        """English → a draft. Only text typed into this page reaches here; nothing it returns routes."""
        accts = adapter.accounts()
        try:
            out = compile_text(c.text, [{"id": a.id, "label": a.label} for a in accts], model_settings())
        except CompileError as e:
            raise HTTPException(502, str(e))
        if out["order"] and not out["errors"]:
            size_order(out, accts)
        journal.write("compiled", text=c.text, kind=out["kind"], model=out["model"], errors=out["errors"],
                      draft=out["spec"] or out["order"])
        return out

    # ------------------------------------------------------------ switches

    @app.post("/api/execution")
    def execution(e: Execution):
        acct = next((a for a in adapter.accounts() if a.id == e.account), None)
        if acct is None:
            raise HTTPException(400, f"Unknown account {e.account}")
        if e.on and e.confirm.strip() != acct.label:
            raise HTTPException(400, f"To turn execution on, type the account's name exactly: {acct.label}")
        rules.set_execution(e.account, e.on)
        if not e.on:
            approve.drop_all()
        journal.write("execution", account=e.account, on=e.on, by="user")
        return {"account": e.account, "execution": e.on}

    @app.post("/api/halt")
    def halt(h: Halt):
        if not h.on and h.confirm.strip().upper() != "RESUME":
            raise HTTPException(400, "To clear the halt, type RESUME")
        rules.set_halt(h.on, h.reason or ("halted from the page" if h.on else ""))
        if h.on:
            approve.drop_all()
        journal.write("halt", on=h.on, reason=h.reason, by="user")
        hub.publish({"kind": "halt", "title": "Countersign", "text": "Halted: nothing sends, agents stop" if h.on else "Halt cleared"})
        return {"halt": h.on}

    # ------------------------------------------------------------ journal, watchlists
    @app.get("/api/journal")
    def get_journal(n: int = Query(200, ge=1, le=2000), ticket: str | None = None):
        return list(reversed(journal.tail(n, ticket)))

    @app.get("/api/notices")
    def notices():
        """The message board: what happened, newest first, from the journal, so a restart loses nothing."""
        rows = {(r["event"], r["order_id"]) if r["event"] == "fill" and r.get("order_id") else i: r      # a spread fills once, not once a leg
                for i, r in enumerate(journal.tail(5000)) if r["event"] in BOARD}
        return list(reversed(rows.values()))[:300]

    @app.get("/api/watchlists")
    def get_lists():
        f = paths.watchlists_file()
        return json.loads(f.read_text()) if f.exists() else DEFAULT_LISTS

    @app.put("/api/watchlists")
    def put_lists(body: Lists):
        for lst in body.lists:
            lst["symbols"] = [s.upper() for s in lst.get("symbols", []) if re.match(SYMBOL, s.upper())][:200]
            lst["name"] = str(lst.get("name", "List"))[:40]
        paths.watchlists_file().write_text(json.dumps({"lists": body.lists[:20]}, indent=1))
        return {"ok": True}

    # ------------------------------------------------------------ alerts
    @app.get("/api/alerts")
    def get_alerts():
        return alerts.list_alerts()

    @app.post("/api/alerts")
    def new_alert(a: alerts.NewAlert):
        try:
            row = alerts.add(a)
        except ValueError as e:
            raise HTTPException(400, str(e))
        journal.write("alert_set", alert=row["id"], symbol=a.symbol, kind=a.kind, op=a.op, value=a.value, formula=a.formula or None)
        return row

    @app.delete("/api/alerts/{alert_id}")
    def del_alert(alert_id: str):
        alerts.remove(alert_id)
        return {"ok": True}

    @app.post("/api/alerts/{alert_id}/rearm")
    def rearm(alert_id: str, r: Rearm | None = None):
        alerts.rearm(alert_id, r.value if r else None)
        return {"ok": True}

    # ------------------------------------------------------------ agents
    @app.get("/api/agents")
    def get_agents():
        out = []
        for a in agents.list_agents():
            spec, errs = grammar.validate(a["spec"])
            out.append(a | {"description": grammar.describe(spec) if spec else None, "errors": errs})
        return out

    @app.post("/api/agents")
    def save_agent(doc: dict):
        spec, errs = grammar.validate({**doc, "state": "paused"})
        if not spec:
            raise HTTPException(400, "; ".join(errs))
        if spec.action.ticket:
            need_account(spec.action.ticket.account)
        return agents.save(spec)

    @app.post("/api/agents/{agent_id}/state")
    def agent_state(agent_id: str, s: State):
        if s.state == "armed":
            raise HTTPException(400, "Agents can't be armed yet. An agent previews; it never routes.")
        try:
            return agents.set_state(agent_id, s.state)
        except KeyError:
            raise HTTPException(404, "No such agent")

    @app.delete("/api/agents/{agent_id}")
    def del_agent(agent_id: str):
        agents.delete(agent_id)
        return {"ok": True}

    # ------------------------------------------------------------ keys and settings

    @app.post("/api/keys")
    def put_key(k: KeyBody):
        if k.name not in keys.NAMES or k.name == "schwab.token":
            raise HTTPException(400, "Unknown key")
        keys.put(k.name, k.value.strip())
        adapter.reset()
        journal.write("key_set", name=k.name)          # the name only, never the value
        return {"ok": True, "status": keys.status()}

    @app.delete("/api/keys/{name}")
    def del_key(name: str):
        if name not in keys.NAMES:
            raise HTTPException(400, "Unknown key")
        keys.delete(name)
        adapter.reset()
        journal.write("key_deleted", name=name)
        return {"ok": True, "status": keys.status()}

    @app.put("/api/settings/model")
    def put_model(m: ModelSettings):
        s = _settings()
        s["model"] = m.model_dump(exclude_none=True)
        _save_settings(s)
        return {"ok": True}

    @app.get("/api/schwab/login")
    def schwab_login():
        app_key = keys.get("schwab.app_key")
        if not app_key:
            raise HTTPException(400, "Add your Schwab app key and secret first")
        from countersign.broker.schwab import SchwabAdapter
        url, ctx = SchwabAdapter.auth_url(app_key)
        pending_login["ctx"] = ctx
        return {"url": url, "callback": "https://127.0.0.1:8182"}

    @app.post("/api/schwab/login")
    def schwab_finish(r: Received):
        ctx = pending_login.pop("ctx", None)
        if ctx is None:
            raise HTTPException(400, "Start the login again")
        from countersign.broker.schwab import SchwabAdapter
        try:
            SchwabAdapter.finish_login(keys.get("schwab.app_key"), keys.get("schwab.app_secret"), ctx, r.url)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Schwab login failed: {str(e)[:200]}")
        adapter.reset()
        journal.write("schwab_login")
        return {"ok": True}

    # ------------------------------------------------------------ the page
    dist = _dist()
    if dist and (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}")
        def page(path: str):
            f = (dist / path).resolve()
            if path and f.is_file() and dist.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-store"})
    else:
        @app.get("/")
        def no_page():
            return JSONResponse({"detail": "The UI isn't built. Run: npm --prefix web ci && npm --prefix web run build"})

    return app


def _err(e: Exception) -> str:
    if isinstance(e, ValidationError):
        return "; ".join(str(x["msg"]).removeprefix("Value error, ") for x in e.errors())
    return str(e)


def _dist() -> Path | None:
    try:
        return Path(str(resources.files("countersign") / "web" / "dist"))
    except (ModuleNotFoundError, TypeError):
        return None


def _settings() -> dict:
    f = paths.home() / "settings.json"
    return json.loads(f.read_text()) if f.exists() else {}


def _save_settings(s: dict) -> None:
    (paths.home() / "settings.json").write_text(json.dumps(s, indent=1))

