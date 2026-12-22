"""Model zone: English → a draft agent spec or a draft order, with the user's own model key.

This package can be wrong and is never trusted. It returns proposals only: it has no broker
import (a test fails the build if it gains one), it sees only the text the user typed plus the
names of their accounts, and nothing it returns routes until the user previews and approves it.

Transports: Anthropic, any OpenAI-compatible endpoint (OpenAI, Ollama, LM Studio, vLLM), or
the built-in reader (reader.py), which needs no model and asks when a phrase is beyond it.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from countersign import grammar, keys
from countersign.model import reader

TIMEOUT = 60
Provider = Literal["anthropic", "openai", "local", "stub"]
DEFAULT_MODEL = {"anthropic": "claude-sonnet-5-5", "openai": "gpt-4o-mini", "local": "llama3.1", "stub": "stub"}
DEFAULT_BASE = {"openai": "https://api.openai.com/v1", "local": "http://127.0.0.1:11434/v1"}


class CompileError(RuntimeError):
    pass


class ModelSettings(BaseModel):
    provider: Provider | None = None    # None: Anthropic if a key is set, then OpenAI, else the built-in reader
    model: str | None = None
    base_url: str | None = None

    def resolved(self) -> tuple[Provider, str, str | None]:
        p = self.provider
        if p is None:
            p = "anthropic" if keys.get("model.anthropic") else "openai" if keys.get("model.openai") else "stub"
        return p, self.model or os.environ.get("COUNTERSIGN_MODEL") or DEFAULT_MODEL[p], self.base_url or DEFAULT_BASE.get(p)


class OrderDraft(BaseModel):
    """A one-off order as the model read it. The front-end fills the ticket with it; the user previews."""
    model_config = ConfigDict(extra="forbid")
    account: str | None = None
    symbol: str = Field(pattern=grammar.SYMBOL)
    side: Literal["buy", "sell", "sell_short", "buy_to_cover"]
    qty: int | None = Field(None, gt=0)
    notional: float | None = Field(None, gt=0)
    percent_of_position: float | None = Field(None, gt=0, le=100)   # code turns these two into shares
    percent_of_account: float | None = Field(None, gt=0, le=100)
    type: Literal["market", "limit", "stop", "stop_limit"] = "market"
    limit: float | None = Field(None, gt=0)
    stop: float | None = Field(None, gt=0)
    tif: Literal["day", "gtc"] = "day"
    bracket_stop: float | None = Field(None, gt=0)
    bracket_target: float | None = Field(None, gt=0)


RULES = """You compile a trader's plain-English instruction into JSON for Countersign, a trading
terminal. You produce a PROPOSAL only: the user reviews it, their own rules check it, and they approve
it by hand. Output ONLY one JSON object, no prose, no code fences:
{"kind": "agent" | "order", "spec": {...} | null, "order": {...} | null, "assumptions": ["..."], "questions": ["..."]}

- A standing instruction ("if", "when", "whenever", "alert me", "every Monday") is kind "agent": fill "spec"
  using the AGENT GRAMMAR. A plain order to act now ("buy 10 AAPL limit 190") is kind "order": fill "order".
- Exact or ask. If the grammar can't say exactly what the user said (another schedule, two conditions,
  options, crypto, "this week", a stop on an agent's order), don't draft the nearest thing: leave spec and
  order null and say in "questions" what you can't express. Never drop a word that changes the meaning.
- The first line is the instruction. Later lines are the user's answers to your earlier questions.
- "closes below/above" a price or percent → on_close true. "Anything I own" → symbol "*".
- prompt = the user's words verbatim. id = a short kebab slug. name = 2 to 5 words. state = "paused".
- "alert me / tell me / let me know / don't sell" → action {"alert_only": true}.
- Never invent a number the user didn't give. If a needed value is missing, put a question in
  "questions" and leave the field out. If an account is not named and there is more than one, ask.
- "50-day" means a 50-session simple moving average unless the user says exponential. Say so in assumptions.
- A buy needs caps.max_notional_per_fire: if the user gave none, use the ticket's own notional and list it
  in assumptions. Sized any other way, ask for the most it may spend each time.
- Every default you choose goes in "assumptions".

ORDER fields: account?, symbol, side (buy|sell|sell_short|buy_to_cover), and one of qty,
notional (dollars), percent_of_position (a sell or cover: 50 is half), percent_of_account (a buy);
type (market|limit|stop|stop_limit), limit?, stop?, tif (day|gtc), bracket_stop?, bracket_target?
On a buy or a short, "stop 180" is bracket_stop. On a sell or a cover it is type "stop", stop 180.

EXAMPLE. "sell half my XYZ in the IRA if it closes below the 50-day", with an account brokerx:2 (My IRA):
{"kind": "agent", "order": null, "questions": [], "assumptions": ["50-day: the simple moving average"],
 "spec": {"id": "sell-half-xyz", "name": "Sell half XYZ", "prompt": "...", "mode": "once", "state": "paused",
  "trigger": {"type": "ma_close", "symbol": "XYZ", "ma": "sma", "length": 50, "op": "closes_below"},
  "action": {"alert_only": false, "ticket": {"account": "brokerx:2", "symbol": "XYZ", "side": "sell",
   "quantity": {"kind": "percent_of_position", "value": 50}, "order_type": "market", "tif": "day"}},
  "caps": {"max_fires_per_day": 1}}}
