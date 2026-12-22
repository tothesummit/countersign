# Set up Countersign with an AI agent

A coding agent such as Claude Code or Codex can install Countersign, walk you through your broker's developer site, and check that the connection works. You handle three things yourself: your keys, your broker login, and every order.

Prefer to do it by hand? Use the [setup guide](setup.md).

## Who does what

| The agent | You |
|---|---|
| Installs Countersign and opens the demo | Create the broker account and accept its terms |
| Explains each step on the broker's site | Copy the keys, and type them into **your own** terminal |
| Runs `countersign doctor` and reads the result | Log in to your broker |
| Fixes install and connection problems | Turn execution on, set your limits, and press Send |

**Never paste a key, a password, or the address Schwab sends you back to into a chat.** The agent doesn't need them. If one asks, say no.

## 1. Paste this into your agent

Open the agent in an empty folder and paste the prompt for your broker.

### Alpaca (start here: it has a paper account)

```text
Help me install Countersign and connect it to my Alpaca PAPER account.

Read these first and follow them:
https://github.com/tothesummit/countersign/blob/main/AGENTS.md
https://github.com/tothesummit/countersign/blob/main/docs/setup.md

1. Install it with the command in the setup guide. Don't use "pip install countersign":
   that is a different project.
2. Run "countersign doctor --demo" and fix anything that fails.
3. Tell me, step by step, how to get paper API keys from Alpaca.
4. Ask me to run these two commands in my own terminal, then wait until I say I'm done:
     countersign keys set alpaca.key_id
     countersign keys set alpaca.secret
5. Run "countersign doctor --broker alpaca". Explain any FAIL line and help me fix it.
6. When it passes, tell me the command to start Countersign, and stop there.

Rules: never ask for, read, print or type a key, password or login link. Never turn on
execution, send or cancel an order, edit my rules file or clear a halt.
```

### Schwab

```text
Help me install Countersign and connect it to my Schwab account.

Read these first and follow them:
https://github.com/tothesummit/countersign/blob/main/AGENTS.md
https://github.com/tothesummit/countersign/blob/main/docs/setup.md

1. Install it with the command in the setup guide. Don't use "pip install countersign":
   that is a different project.
2. Run "countersign doctor --demo" and fix anything that fails.
3. Tell me, step by step, how to register my own app at developer.schwab.com with the
   individual Trader API. The callback URL must be exactly https://127.0.0.1:8182
   Schwab's approval can take days. If I'm still waiting, stop here.
4. Ask me to run these two commands in my own terminal, then wait until I say I'm done:
     countersign keys set schwab.app_key
     countersign keys set schwab.app_secret
5. Ask me to run "countersign up --broker schwab" in my own terminal, open the Keys tab
   and log in there. The page Schwab sends me to won't load. That's expected: I paste its
   address into Countersign, not into this chat. Wait until I say I'm done.
6. Run "countersign doctor --broker schwab". Explain any FAIL line and help me fix it.
7. When it passes, stop there.

Rules: never ask for, read, print or type a key, password or login link. Never turn on
execution, send or cancel an order, edit my rules file or clear a halt.
```

## 2. Save the keys yourself

Open a normal terminal window, not the agent's. `countersign keys set …` asks for the key, hides what you type, and puts it in your system's keychain. It never reaches your shell history or the agent.

## 3. Check the connection

```bash
countersign doctor --broker alpaca    # or schwab
```

It logs in and reads an account, a quote and some price bars. It can't send an order, and it prints no keys, balances, holdings or account numbers, so the output is safe to share with the agent. When something fails, the line says what to do.

## 4. Before you turn execution on

**Close the agent session first.** An agent with a terminal can run anything you can. That includes calling Countersign's local page or reading files your user account can read. Countersign's approval step protects you from its own model, from imported agents and from text they read. It can't protect you from another program running as you.

So:

- Leave execution off while an agent has access to your terminal.
- Don't let an agent run in a mode that skips its permission questions on the machine you trade from.
- Don't give an agent control of the browser window Countersign is open in.
- Turn execution on yourself, by typing the account's name in the header.

Then follow [Your first real order](setup.md#your-first-real-order).

## AI inside Countersign

That's a separate thing, and it's optional. Countersign can use a model to read plain-English orders and to write standing instructions in the **Agents** tab. That model gets the words you type and your account names. It can't see balances or reach your broker, and it only fills in a ticket for you to check. See [Plain English with a model](setup.md#plain-english-with-a-model).

Standing instructions run in preview only. They show what they would have done and can't place orders.

## If it gets stuck

| What happens | What to do |
|---|---|
| The agent asks for your key | Refuse, and run `countersign keys set …` in your own terminal. |
| `countersign: command not found` | Run `uv tool update-shell`, then open a new terminal. |
| `doctor` says a key isn't saved, but you saved it | Check the name. Use the same system user for both. On Linux you need a desktop keyring. |
| The Alpaca login fails | Paper and live keys are different. Countersign uses paper unless you add `--live`. |
| The Schwab login fails | The callback must be exactly `https://127.0.0.1:8182`, with no slash at the end. Start again if you waited: the address expires quickly. |
| You pasted a key into the chat | Treat it as leaked. Delete it on your broker's site and make a new one. |
