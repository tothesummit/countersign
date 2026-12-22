"""countersign up | doctor | halt | resume | keys | journal"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import threading
import webbrowser
from pathlib import Path

DISCLAIMER = """\
Countersign is alpha software you run yourself. It is not a broker or an adviser and gives no
advice. Trading involves risk of loss, and you are responsible for every order you approve.
Execution is off for every account until you turn it on."""


def _demo_home(args) -> None:
    if getattr(args, "demo", False):
        os.environ["COUNTERSIGN_HOME"] = str(Path(os.environ.get("COUNTERSIGN_HOME") or Path.home() / ".countersign") / "demo")


def _up(args) -> int:
    _demo_home(args)
    import uvicorn

    from countersign import paths
    from countersign.api.app import create_app
    from countersign.broker import make

    broker = "fake" if args.demo else (args.broker or os.environ.get("COUNTERSIGN_BROKER") or "alpaca")
    adapter = make(broker, live=args.live)
    seen = paths.home() / ".disclaimer-seen"
    if not seen.exists():
        print(DISCLAIMER + "\n")
        seen.write_text("1")
    url = f"http://127.0.0.1:{args.port}"
    print(f"Countersign {'demo ' if args.demo else ''}on {url}  ·  broker: {adapter.name}  ·  files: {paths.home()}")
    config = uvicorn.Config(create_app(adapter, demo=args.demo, port=args.port), host="127.0.0.1", port=args.port, log_level="warning")
    if args.window:
        from countersign import window
        return window.run(uvicorn.Server(config), url)
    if not args.no_open:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.Server(config).run()
    return 0


def _doctor(args) -> int:
    """Can Countersign reach the broker? Reads only, and prints no key, balance, holding or account number."""
    _demo_home(args)
    from countersign import keys
    from countersign.api.app import _dist
    from countersign.broker import make
    from countersign.order import rules

    broker = "fake" if args.demo else (args.broker or os.environ.get("COUNTERSIGN_BROKER") or "alpaca")
    good = True

    def say(ok: bool, what: str, fix: str = "") -> bool:
        nonlocal good
        good &= ok
        print(f"{'ok  ' if ok else 'FAIL'}  {what}{'' if ok or not fix else f'. {fix}'}")
        return ok

    say(bool((d := _dist()) and (d / "index.html").exists()), "front-end built", "Run: npm --prefix web ci && npm --prefix web run build")
    for k in ([] if broker == "fake" else [n for n in keys.NAMES if n.startswith(broker) and n != "schwab.token"]):
        say(bool(keys.get(k)), f"{k} is saved", f"The user runs: countersign keys set {k}")
    a = make(broker, live=args.live)
    try:
        auth = a.auth_status()
        if say(auth.ok, f"{a.name} login", auth.detail):
            found = a.accounts()
            say(bool(found), f"{len(found)} account{'' if len(found) == 1 else 's'} readable")
            a.positions(), a.orders()
            say(True, "positions and orders readable")
            q = a.quotes(["SPY"]).get("SPY")
            say(bool(q and q.last), "SPY quote")
            say(bool(a.bars("SPY", "D")), "SPY daily bars")
            on = sum(rules.execution_on(x.id) for x in found)
            print(f"note  execution is on for {on} of {len(found)} accounts" + (". Turn it off while an AI agent can use this machine's terminal" if on else ""))
    except Exception as e:  # noqa: BLE001 - whatever broke is the diagnosis
        say(False, f"{a.name}: {str(e)[:200]}")
    finally:
        a.close()
    print("Nothing was sent." if good else "Not ready. Nothing was sent.")
    return 0 if good else 1


def _halt(args) -> int:
    _demo_home(args)
    from countersign import journal
    from countersign.order import rules
    rules.set_halt(True, " ".join(args.reason) or "countersign halt")
    journal.write("halt", on=True, reason=" ".join(args.reason), by="cli")
    print("Halted. Nothing sends and no agent evaluates until you run `countersign resume`.")
    return 0


def _resume(args) -> int:
    _demo_home(args)
    from countersign import journal
    from countersign.order import rules
    if input("Type RESUME to clear the halt: ").strip() != "RESUME":
        print("Still halted.")
        return 1
    rules.set_halt(False)
    journal.write("halt", on=False, by="cli")
    print("Halt cleared.")
    return 0


def _keys(args) -> int:
    from countersign import keys
    if args.action == "status":
        for k, v in keys.status().items():
            print(f"{k:20} {'set' if v else '-'}")
        return 0
    if args.name not in keys.NAMES or (args.name == "schwab.token" and args.action == "set"):
        print(f"Unknown key. One of: {', '.join(n for n in keys.NAMES if n != 'schwab.token')}")
        return 1
    if args.action == "set":
        keys.put(args.name, getpass.getpass(f"{args.name}: ").strip())
        print("Saved to the OS keychain.")
    else:
        keys.delete(args.name)
        print("Removed from the OS keychain.")
    return 0


def _journal(args) -> int:
    from countersign import journal
    for r in journal.tail(args.n):
        print(json.dumps(r))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="countersign", description="A trading terminal that makes you countersign every order.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("up", help="start the terminal on 127.0.0.1")
    up.add_argument("--demo", action="store_true", help="simulated broker, no keys needed")
    up.add_argument("--broker", choices=["alpaca", "schwab", "fake"])
    up.add_argument("--live", action="store_true", help="Alpaca live instead of paper")
    up.add_argument("--port", type=int, default=8765)
    up.add_argument("--no-open", action="store_true", help="don't open a browser")
    up.add_argument("--window", action="store_true", help="open in its own desktop window (needs the desktop extra)")
    up.set_defaults(fn=_up)
    d = sub.add_parser("doctor", help="check keys, login and data without sending anything or printing anything private")
    d.add_argument("--demo", action="store_true")
    d.add_argument("--broker", choices=["alpaca", "schwab", "fake"])
    d.add_argument("--live", action="store_true")
    d.set_defaults(fn=_doctor)
    h = sub.add_parser("halt", help="stop all sends and agent evaluation until resumed by hand")
    h.add_argument("reason", nargs="*")
    h.add_argument("--demo", action="store_true", help="halt the demo's files")
    h.set_defaults(fn=_halt)
    r = sub.add_parser("resume", help="clear a halt")
    r.add_argument("--demo", action="store_true")
    r.set_defaults(fn=_resume)
    k = sub.add_parser("keys", help="broker and model keys, in the OS keychain")
    k.add_argument("action", choices=["status", "set", "delete"])
    k.add_argument("name", nargs="?")
    k.set_defaults(fn=_keys)
    j = sub.add_parser("journal", help="print the last journal records")
    j.add_argument("-n", type=int, default=50)
    j.set_defaults(fn=_journal)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
