"""Secrets live in the OS keychain. Environment variables are read as a fallback and never written.

Nothing in this module writes a secret to disk, a log or the journal. `status()` reports only
whether each secret is present.
"""
from __future__ import annotations

import os

import keyring
import keyring.errors

SERVICE = "countersign"

# name -> environment variables checked, in order, when the keychain has nothing
NAMES: dict[str, tuple[str, ...]] = {
    "alpaca.key_id": ("APCA_API_KEY_ID", "ALPACA_API_KEY"),
    "alpaca.secret": ("APCA_API_SECRET_KEY", "ALPACA_SECRET_KEY", "ALPACA_API_SECRET"),
    "schwab.app_key": ("SCHWAB_APP_KEY", "SCHWAB_API_KEY"),
    "schwab.app_secret": ("SCHWAB_APP_SECRET", "SCHWAB_API_SECRET"),
    "schwab.token": (),                 # OAuth token JSON: keychain only, never env
    "data.alphavantage": ("ALPHAVANTAGE_API_KEY", "ALPHA_VANTAGE_API_KEY"),
    "model.anthropic": ("ANTHROPIC_API_KEY",),
    "model.openai": ("OPENAI_API_KEY",),
}


def get(name: str) -> str | None:
    if name not in NAMES:
        raise KeyError(name)
    try:
        v = keyring.get_password(SERVICE, name)
    except keyring.errors.KeyringError:
        v = None
    if v:
        return v
    for env in NAMES[name]:
        if os.environ.get(env):
            return os.environ[env]
    return None


def put(name: str, value: str) -> None:
    if name not in NAMES:
        raise KeyError(name)
    keyring.set_password(SERVICE, name, value)


def delete(name: str) -> None:
    try:
        keyring.delete_password(SERVICE, name)
    except keyring.errors.PasswordDeleteError:
        pass


def status() -> dict[str, bool]:
    return {n: bool(get(n)) for n in NAMES}
