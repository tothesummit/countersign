# Spec: v0.2, the trading desk

v0.1 proved the order path: chart, ladder, ticket, risk gate, approval. v0.2 makes it somewhere a
working trader could spend the day. This document says what that takes, what gets built now, what
waits, and what Countersign won't do.

## How the list was made

We read the public manual of the desktop platform most active US retail traders know, Charles
Schwab's thinkorswim, page by page, and asked of each feature: what job does a trader hire it for?
The answers are grouped by job below. This is a list of *jobs*, described in our own words. No
code, text, scripts, artwork or study source was copied, and Countersign is not affiliated with
or endorsed by Schwab.

Three lessons from it shape the design:

1. **One engine, many surfaces.** The most powerful idea in that platform is that one small
   formula language drives chart studies, alerts, watchlist columns and scans. Ours drives the first three; the scanner has fixed filters.
2. **The order is a structure, not a click.** Entries carry their exits. Exits cancel each other.
   Options orders are several legs at one price.
3. **Risk is a picture.** Options traders decide from a profit-and-loss curve, not a price.

And one gap worth filling: traders ask for an honest record of how they actually trade. Countersign
already journals every order with the words that produced it, so a trade review comes naturally.

## Assumptions

- One user, one machine, one broker per process, as in v0.1.
- US stocks, ETFs and their options. No futures, forex or crypto.
- Every v0.1 promise stands: one approval per order, execution off by default, agents never route.
  No feature below adds a way to send without pressing Send.
- The broker is the only source of market data. Where a broker doesn't supply something, the
  screen says so instead of guessing.
- Schwab's reads and order previews are checked on a real login. Its order paths are tested against
  example payloads only until a first live order.

## Capability map

**Now** = in v0.2. **Later** = wanted, with the reason it waits. **No** = deliberately out.

### Entering and managing orders

| Job | | Notes |
|---|---|---|
| Market, limit, stop, stop-limit, trailing stop; day or until cancelled; extended hours | v0.1 | |
| Trade at the closing auction | Now | market or limit, `tif: close` |
| Attach a stop and target to an entry | v0.1 | |
| Scale out: up to three stop/target pairs on one entry | Now | Schwab and demo; Alpaca has no such order |
| Protect a position you already hold with a stop *and* a target that cancel each other | Now | one order, type `oco` |
| Move a stop to break-even in one click | Now | arrives as a change to approve |
| Size in dollars, or by what you're willing to lose | Now | the ticket shows the share count it worked out |
| Multi-leg options order at one net price | Now | one to four legs |
| Reverse a position | Later | two orders under one approval would break a promise; flatten, then open |
| Submit when a condition is met | Later | it is an armed agent by another name, and armed agents need their own design |
| Step an options limit through the spread until it fills | Later | each step is a new price nobody approved; needs a range on the ticket |
| One-click sending with no confirmation | **No** | it is the thing this project exists to prevent |

### Ladder and tape

| Job | | Notes |
|---|---|---|
| Click a price to stage, drag to move, depth, join bid/ask, flatten, cancel all | v0.1 | |
| See open profit at each price row | Now | |
| See how much traded at each price | Now | from the day's one-minute bars, spread across each bar's range |
| Time and sales | Now | built from quote updates; not a full exchange tape, and the panel says so |
| Keyboard staging | Now | off until switched on; keys stage, only Send sends |

### Charts

| Job | | Notes |
|---|---|---|
| Any interval from 1 minute to a year, extended hours | Now | hour bars start at the 9:30 open |
| Candles, hollow candles, smoothed (Heikin Ashi), bars, line, area; log scale | Now | |
| A library of standard studies | Now | 48, each a visible formula you can copy and change |
| Write your own study | Now | |
| Trend lines, rays, arrows, levels, channels, pitchforks, retracements, extensions, boxes, measure, risk and reward, anchored VWAP, notes | Now | drag to move, undo, recolor |
| Volume by price | Now | |
| Compare with another symbol; chart a ratio or a spread | Now | type `=SPY/QQQ` |
| One, two, four or six charts, linked or not | Now | |
| A chart in a window of its own, for a second monitor | Now | shows no orders and can't make one |
| Save a chart as a picture | Now | |
| Save an arrangement of charts, studies and lists by name | Now | |
| Replay | v0.1 | |
| Earnings, dividends and splits on the chart | Later | the next earnings date shows beside the quote |
| Strategy backtesting | **No** | a research tool with its own ways to mislead; out of scope |

### Finding things

| Job | | Notes |
|---|---|---|
| Two lists side by side, sort by any column, flip with the arrow keys | Now | |
| Your own columns | Now | any formula |
| Find a symbol by company name; paste or copy a whole list | Now | |
| Headlines for a symbol | Now | Alpaca and demo; Schwab's API has none. Read only: a headline can't fill a ticket |
| Earnings calendar, for your symbols or every company | Now | needs a free Alpha Vantage key. Dates without a time of day are projected and can be more than a week off; some companies are missing |
| Economic calendar | Later | neither broker API supplies one |
| Scan the whole US market by price, change on the day and volume | Now | regular hours; Alpaca's free feed runs 15 minutes late |
| Scan for a formula | No | it needs price history for every stock; sorting a list by your own column covers part of it |

