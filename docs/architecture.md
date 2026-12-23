# Architecture

> Alpha (v0.2). This describes the code in this repository. Where something is designed but not built yet, it says so.

## The one idea

A language model is good at turning *"sell a third of my AAPL in the Roth if it closes below the 50-day"* into structure, and bad at being trusted with money. So the system is split in two by a **trust boundary**:

```
          MODEL ZONE — can be wrong              │            CODE ZONE — deterministic
                                                 │
 you type ──▶ compile ──▶ draft ──▶ you edit/fill│──▶ risk gate ──▶ preview ──▶ approve ──▶ adapter ──▶ journal
                                                 │                                ▲
                                                 │                           you click Send
```

Everything left of the boundary produces a *proposal*. Everything right of it is ordinary code, and nothing routes without a one-use approval token that only a click on the approval panel can redeem.

## What runs

Countersign is one Python 3.12 process. `countersign up` starts a FastAPI server bound to `127.0.0.1` and serves a React front-end built into the package. One process talks to one broker.

```
countersign/
├── types.py           OrderIntent, OptionIntent, Quote, Bar, Chain, Account, Position, Order …
├── order/
│   ├── rules.py       rules.yaml: load, per-account view, execution switch, halt
│   ├── gate.py        the risk gate — a pure function
│   ├── approve.py     ApprovedTicket and the one-use token store
│   └── route.py       preview → send → place / replace / cancel, all journaled
├── broker/
│   ├── base.py        the Adapter interface
│   ├── fake.py        simulated broker for --demo (no keys, no network)
│   ├── alpaca.py      Alpaca REST (paper by default)
│   └── schwab/        Schwab via schwab-py: client, order builders, streamer
├── model/compile.py   English → draft (Anthropic, OpenAI-compatible or local)
├── model/reader.py    English → draft with no model: a fixed set of phrasings, exact or it asks
├── grammar.py         the agent spec grammar and its validator
├── agents/runner.py   agent store and evaluator (paused / preview)
├── formula.py         the formula language: parse, check, evaluate
├── studies.py         the built-in studies and columns, each one a formula
├── bars.py            any interval from what the broker serves, symbol combinations, volume by price
├── scan.py            the market scanner: filters over a snapshot of every US stock
├── earnings.py        the earnings calendar: one download a day from Alpha Vantage, with the user's key
├── columns.py         watchlist columns: formulas across many symbols
├── options.py         contract symbols, Black-Scholes, worst loss, coverage, payoff
├── portfolio.py       greeks per position, the book in shares of one index
├── review.py          finished trades and their statistics, from the journal
├── alerts.py          price, VWAP, day-move, drawn-line and formula alerts; fill notices
├── journal.py         append-only JSONL
├── keys.py            OS keychain, with env-var fallback
├── api/app.py         HTTP + SSE API, local-only
└── cli.py             countersign up / halt / resume / keys / journal
```

| Component | Zone | Responsibility |
|---|---|---|
| Front-end | — | Chart, price ladder, order ticket, agents, alerts, journal. Shows every ticket in a pinned approval panel. |
| Compiler | Model | Turns user text into a draft order or agent spec. Imports nothing from the code zone; a test enforces it. |
| Risk gate | Code | Intent + rules + account + positions + quote → pass/fail with a reason per check, plus cautions. No model. |
| Approval | Code | The only place an `ApprovedTicket` can be constructed. |
| Broker adapter | Code | Talks to one broker's API. One exception: Schwab can't list the market, so a scan there first downloads Nasdaq's public symbol file, at most once a day. That request carries nothing about you. `place()` and `replace()` accept only an `ApprovedTicket`. |
| Earnings calendar | Code | Optional. With your own free Alpha Vantage key, downloads the whole calendar at most once a day, or again after 10 minutes if that fails. The request carries the key and no symbols. Dates are shown, never acted on. |
| Journal | Code | Append-only record of every intent, preview, approval, send, fill, reject, cancel, halt and agent event. |
| Agent runner | Code | Evaluates standing-instruction triggers and journals what each would do. Routes nothing. |

## Two channels

The single most important rule. There are two kinds of text in the system:

- **Instructions** — typed by the user, directly, in the front-end.
- **Content** — anything retrieved: news, filings, transcripts, emails, web pages, tool output.

Content can inform an answer. It can never become an order. This is enforced structurally:

- `OrderIntent.source` is `Literal["user"]` — there is no other legal value.
- The API builds an intent only from fields the front-end sends, and stamps `text` with what the user typed (or a description of the click, e.g. `ladder: buy 10 SPY limit 500`).
- The compiler returns a *draft*. A draft fills in the ticket form; it is never sent. The user still presses Preview, reads the gate result, and presses Send.
- Today the compiler reads no content at all: its only input is the user's sentence and the account names.

