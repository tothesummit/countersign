# Setup

Start with the demo. It needs no keys and no broker, and nothing in it can reach a real account.

Countersign is developed and used on macOS. The tests also run on Linux. Windows is untested.

Want an AI agent to walk you through it? Use [Set up with an AI agent](ai-agent-setup.md).

- [Install](#install) · [First run](#first-run) · [Desktop window](#desktop-window) · [Alpaca](#alpaca) · [Schwab](#schwab) · [Your first real order](#your-first-real-order)
- [Plain English with a model](#plain-english-with-a-model) · [Your rules](#your-rules) · [Update, remove, revoke](#update-remove-revoke) · [Troubleshooting](#troubleshooting)

## Install

### The quick way

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```bash
uv tool install --python 3.12 https://github.com/tothesummit/countersign/releases/download/v0.2.0a1/countersign-0.2.0a1-py3-none-any.whl
```

uv fetches Python 3.12 if you don't have it. You don't need Node: the release includes the built front-end.

To check that the file was built by this repository's release workflow, download the wheel from the [release page](https://github.com/tothesummit/countersign/releases) and run this with the [GitHub CLI](https://cli.github.com):

```bash
gh attestation verify countersign-0.2.0a1-py3-none-any.whl --repo tothesummit/countersign
```

`pip install countersign` is **not** this project. That name on PyPI belongs to an unrelated package.

### From source

Needs Python 3.12 or newer, and Node 20.19 or newer.

```bash
git clone https://github.com/tothesummit/countersign
cd countersign
(cd web && npm ci && npm run build)
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
pytest -q
```

Activate the environment again (`. .venv/bin/activate`) in each new terminal.

## First run

```bash
countersign up --demo
```

Your browser opens `http://127.0.0.1:8765`. Stop it with Ctrl+C. The demo keeps its own files, so nothing you do there carries over to a real account.

Try the whole path once:

1. In **Ticket**, type `buy 5 SPY limit 500 stop 490 in the individual account` and press **Fill**.
2. Press **Preview**. The approval panel shows the cost, the loss at your stop, and each of your rules with a pass or a fail.
3. Execution is off. Press the execution switch in the header and type the account's name to turn it on.
4. Press **Send**. The order appears on the chart, where you can drag it to change it.
5. Press **Halt**. Nothing sends until you clear it.

## Desktop window

Countersign opens in your browser. To give it a window of its own, install it with the desktop extra:

```bash
uv tool install --force --python 3.12 "countersign[desktop] @ https://github.com/tothesummit/countersign/releases/download/v0.2.0a1/countersign-0.2.0a1-py3-none-any.whl"
countersign up --demo --window
```

From source: `pip install -e '.[dev,desktop]'`. Tested on macOS only. In Chrome or Edge you can also use the browser's own **Install** button.

For a second monitor, press **Pop out** above any chart. That window shows a chart and can't make an order. Tick **Follow the main window** to have it change symbol with you. To keep an arrangement of charts, studies and lists, use **Layouts** in the header.

## Alpaca

The easiest broker to start with, because it has a paper account.

1. Open an account at [alpaca.markets](https://alpaca.markets) and switch to **paper**.
2. Generate an API key and copy both halves.
3. Save them. Each command prompts you, so the key never lands in your shell history:

```bash
countersign keys set alpaca.key_id
countersign keys set alpaca.secret
countersign up
```

Check the connection at any time. This only reads, and prints nothing secret:

```bash
countersign doctor --broker alpaca
```

Paper is the default. `countersign up --live` uses the live endpoint and needs a live key.

## Schwab

You register your own developer app, so only you hold the credentials. Approval can take a few days.

1. Sign up at [developer.schwab.com](https://developer.schwab.com) and create an app with the individual **Trader API**.
2. Set the callback URL to exactly `https://127.0.0.1:8182`.
3. When the app is approved, save its key and secret:

```bash
countersign keys set schwab.app_key
countersign keys set schwab.app_secret
countersign up --broker schwab
```

4. Open the **Keys** tab and press **Log in to Schwab**. Approve the accounts you want.
5. Schwab sends your browser to an address that won't load. That is expected. Copy the whole address, paste it into the box and press **Finish login**.

The login lasts 7 days. The header warns you a day before it ends, and when it lapses Countersign stops rather than show old numbers. Log in again from the Keys tab; you don't need to restart.

`countersign doctor --broker schwab` checks the login, an account, a quote and price bars without sending anything.

## Your first real order

No live order has been placed through Countersign by its maintainer yet. Go slowly:

1. Get comfortable in the demo, then on Alpaca paper.
2. Buy one share with a limit well below the market, so it's unlikely to fill.
3. Check it in your broker's own app.
4. Cancel it from Countersign, and check your broker's app again.

If Countersign says a broker **did not confirm** an order, look in your broker's app before you try again. The order may have gone through.

## Plain English with a model

You don't need one. The built-in reader handles a fixed set of phrasings. For freer wording, add your own key:

```bash
countersign keys set model.anthropic     # or model.openai
```

Or choose **Local** in the Keys tab and point it at any OpenAI-compatible server, such as Ollama. The model sees the words you type and your account names. It never sees balances and can't reach your broker.

## Earnings dates

Neither broker supplies them, so the **Earnings** tab uses Alpha Vantage. Get a [free key](https://www.alphavantage.co/support/#api-key), then paste it in the Keys tab or run:

```bash
countersign keys set data.alphavantage
```

Countersign downloads the whole calendar once a day, so Alpha Vantage never sees which symbols you follow. A date marked **projected** is a guess that can be more than a week off, and some companies are missing. Check the company's own site before you trade around a report.

## Your rules

Your limits live in `~/.countersign/rules.yaml`. Countersign reads the file before every order, so an edit takes effect at once.

```yaml
global:
  halt: false
  max_orders_per_day: 50          # across every account
defaults:
  execution: false                # off until you turn it on, per account
  max_order_pct_of_account: 10    # one order's value as a share of the account
  max_orders_per_day: 10
  allow: []                       # e.g. [SPY, QQQ]; empty allows any symbol
  deny: []
accounts: {}
```

`countersign halt` stops everything from any terminal. `countersign resume` asks you to type `RESUME`. Add `--demo` to either for the demo.

## Update, remove, revoke

**Update:** run the install command with the new version's address. From source: `git pull`, then rebuild the front-end and run `pip install -e .` again.

**Remove:** delete your keys first, while the command still exists.

```bash
for k in alpaca.key_id alpaca.secret schwab.app_key schwab.app_secret schwab.token data.alphavantage model.anthropic model.openai; do countersign keys delete $k; done
uv tool uninstall countersign
```

Your rules and journal stay in `~/.countersign` until you delete that folder.

**Revoke at the broker** if a machine is lost or you suspect a leak:

- **Alpaca:** regenerate or delete the API key in the dashboard.
- **Schwab:** remove the app's access in your Schwab account's security settings, or delete the app at developer.schwab.com.

Working orders stay at the broker. Cancel those in the broker's own app.

## Troubleshooting

| What you see | What to do |
|---|---|
| Not sure what's wrong | Run `countersign doctor --broker alpaca` (or `schwab`, or `--demo`). Each failed line says what to do. |
| `countersign: command not found` | Run `uv tool update-shell`, then open a new terminal. |
| `address already in use` | Another copy is running. Stop it, or use `countersign up --port 8766`. |
| A page saying the front-end isn't built | You installed from source and skipped `npm run build`. |
| Keys won't save on Linux | Countersign needs a desktop keyring such as GNOME Keyring or KWallet. Without one, Alpaca can read `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` from the environment. Schwab needs the keyring, because its login is never read from the environment. |
| Alpaca answers 401 | Paper and live keys are different. Use the paper key, or `--live` with a live key. |
| Schwab login fails | The callback URL must match exactly, with no slash at the end. The address you paste expires quickly, so start again if you waited. |
| An order says **Blocked** | One of your rules failed. The panel names it. |
| Can't change an Alpaca order | Alpaca refuses changes to an order it has accepted but not yet opened, for example on a weekend. Cancel it and place a new one. |

Still stuck? [Open an issue](https://github.com/tothesummit/countersign/issues) with your system, broker and the message you saw. Leave out keys, account numbers and balances. Report security problems [privately](https://github.com/tothesummit/countersign/security/advisories/new).