### Alerts

| Job | | Notes |
|---|---|---|
| Price, session VWAP | v0.1 | |
| Percent move on the day; a drawn trend line; any formula | Now | |
| A message board: what happened, when, unread first | Now | survives a restart; it reads the journal |

### Options

| Job | | Notes |
|---|---|---|
| Expirations and chain with bid, ask, volume, open interest, IV and greeks | Now | |
| Build a spread by clicking the chain, or pick a common one | Now | vertical, straddle, strangle, butterfly, condor, iron condor, calendar |
| Profit and loss at expiry and before, with price, date and volatility you can move | Now | |
| Break-evens, most you can make, most you can lose, chance of profit | Now | chance is the model's, from implied volatility, and is labelled so |
| Position greeks, and the whole book restated in index shares (beta weighting) | Now | |
| Close or roll a position | Now | roll is one four-leg-or-fewer order |
| Historical chains | Later | no broker API supplies them |
| Uncovered calls | **No** | the gate refuses any order that leaves a short call with nothing behind it |

### Knowing how you did

| Job | | Notes |
|---|---|---|
| Round trips, win rate, average win and loss, profit factor, expectancy | Now | from journaled fills only |
| By symbol, by hour, by holding time | Now | |
| Notes and tags on a trade | Now | appended to the journal, never edited in place |
| Export finished trades | Now | CSV |

## Design

### Formulas

`countersign/formula.py`. A formula is one expression, optionally preceded by named steps:

```
fast = ema(close, 9)
slow = ema(close, 21)
crosses_above(fast, slow) and volume > 1.5 * sma(volume, 20)
```

- Series: `open high low close volume`, plus `hl2 hlc3 ohlc4`. `close[1]` is one bar back.
- Arithmetic, comparison, `and` / `or` / `not`, and a fixed list of functions.
- A formula may end in several values (`upper, middle, lower`), which draws several lines.
- A bar where the answer is unknown (not enough history) is empty, and an empty condition is not true.
- **Safety.** Formulas are parsed and walked against a whitelist. There is no `eval`, no attribute
  access, no imports, no loops, no strings, and limits on length and on lookback. A shared formula
  can be wrong; it can't be dangerous.
- A formula can draw, fill a column and notify. It can't build an order. Nothing in `formula.py` or the
  column and alert code imports the order path, and a test enforces it.

### Orders

`OrderIntent` gains the type `oco`, the time in force `close`, and `scale` (further stop/target
pairs, each for part of the size). A new `OptionIntent` holds one to four legs, a quantity and a net
price: above zero you pay, below zero you collect. Both go through the same gate, the same one-use
token and the same sealed `ApprovedTicket`.

The gate on an options order:

| Check | Rule |
|---|---|
| Uncovered calls | Refused if the order leaves more short calls uncovered than before. A short call is covered by a long call that lasts at least as long, or by 100 shares |
| Size | The most the order can lose at expiry, against the same cap as a stock order. A cash-secured put therefore counts at nearly its full strike |
| Closing | Every leg closes, and no more than you hold: size, symbol and daily caps don't apply |
| Symbol | Allow and deny lists read the underlying |
| Cautions | Expires within a day; wide market; paying over the ask or collecting under the bid; short put may be assigned; a market order on options |

Worst loss is worked out conservatively when legs expire on different days: a long leg that ends
before a short leg protects nothing.

### Adapter

New, with defaults that say "not supported" so an adapter can omit them:
`expirations(symbol)`, `chain(symbol, expiry)`, `option_quotes(symbols)`. `bars()` takes any interval
and an extended-hours flag; each broker fetches its nearest native interval and shared code
builds the rest. Option symbols are the standard 21-character form without padding inside
Countersign (`SPY270115C00500000`); adapters translate.

### Screen

Four workspaces, one approval panel that never leaves:

```
 Trade      lists · chart(s) · ladder / ticket / tape
 Options    chain · spread builder · profit and loss
 Portfolio  positions with greeks · beta weighting · close / roll
 Review     results · by symbol · round trips with notes
```

## Done when

1. Every "Now" row works in `countersign up --demo`, in a browser.
2. The v0.1 invariants pass unchanged, and cover options orders too.
3. New tests: the formula language refuses everything outside its whitelist; option pricing against
   published values; worst-loss and coverage on each common spread; OCO and scaled exits on the
   simulator; the Schwab and Alpaca payloads for each new order.
4. No order is sent to a real broker by any test or by the author.

## After v0.2

First live Schwab orders at one share, before anything else is added. Then armed agents, which
unlock conditional orders. Then a third broker.
