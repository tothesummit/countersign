<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/lockup-dark.svg">
  <img src="docs/assets/lockup-light.svg" alt="Countersign" height="52">
</picture>

### Trade in plain English, on the broker you already have.

A self-hosted agent that turns what you type into an order ticket, checks it against your own rules,<br>
and routes it to your own brokerage — only after you approve it.

[![status](https://img.shields.io/badge/status-alpha-0071e3?style=flat-square)](#roadmap)
[![runs on](https://img.shields.io/badge/runs_on-your_machine-1d1d1f?style=flat-square)](#faq)
[![brokers](https://img.shields.io/badge/brokers-Schwab_·_Alpaca-1d1d1f?style=flat-square)](#brokers)
[![license](https://img.shields.io/badge/license-AGPL--3.0-86868b?style=flat-square)](LICENSE)

[Try it](#try-it) · [Setup](docs/setup.md) · [Set up with an AI agent](docs/ai-agent-setup.md) · [How it works](#how-it-works) · [Security](SECURITY.md) · [Architecture](docs/architecture.md) · [Brokers](#brokers) · [Roadmap](#roadmap) · [FAQ](#faq)

<br>

<img src="docs/assets/compile.jpg" width="520" alt="The Agents panel in demo mode: sell a third of my AAPL in the individual account if it closes below the 50-day, compiled into a trigger, a ticket and caps, with what it assumed and a Save, paused button.">

</div>

> [!IMPORTANT]
> **Alpha (v0.2).** Countersign runs: a local trading terminal for stocks and options, with a pinned approval panel every order has to pass, on Alpaca, Schwab or a built-in simulator. Execution is off for every account until you turn it on, and agents can only run in preview. Placing, changing and cancelling are tested on an Alpaca paper account; Schwab reads and order previews are tested on a real login. **No live order has been placed at any broker yet.** Use small size, or the demo, until it has a track record.

## Try it

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```bash
uv tool install --python 3.12 https://github.com/tothesummit/countersign/releases/download/v0.2.0a1/countersign-0.2.0a1-py3-none-any.whl
countersign up --demo
```

The demo opens in your browser on a simulated broker. It needs no keys and can't reach a real account.

**[Setup guide](docs/setup.md)**: connect Alpaca or Schwab, set your limits, install from source, revoke access, fix common problems.

**[Set up with an AI agent](docs/ai-agent-setup.md)**: a prompt to paste into Claude Code or Codex. It installs Countersign and checks your broker connection; you keep the keys, the login and every order.

**In its own window:** install with the desktop extra and run `countersign up --window`. [How](docs/setup.md#desktop-window)

`countersign halt` stops everything from another terminal. `countersign resume` asks you to type `RESUME`.

## The terminal

<img src="docs/assets/terminal.jpg" width="900" alt="The Trade workspace in demo mode: two watchlists, a five-minute chart with studies and a risk-and-reward drawing, a price ladder, positions, the message board and the approval panel.">

Four workspaces share one symbol, one account and one approval panel.

| Workspace | What's there |
|---|---|
| **Trade** | Up to six charts at any interval from a minute to a year, and more in windows of their own. 48 studies, 14 drawing tools (pitchfork, fib retracement and extension, anchored VWAP, risk and reward), volume by price, comparison and replay. A price ladder with volume and profit at each price, an order ticket, time and sales, two watchlists, a scan of the whole US market by price, change and volume, an earnings calendar, headlines where the broker supplies them, positions and working orders. Find a symbol by company name. Save layouts by name. Drag an order on the chart to move it. |
| **Options** | The chain with greeks, and a builder for up to four legs at one net price: verticals, condors, butterflies, calendars, covered calls. Profit and loss against price, date and volatility, with break-evens and the most you can lose. |
| **Portfolio** | Greeks for every position, the whole book restated in shares of one index, close and roll. |
| **Review** | Your finished trades, from the journal: win rate, profit factor, worst stretch, by symbol, hour, time held or tag. Add notes, export to CSV. |

Orders: market, limit, stop, stop limit, trailing stop, on the close, a target and stop pair on something you hold, and brackets with up to three targets. Size by shares, dollars, or what you're willing to lose.

**One formula language** drives studies, watchlist columns and alerts:

```
fast = ema(close, 9)
crosses_above(fast, vwap()) and volume > 1.5 * sma(volume, 20)[1]
```

It is arithmetic on price bars and nothing else. It can't read a file, reach the network or place an order, so a formula someone sends you can be wrong but not dangerous.

**Coming from thinkorswim or TradingView?** The daily tools are here: ladder, multi-chart, drawing, custom studies, spreads, risk curves, replay. There's a basic market scanner (price, change on the day, volume), but not one that scans on studies or your own formulas. Not here: futures, forex or crypto, strategy backtesting, conditional orders, an economic calendar, historical option chains, a mobile app. Both of those have far bigger study libraries.

What's in, what's later and what's left out on purpose: [`docs/spec-v0.2.md`](docs/spec-v0.2.md)

## The problem

**AI agents can trade now — if you move your money.** Brokerages started shipping agents you instruct in plain English. They run inside that broker, on balances held there.

**Self-hosted agents can do anything — which is the problem.** General-purpose agents that run on your own machine spread fast in 2026, and so did what went wrong with them: API keys in plaintext, poisoned skill marketplaces, instructions hidden inside the pages they read. Point that at a brokerage account and it stops being a data problem.

**Most self-directed money isn't moving.** It sits at brokers people have used for decades, in accounts they won't transfer for a feature.

Countersign is the narrow tool for that gap: one job — turning instructions into orders at *your* broker — designed on the assumption that it will be attacked.

## What it does

You write what you want. Countersign turns it into a ticket with every field explicit, and waits.

| You type | It becomes |
|---|---|
| `sell a third of my AAPL in the individual account if it closes below the 50-day` | A conditional sell, a third of what that account holds when the daily close crosses under the 50-day simple average |
| `buy $2,000 of VTI in the IRA on the first of every month` | A monthly buy, capped at $2,000 each time |
| `if SPY closes below its 200-day, put 5% of the individual account into SGOV, at most $5,000` | A conditional buy, sized when it fires, under your cap |
| `tell me if anything I own closes 8% below cost — don't sell` | An alert on every stock you hold. It can't place orders |
| `buy 10 AAPL limit 190 stop 180 in the IRA` | A filled-in ticket: limit buy with a stop attached |

All five work in `countersign up --demo` with no model key, and a test compiles each one from this table.

**Exact, or it asks.** Leave out the account or the most it may spend and it asks, and you answer in the same box. Say something it can't represent and it quotes the words back instead of drafting the nearest thing: "the first Monday of every month" never turns into "every Monday".

## How it works

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme-pipe-dark.png">
  <img src="docs/assets/readme-pipe-light.png" width="900" alt="Six steps split by a trust boundary. Model zone: you type, compile, resolve. Code zone: check, approve, route and journal.">
</picture>
</div>

| # | Step | Done by | What happens |
|---|---|---|---|
| 1 | You type | You | Terminal or chat. Voice and Telegram later. |
| 2 | Compile | Model | English becomes a typed `OrderIntent`. The model has no broker access. |
| 3 | Resolve | Model + you | Every ambiguity becomes an explicit field, or a question back to you. |
| 4 | Check | Code | Your rules, as data: caps, allowlists, halts. No model in this step. |
| 5 | Approve | You | You see the ticket. Nothing routes until you say so. |
| 6 | Route & journal | Code | Sent to your broker, stored with the exact words that produced it. |

**The trust boundary is the whole design.** A language model is good at turning a sentence into structure and bad at being trusted with money, so it only ever produces a *proposal*. Everything past the boundary is ordinary deterministic code, and `place()` accepts only an `ApprovedTicket` — a type that can be constructed in exactly one place.

Detail: [`docs/architecture.md`](docs/architecture.md)

## Security model

| Rule | Why it matters |
|---|---|
| **The model never holds the pen.** | It emits a typed intent. Code validates it and places it. |
| **Two channels.** | Text the agent *reads* — news, filings, email, web pages — can never create an order. Only you can. This is the prompt-injection defense, enforced in types rather than requested in a prompt. |
| **Keys stay in the OS keychain.** | Never in a config file, log, backup or the journal. |
| **Read-only until you say otherwise.** | Execution is a per-account switch, off by default. |
| **Nothing arms itself.** | New and imported agents start paused. `countersign halt` stops everything. |

Nine threats, their failure modes, and five release invariants: [`SECURITY.md`](SECURITY.md)

## Brokers

| Broker | Status | Notes |
|---|---|---|
| Charles Schwab | **Alpha** | Account data, quotes, options and order previews checked on a real login; first live orders pending |
| Alpaca | **Alpha** | Paper by default. Quotes, bars, positions, option chains, placing, changing and cancelling checked on a real paper account |
| Interactive Brokers | Planned | v0.5 |
| Tradier | Planned | After v0.5 |
| tastytrade | Planned | After v0.5 |
| Fidelity | Not possible | No retail trading API |
| Vanguard | Not possible | No retail trading API |

Adapters talk to each broker's own API. Countersign will not route your credentials through a third-party aggregator to widen coverage — that puts someone else between you and your account, which is the thing this project exists to avoid.

## Agents

Standing instructions compile to the same typed ticket and pass the same risk gate. An agent watches a price, a move from the prior close or from your cost, a daily close against a moving average, or the calendar, then alerts you or sizes a buy or a sell. Orders from an agent can't carry a stop yet, and it watches one condition at a time.

| State | What it does |
|---|---|
| `paused` | Nothing. Every new or imported agent starts here. |
| `preview` | Evaluates its trigger and journals what it *would* have done. Routes nothing. |
| `armed` | Produces tickets through the full pipeline, inside its caps. *Not built yet.* |

You write agents in the Agents tab. Type an instruction, read the compiled spec and its assumptions, save it (paused), and switch it to preview to see what it would have sent. The compiler uses your own model key (Anthropic, any OpenAI-compatible API, or a local model), or a built-in reader that needs no key. The built-in reader knows a fixed set of phrasings. A model understands freer English, but it can misread you, so check the compiled fields before you save.

Triggers evaluate while your machine is awake — a real cost of self-hosting. Where a broker supports native conditional orders, simple triggers can live at the broker instead.

## Repository

```
.
├── LICENSE                AGPL-3.0
├── AGENTS.md              rules for AI agents working here or setting it up
├── CONTRIBUTING.md        contribution terms
├── README.md
├── SECURITY.md            threat model · release invariants
├── pyproject.toml
├── countersign/           the Python package: order path, risk gate, adapters, agents, API, CLI
├── web/                   the React front-end, built into countersign/web/dist
├── tests/                 including the release invariants
└── docs/
    ├── setup.md           install, brokers, rules, revoking access, troubleshooting
    ├── ai-agent-setup.md  have Claude Code or Codex set it up, safely
    ├── architecture.md    trust boundary · OrderIntent · adapters · agents
    ├── spec-v0.2.md       what a full trading terminal needs, and what of it is here
    ├── index.html         project website, served from /docs
    └── assets/            logos, README images, social preview
```

## Roadmap

- [x] **Design** — architecture, `OrderIntent` schema, adapter interface, threat model
- [x] **v0.1 — Terminal (alpha).** Chart, ladder, ticket and approval panel on Schwab, Alpaca and a simulator. Execution behind a per-account switch, the risk gate, the journal, halt. Agents in `paused` and `preview`. Alerts.
- [x] **v0.2 — The full terminal (alpha).** Options, formulas, portfolio greeks, trade review, more order types.
- [ ] **v0.3 — Schwab, proven.** First live orders at one share, reconcile, and whatever they teach.
- [ ] **v0.4 — Armed agents.** The last step of the `paused → preview → armed` lifecycle, behind its own confirmation. Conditional orders come with it.
- [ ] **v0.5 — IBKR.** The interface proves itself or gets rewritten.

## FAQ

<details>
<summary><strong>Is Countersign a broker?</strong></summary><br>

No. Your money stays at your own brokerage. Countersign is software on your machine that sends instructions to that broker's API, the way a desktop trading platform does. It holds no funds and takes no custody.
</details>

<details>
<summary><strong>Does it tell me what to buy?</strong></summary><br>

No. It ships no signals, no picks, no strategies. The watchlist is yours to fill. You bring the decisions; it builds the machine that carries them out and keeps you honest about what you actually instructed.
</details>

<details>
<summary><strong>Why self-hosted instead of a hosted app?</strong></summary><br>

Because a hosted version would have to hold your broker credentials. That single design choice is what creates most of the risk in this category — a breach of the service becomes a breach of every connected account. Running locally means the credentials never leave your machine and there's nothing central to steal.
</details>

<details>
<summary><strong>Why not use an aggregator to support more brokers?</strong></summary><br>

Aggregators would widen broker coverage considerably — but they work by holding your tokens, which reintroduces exactly the third party this project exists to remove. Direct adapters mean fewer brokers and no middleman. That trade is deliberate.
</details>

<details>
<summary><strong>Which AI model does it use?</strong></summary><br>

Your own — an API key you supply, or a local model. Still an open question: the minimum model capable of compiling instructions reliably. The model only ever produces a proposal, so a weaker one degrades into worse suggestions, never into a wrong order.
</details>

<details>
<summary><strong>What happens when my computer is asleep?</strong></summary><br>

Triggers don't evaluate. That's an honest cost of self-hosting. Where a broker supports native conditional orders, simple triggers can be placed at the broker so they survive independently; complex ones need the machine awake, and the agent tells you which kind you have.
</details>

<details>
<summary><strong>Can I use it today?</strong></summary><br>

As an alpha, yes — see [Try it](#try-it). `countersign up --demo` runs the whole terminal on a simulated broker with no keys. On a real account, execution stays off until you turn it on for that account by typing its name, and every order still waits for you to press Send.
</details>

<details>
<summary><strong>Why was the design published before the code?</strong></summary><br>

Because the security model is the product. A threat model published after an implementation is a description of what got built; published first, it's a commitment that can be argued with while changing it is still cheap. The invariants in it are now tests that run on every commit.
</details>

<details>
<summary><strong>How can I help?</strong></summary><br>

Attack the threat model. The most valuable contribution is an issue explaining how the two-channel rule or the risk gate could be bypassed. Pull request terms are in [`CONTRIBUTING.md`](CONTRIBUTING.md).
</details>

## License

[GNU AGPL-3.0](LICENSE). Use it, change it and self-host it freely. If you distribute it, or run a modified version as a network service, you have to publish your source under the same license.

---

<sub>Countersign is software you run yourself. It is not a broker-dealer or investment adviser, holds no funds or credentials on anyone's behalf, and provides no investment advice or recommendations. Trading involves risk of loss, and you are responsible for every order you approve. Broker names identify compatibility only and imply no endorsement.</sub>