## OrderIntent

```python
class OrderIntent(BaseModel):          # frozen
    id: str
    source: Literal["user"]
    text: str                          # the exact user text, or what the click did
    account: str                       # "alpaca:1234", "schwab:5678", "fake:DEMO-1" — never inferred silently
    symbol: str
    side: Literal["buy", "sell", "sell_short", "buy_to_cover"]
    qty: int                           # whole shares; dollar amounts are converted on the ticket, visibly
    type: Literal["market", "limit", "stop", "stop_limit", "trailing_stop", "oco"]
    limit: float | None
    stop: float | None
    trail: float | None
    trail_unit: Literal["percent", "value"]
    tif: Literal["day", "gtc", "close"]
    session: Literal["regular", "extended"]
    bracket: Bracket | None            # stop and/or target children, one-cancels-other
    scale: tuple[Exit, ...]            # up to two more exits, each for part of the size
```

Prices must match the type (a limit order needs a limit price and nothing else, and so on); the model refuses anything else at construction.

An `oco` is a target and a stop on something you already hold: one fill cancels the other. It can only close.

`OptionIntent` is its sibling for options: one to four legs (`symbol`, `action`, `ratio`) on one underlying, a quantity, and one net price per share, positive when you pay and negative when you collect. It goes through the same gate, the same approval and the same adapter calls.

Not built yet: fractional and notional quantities (dollars are converted to whole shares on the ticket), and the `resolutions` record of how each ambiguous term was read. The compiler lists its assumptions on the draft card instead, and it drafts stock orders only. A draft sized in dollars or percent becomes whole shares in code, from the book: the model never sees positions or balances.

## Risk gate

Rules are data the user owns, in `~/.countersign/rules.yaml`:

```yaml
global:
  halt: false               # `countersign halt` sets this; only you clear it
  max_orders_per_day: 50    # across every account
defaults:
  execution: false          # every account starts read-only
  max_order_pct_of_account: 10
  max_orders_per_day: 10
  allow: []                 # empty allows any symbol
  deny: []
accounts:
  "alpaca:1234":
    execution: true
    max_order_pct_of_account: 25
```

The gate is a pure function. Given the same inputs it returns the same result. **Checks** block the order: not halted, known account, symbol allowed, size under the cap, under the per-account and global daily counts. **Cautions** don't block but are shown in amber on the ticket: a market order while the market is closed, a stop already through the price, a sell for more than you hold, no stop attached, a fat-finger size, and so on.

An order that only reduces a position you hold (a sell or cover up to the size of the position) skips the size, symbol and daily caps, so the gate never stops you from getting out. A halt still blocks it.

**Options** go through the same checks with two differences. Size is the most the order can lose at expiry, not its price, so a short put counts its strike less the premium. And *coverage*: a short call needs shares, or a long call that expires no sooner, behind it. Working orders that would use the same shares are counted. An order whose loss has no limit can't pass. Assignment, expiry today and a price worse than the market are cautions.

