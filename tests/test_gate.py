import datetime as dt

from countersign.order import gate, rules
from countersign.types import Account, Bracket, OrderIntent, Position, Quote

ACCT = Account(id="x:1", label="One", value=10_000, cash=10_000, buying_power=10_000)
Q = Quote(symbol="SPY", last=100, bid=99.99, ask=100.01)
OPEN = dt.datetime(2026, 12, 16, 11, 0, tzinfo=gate.ET)


def _i(**kw):
    base = dict(text="t", account="x:1", symbol="SPY", side="buy", qty=5)
    return OrderIntent(**(base | kw))


def test_pure_and_passing():
    r1 = gate.check(_i(), rules.load(), ACCT, [], Q, 0, 0, OPEN)
    r2 = gate.check(_i(), rules.load(), ACCT, [], Q, 0, 0, OPEN)
    assert r1 == r2 and r1.passed


def test_size_cap():
    r = gate.check(_i(qty=20), rules.load(), ACCT, [], Q, 0, 0, OPEN)    # 20% of the account, cap 10%
    assert not r.passed and "cap 10%" in next(c.detail for c in r.checks if c.name == "size")


def test_allow_and_deny_lists():
    doc = rules.load()
    doc["accounts"]["x:1"] = {"deny": ["SPY"]}
    assert not gate.check(_i(), doc, ACCT, [], Q, 0, 0, OPEN).passed
    doc["accounts"]["x:1"] = {"allow": ["QQQ"]}
    assert not gate.check(_i(), doc, ACCT, [], Q, 0, 0, OPEN).passed


def test_orders_per_day_and_halt():
    assert not gate.check(_i(), rules.load(), ACCT, [], Q, 10, 10, OPEN).passed
    doc = rules.load()
    doc["global"]["halt"] = True
    assert not gate.check(_i(), doc, ACCT, [], Q, 0, 0, OPEN).passed


def test_unknown_account_fails():
    assert not gate.check(_i(), rules.load(), None, [], Q, 0, 0, OPEN).passed


def test_cautions():
    c = gate.cautions(_i(type="limit", limit=110), Q, [], OPEN)
    assert any("above the ask" in x for x in c) and "No stop attached" in c
    c = gate.cautions(_i(side="sell", qty=10), Q, [Position(account="x:1", symbol="SPY", qty=3)], OPEN)
    assert "You hold 3 SPY in this account" in c
    c = gate.cautions(_i(bracket=Bracket(stop=101)), Q, [], OPEN)
    assert any("already through the price" in x for x in c)
    sat = dt.datetime(2026, 12, 19, 11, 0, tzinfo=gate.ET)
    assert any("market is closed" in x for x in gate.cautions(_i(), Q, [], sat))


def test_intent_validation():
    import pytest
    with pytest.raises(ValueError):
        _i(type="stop")
    with pytest.raises(ValueError):
        _i(type="limit", limit=100, bracket=Bracket(stop=101))
    with pytest.raises(ValueError):
        _i(side="sell", bracket=Bracket(stop=90))
    with pytest.raises(ValueError):
        _i(type="market", session="extended")


def test_closing_orders_skip_the_caps():
    held = [Position(account="x:1", symbol="SPY", qty=500)]
    doc = rules.load()
    doc["accounts"]["x:1"] = {"deny": ["SPY"]}
    r = gate.check(_i(side="sell", qty=500), doc, ACCT, held, Q, 99, 99, OPEN)
    assert r.passed and r.checks[-1].name == "closing"
    doc["global"]["halt"] = True
    assert not gate.check(_i(side="sell", qty=500), doc, ACCT, held, Q, 0, 0, OPEN).passed
    assert not gate.check(_i(side="sell", qty=501), rules.load(), ACCT, held, Q, 0, 0, OPEN).passed


def test_a_side_does_only_what_it_says():
    long, short = [Position(account="x:1", symbol="SPY", qty=3)], [Position(account="x:1", symbol="SPY", qty=-3)]
    for side, qty, held, ok in (("sell", 3, long, True), ("sell", 4, long, False), ("sell", 1, [], False), ("sell", 1, short, False),
                                ("buy_to_cover", 3, short, True), ("buy_to_cover", 4, short, False), ("buy", 1, short, False),
                                ("sell_short", 1, long, False), ("sell_short", 1, [], True), ("buy", 1, long, True)):
        assert gate.check(_i(side=side, qty=qty), rules.load(), ACCT, held, Q, 0, 0, OPEN).passed is ok, (side, qty)
    # Moving a bracket's exit before its entry fills sells nothing new
    assert gate.check(_i(side="sell", qty=4), rules.load(), ACCT, [], Q, 0, 0, OPEN, replacing=True).passed
