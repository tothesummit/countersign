"""The release invariants, as tests. A failure here is a security bug (SECURITY.md)."""
import ast
import subprocess
import sys
from pathlib import Path

import pytest

from countersign.order import approve, rules
from countersign.order.approve import ApprovedTicket, Pending
from countersign.types import OrderIntent

PKG = Path(__file__).resolve().parents[1] / "countersign"


def _modules() -> dict[str, Path]:
    out = {}
    for f in PKG.rglob("*.py"):
        parts = f.relative_to(PKG.parent).with_suffix("").parts
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        out[name] = f
    return out


def _imports(name: str, f: Path) -> set[str]:
    """Every countersign module this file imports, by any spelling, at any depth in the file."""
    found = set()
    pkg = name if f.name == "__init__.py" else name.rpartition(".")[0]
    for node in ast.walk(ast.parse(f.read_text())):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                up = pkg.split(".")
                base = ".".join(up[: len(up) - node.level + 1] + ([base] if base else []))
            found.add(base)
            found |= {f"{base}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("__import__", "import_module"):
            found |= {a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    return {m for m in found if m.startswith("countersign")}


def test_approved_ticket_has_one_constructor_call_site():
    calls = []
    for name, f in _modules().items():
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.Call):
                fn = node.func
                called = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
                if called == "ApprovedTicket":
                    calls.append(f"{name}:{node.lineno}")
    assert len(calls) == 1, calls
    assert calls[0].startswith("countersign.order.approve:")


def test_approved_ticket_refuses_direct_construction():
    intent = OrderIntent(text="buy 1 SPY", account="a", symbol="SPY", side="buy", qty=1)
    with pytest.raises(TypeError):
        ApprovedTicket(ticket_id="t", kind="new", account="a", intent=intent, approved_at=0, token_hash="x")


def test_model_zone_never_reaches_the_broker():
    """Transitively: nothing countersign.model imports may import a broker or the approval step."""
    mods = _modules()
    forbidden = ("countersign.broker", "countersign.order.approve", "countersign.order.route", "countersign.api")
    seen, todo = set(), [m for m in mods if m.startswith("countersign.model")]
    assert todo, "no model package found"
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        assert not m.startswith(forbidden), f"the model zone reaches {m}"
        for dep in _imports(m, mods[m]):
            while dep and dep not in mods:
                dep = dep.rpartition(".")[0]
            if dep:
                todo.append(dep)


def test_model_zone_import_loads_no_broker_at_runtime():
    code = ("import sys, countersign.model.compile; "
            "bad=[m for m in sys.modules if m.startswith(('countersign.broker','countersign.order.approve','schwab'))]; "
            "print(','.join(bad)); sys.exit(1 if bad else 0)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _pending(**kw) -> Pending:
    intent = OrderIntent(text="buy 1 SPY", account="a", symbol="SPY", side="buy", qty=1)
    return Pending(ticket_id="t1", kind="new", account="a", intent=intent, summary="", at=0, **kw)


def test_token_is_single_use():
    tok = approve.hold(_pending())
    assert approve.redeem(tok).intent.symbol == "SPY"
    with pytest.raises(approve.TokenExpired):
        approve.redeem(tok)


def test_token_expires():
    tok = approve.hold(_pending(), now=1000.0)
    with pytest.raises(approve.TokenExpired):
        approve.redeem(tok, now=1000.0 + approve.TOKEN_S + 0.1)


def test_token_is_dropped_when_the_preview_is_replaced():
    first = approve.hold(_pending())
    second = approve.hold(_pending())
    with pytest.raises(approve.TokenExpired):
        approve.redeem(first)
    assert approve.redeem(second)


def test_unknown_token_is_refused():
    with pytest.raises(approve.TokenExpired):
        approve.redeem("not-a-token")


def test_execution_is_off_by_default():
    doc = rules.load()
    assert doc["defaults"]["execution"] is False
    assert rules.execution_on("alpaca:paper") is False
    assert rules.execution_on("schwab:0000") is False


def test_send_is_refused_until_execution_is_turned_on(client):
    p = client.post("/api/order/preview", json={"account": "fake:DEMO-1", "symbol": "SPY", "side": "buy", "qty": 1}).json()
    assert p["token"] and p["execution"] is False
    r = client.post("/api/order/send", json={"token": p["token"]})
    assert r.status_code == 423


def test_turning_execution_on_needs_the_typed_account_name(client):
    r = client.post("/api/execution", json={"account": "fake:DEMO-1", "on": True, "confirm": "yes"})
    assert r.status_code == 400
    assert rules.execution_on("fake:DEMO-1") is False


def test_intent_source_is_only_user():
    with pytest.raises(ValueError):
        OrderIntent(text="x", source="content", account="a", symbol="SPY", side="buy", qty=1)


@pytest.mark.parametrize("adapter", ["fake", "alpaca", "schwab"])
def test_adapters_place_only_approved_tickets(adapter, fake):
    from countersign.broker.alpaca import AlpacaAdapter
    from countersign.broker.schwab import SchwabAdapter
    a = {"fake": fake, "alpaca": AlpacaAdapter(client=object()), "schwab": SchwabAdapter(client=object())}[adapter]
    intent = OrderIntent(text="buy 1 SPY", account="fake:DEMO-1", symbol="SPY", side="buy", qty=1)
    for method in (a.place, a.replace):
        with pytest.raises(TypeError):
            method(intent)


def test_journal_refuses_credential_fields():
    from countersign import journal
    with pytest.raises(ValueError):
        journal.write("x", api_key="nope")
