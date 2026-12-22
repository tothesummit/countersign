"""rules.yaml: the user's own limits, as data. Read on every check, so an edit takes effect at once.

Any account the file does not name gets DEFAULT_ACCOUNT, whose execution switch is off.
"""
from __future__ import annotations

import threading
from typing import Any

import yaml

from countersign import paths

DEFAULT_ACCOUNT: dict[str, Any] = {
    "execution": False,                 # off until the user turns it on, per account
    "max_order_pct_of_account": 10,     # one order's value as a share of the account
    "max_orders_per_day": 10,
    "allow": [],                        # empty: any symbol
    "deny": [],
}
DEFAULT_GLOBAL: dict[str, Any] = {"halt": False, "halt_reason": "", "max_orders_per_day": 50}

TEMPLATE = """\
# Countersign rules. You own this file; Countersign reads it before every order.
# An account not listed here gets the defaults below, with execution OFF.
global:
  halt: false               # `countersign halt` sets this; only you clear it
  max_orders_per_day: 50    # across every account
defaults:
  execution: false
  max_order_pct_of_account: 10
  max_orders_per_day: 10
  allow: []                 # e.g. [SPY, QQQ]; empty allows any symbol
  deny: []
accounts: {}
"""

_lock = threading.Lock()


def load() -> dict:
    f = paths.rules_file()
    if not f.exists():
        f.write_text(TEMPLATE)
    doc = yaml.safe_load(f.read_text()) or {}
    return {"global": {**DEFAULT_GLOBAL, **(doc.get("global") or {})},
            "defaults": {**DEFAULT_ACCOUNT, **(doc.get("defaults") or {})},
            "accounts": doc.get("accounts") or {}}


def for_account(rules: dict, account: str) -> dict:
    return {**rules["defaults"], **(rules["accounts"].get(account) or {})}


def _save(doc: dict) -> None:
    f = paths.rules_file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text("# Countersign rules. You own this file; Countersign reads it before every order.\n"
                   + yaml.safe_dump(doc, sort_keys=False))
    tmp.replace(f)


def set_execution(account: str, on: bool) -> dict:
    with _lock:
        doc = load()
        doc["accounts"].setdefault(account, {})["execution"] = bool(on)
        _save(doc)
        return doc


def set_halt(on: bool, reason: str = "") -> dict:
    with _lock:
        doc = load()
        doc["global"]["halt"] = bool(on)
        doc["global"]["halt_reason"] = reason if on else ""
        _save(doc)
        return doc


def halted() -> bool:
    return bool(load()["global"]["halt"])


def execution_on(account: str) -> bool:
    return bool(for_account(load(), account)["execution"])