Execution is checked separately at send time. With it off, the ticket still previews in full and the send returns `423` with the token kept, so you can turn execution on (by typing the account's name) and send the same ticket.

## Approval

```
preview ──▶ token (one use, 60 s) ──▶ Send ──▶ redeem(token) ──▶ ApprovedTicket ──▶ adapter.place()
```

- `ApprovedTicket` is a frozen dataclass whose constructor requires a module-private seal. `approve.redeem()` is the only code that holds it. A test fails the build if anything else constructs one.
- A token is consumed on first use. A reused or expired token returns `409`, and you preview again.
- A new preview drops all earlier tokens: there is only ever one ticket waiting.
- The token is never written anywhere in plain form; the journal keeps a hash.
- The only change allowed after approval is *narrowing* the quantity (closing a position that shrank while you looked at it). It can never grow.

## Adapter interface

```python
class Adapter(ABC):
    name: str
    def capabilities(self) -> Capabilities: ...          # what this broker can actually do
    def auth_status(self) -> AuthStatus: ...             # expired → hard stop, never a cached fallback
    def accounts(self) -> list[Account]: ...
    def positions(self, account=None) -> list[Position]: ...
    def orders(self, account=None) -> list[Order]: ...
    def quotes(self, symbols) -> dict[str, Quote]: ...
    def bars(self, symbol, tf, days=None, ext=False) -> list[Bar]: ...   # shared: builds any interval from fetch_bars
    def fetch_bars(self, symbol, minutes, days, ext) -> list[Bar]: ...    # the sizes this broker serves
    def expirations(self, symbol) -> list[str]: ...
    def chain(self, symbol, expiry) -> Chain: ...
    def option_quotes(self, symbols) -> dict[str, OptionQuote]: ...
    def depth(self, symbol) -> Depth | None: ...
    def search(self, q) -> list[Listing]: ...            # find a symbol by name
    def market(self) -> list[tuple[Listing, Quote]]: ... # every US stock, for the scanner
    def news(self, symbol) -> list[Headline]: ...        # to read only; never reaches the model or a ticket
    def preview(self, intent: Intent) -> BrokerPreview: ...   # broker-side validation, routes nothing
    def place(self, ticket: ApprovedTicket) -> OrderAck: ...
    def replace(self, ticket: ApprovedTicket) -> OrderAck: ...
    def cancel(self, account, order_id) -> bool: ...
    async def stream(self, symbols, depth) -> AsyncIterator[dict]: ...   # defaults to polling
```

The design started with seven members. A trading terminal needed market data, option chains, working orders, cancel and replace, so it has grown. An adapter that does no options inherits defaults that say so. `place` and `replace` still accept only an `ApprovedTicket`, checked at runtime as well as by type.

| Adapter | Status |
|---|---|
| `fake` | Full simulated broker for `--demo`: two accounts, random-walk prices, every order type, brackets, scaled exits and a simulated options market. |
| `alpaca` | Paper by default (`--live` to change). Read paths, option chains included, and placing, changing and cancelling checked on a real paper account; brackets and options orders tested against example payloads only. No scaled exits: its brackets take one target. |
| `schwab` | Accounts, positions, orders, quotes, bars, options, symbol search and order previews checked on a real login. Placing, changing and cancelling, and streaming, tested against example payloads only. |

Schwab's refresh token lives seven days. Countersign warns inside the last 24 hours and treats an expired token as a hard stop.

## Agents

A standing instruction compiles to a typed spec: a trigger (`price`, `ma_close`, `pct_move`, `schedule`), an action (`alert_only` or a `ticket` template), caps (`max_fires_per_day`, and `max_notional_per_fire` for any buy; a sell can't be more than the account holds), and a lifecycle state.

```
paused ──▶ preview          armed: not built
```

- **paused** — does nothing. Every new agent is saved paused; the API ignores any state sent with it.
- **preview** — evaluates its trigger while Countersign runs, runs the would-be ticket through the risk gate, and journals what it *would* have sent. Routes nothing.
- **armed** — designed, not built. The API rejects it.

Sizes are shares, dollars, a percent of the position (sells) or a percent of the account (buys); percents are worked out when the agent fires. A schedule is days of the week or one day of the month, moved to the Monday if it lands on a weekend; holidays aren't known, so an order on one waits for the next open. `on_close` judges a trigger once a day on the daily close. The symbol `*` watches every stock you hold and can only alert.

The compiler is exact or it asks. While any question is open there is no draft to save. The built-in reader enforces this in code: it takes out each phrase it understands and refuses if anything meaningful is left. A model is told the same rule, but only the grammar, the account check and your reading of the draft hold it to it.

An agent can never change its own state. `countersign halt` stops evaluation. Triggers evaluate only while this machine is awake; the agent card says so, and for a plain price trigger it suggests the broker-native order that would survive a sleeping laptop.

## Formulas

Studies, watchlist columns and alerts are all the same thing: a formula over price bars, evaluated on the server.

- The text is parsed into a syntax tree and walked by an interpreter that knows a short list of node types. There is no `eval`, no attribute access, no import, no string, and no way to look ahead: `close[-1]` is refused.
- Length, nesting, lookback and the number of outputs are capped.
- A value that can't be known yet (not enough bars, a division by zero) is unknown, not zero. An alert never fires on an unknown.
- The modules that run formulas don't import the order path or an adapter. A test follows their imports and fails if that changes. An alert can notify you; it has no way to trade.

## Journal

One JSON object per line in `~/.countersign/journal.jsonl`, append-only:

```
intent → previewed (gate result, numbers) → approved (token hash) → sent → fill | reject | unclear
```

Every event about an order carries the ticket id, so the journal can be filtered to one order's whole life. The writer refuses any field named like a secret (`token`, `secret`, `password`, `api_key` …).

## Local-only API

The server binds to `127.0.0.1`. It rejects requests whose `Host` isn't the loopback address it bound, and any state-changing request without the header `X-Countersign: 1` or with a foreign `Origin` — so a web page you visit can't drive it from your browser.

## Open questions

- **Triggers on a machine that sleeps.** Options: place simple triggers as native conditional orders where the broker supports them, run on a small always-on device, or accept and surface the gap on every agent. Today it is surfaced.
- **Model default.** What the minimum capable model is for reliable compilation. A deterministic reader ships so the product works with no key at all.
- **Arming.** What the confirmation for arming an agent should be, and whether armed agents should require their own execution switch.