"""


def system_prompt(accounts: list[dict]) -> str:
    names = ", ".join(f"{a['id']} ({a['label']})" for a in accounts) or "none"
    return f"{RULES}\nACCOUNTS (use the id): {names}\n\nAGENT GRAMMAR:\n{grammar.__doc__}"


def _anthropic(model: str, system: str, user: str) -> str:
    key = keys.get("model.anthropic")
    if not key:
        raise CompileError("No Anthropic key. Add one under Keys, or pick another model.")
    r = httpx.post("https://api.anthropic.com/v1/messages", timeout=TIMEOUT,
                   headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                   json={"model": model, "max_tokens": 2000, "system": system,
                         "messages": [{"role": "user", "content": user}]})
    if r.status_code != 200:
        raise CompileError(f"Anthropic answered {r.status_code}: {r.text[:200]}")
    return "".join(b.get("text", "") for b in r.json().get("content", []))


def _openai(model: str, base: str, system: str, user: str, key: str | None) -> str:
    headers = {"content-type": "application/json"}
    if key:
        headers["authorization"] = f"Bearer {key}"
    r = httpx.post(f"{base.rstrip('/')}/chat/completions", timeout=TIMEOUT, headers=headers,
                   json={"model": model, "temperature": 0,
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    if r.status_code != 200:
        raise CompileError(f"{base} answered {r.status_code}: {r.text[:200]}")
    return r.json()["choices"][0]["message"]["content"]


def transport(settings: ModelSettings, accounts: list[dict]) -> tuple[Callable[[str], str], str]:
    p, model, base = settings.resolved()
    system = system_prompt(accounts)
    if p == "anthropic":
        return (lambda u: _anthropic(model, system, u)), f"anthropic:{model}"
    if p == "openai":
        return (lambda u: _openai(model, base or DEFAULT_BASE["openai"], system, u, keys.get("model.openai"))), f"openai:{model}"
    if p == "local":
        return (lambda u: _openai(model, base or DEFAULT_BASE["local"], system, u, None)), f"local:{model}"
    return (lambda u: json.dumps(reader.read(u, accounts))), "stub"


def _parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise CompileError(f"no JSON object in the reply: {text[:200]}")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise CompileError(f"the reply wasn't valid JSON ({e})") from None


def _check(doc: dict, text: str, accounts: list[dict]) -> tuple[dict | None, list[str]]:
    """The draft, validated against the grammar and the user's real accounts."""
    ids = {a["id"] for a in accounts}
    unknown = lambda a: [f"account: {a} isn't one of the user's accounts"] if a and a not in ids else []  # noqa: E731
    if doc.get("kind") == "order":
        try:
            o = OrderDraft.model_validate(doc.get("order") or {})
        except ValidationError as e:
            return None, [f"order.{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
        if sum(x is not None for x in (o.qty, o.notional, o.percent_of_position, o.percent_of_account)) != 1:
            return o.model_dump(), ["order: give exactly one of qty, notional, percent_of_position, percent_of_account"]
        return o.model_dump(), unknown(o.account)
    spec, errs = grammar.validate({**(doc.get("spec") or {}), "prompt": text, "state": "paused"})
    if spec:
        errs = unknown(getattr(spec.trigger, "account", None)) + unknown(spec.action.ticket and spec.action.ticket.account)
    return (spec.model_dump() if spec else doc.get("spec")), errs


def compile_text(text: str, accounts: list[dict], settings: ModelSettings | None = None,
                 call: Callable[[str], str] | None = None) -> dict:
    """{kind, spec|order, errors, assumptions, questions, description, model}. One retry with the errors.
    While a question is open there is no draft: nothing half-understood can be saved or filled in."""
    if call is None:
        call, used = transport(settings or ModelSettings(), accounts)
    else:
        used = "test"
    doc = _parse(call(text))
    out, errs = (None, []) if doc.get("questions") else _check(doc, text, accounts)
    if errs:
        doc = _parse(call(f"{text}\n\nYour last output:\n{json.dumps(doc)}\nfailed validation:\n- "
                          + "\n- ".join(errs) + "\nFix it and output the whole JSON object again."))
        out, errs = (None, []) if doc.get("questions") else _check(doc, text, accounts)
    kind = "order" if doc.get("kind") == "order" else "agent"
    desc = None
    if kind == "agent" and not errs and out:
        spec, _ = grammar.validate(out)
        desc = grammar.describe(spec) if spec else None
    return {"kind": kind, "spec": out if kind == "agent" else None, "order": out if kind == "order" else None,
            "errors": errs, "assumptions": list(doc.get("assumptions") or []),
            "questions": list(doc.get("questions") or []), "description": desc, "model": used}
