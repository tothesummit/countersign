import datetime as dt
import json

import pytest

from countersign import grammar, journal
from countersign.agents import runner
from countersign.model.compile import ModelSettings, compile_text
from countersign.order import rules
from countersign.types import Bar, Position

ACCTS = [{"id": "fake:DEMO-1", "label": "Demo individual"}]
NOW = dt.datetime(2026, 12, 16, 15, 0, tzinfo=dt.timezone.utc)


def _spec(**kw):
    base = {"id": "spy-50", "name": "SPY 50-day", "prompt": "alert me if SPY closes below its 50-day",
            "trigger": {"type": "price", "symbol": "SPY", "op": "drops_below", "value": 500},
            "action": {"alert_only": True}}
    return base | kw


def test_grammar_rejects_armed_and_unknown_fields():
    assert grammar.validate(_spec(state="armed"))[1]
    assert grammar.validate(_spec(trigger={"type": "screen", "screen": "anything"}))[1]
    assert grammar.validate(_spec(extra=1))[1]


def test_ticket_needs_a_notional_cap():
    t = {"alert_only": False, "ticket": {"account": "a", "symbol": "SPY", "side": "buy",
                                         "quantity": {"kind": "shares", "value": 1}}}
    assert grammar.validate(_spec(action=t))[1]
    assert not grammar.validate(_spec(action=t, caps={"max_notional_per_fire": 1000}))[1]


def test_compile_gives_the_model_one_retry_with_the_errors():
    calls = []
    good = {"kind": "agent", "spec": _spec(), "assumptions": ["simple MA"], "questions": []}
    bad = {"kind": "agent", "spec": _spec(trigger={"type": "price", "symbol": "SPY", "op": "sideways", "value": 1})}

    def call(prompt):
        calls.append(prompt)
        return json.dumps(bad if len(calls) == 1 else good)
    out = compile_text("alert me if SPY drops below 500", ACCTS, call=call)
    assert len(calls) == 2 and "failed validation" in calls[1]
    assert not out["errors"] and out["description"].startswith("When SPY drops below 500")


def test_compile_forces_paused():
    out = compile_text("x", ACCTS, call=lambda p: json.dumps({"kind": "agent", "spec": _spec(state="preview")}))
    assert out["spec"]["state"] == "paused"


@pytest.mark.parametrize("text,kind", [
    ("Alert me if SPY closes below its 50-day", "ma_close"),
    ("tell me if NVDA rises above 140", "price"),
    ("let me know if AAPL drops 5% from what I paid, don't sell", "pct_move"),
    ("every monday at 10am buy $200 of VTI", "schedule"),
])
def test_the_reader_compiles_the_examples(text, kind):
    out = compile_text(text, ACCTS, ModelSettings(provider="stub"))
    assert not out["errors"], out
    assert out["spec"]["trigger"]["type"] == kind and out["spec"]["state"] == "paused"


def test_the_reader_compiles_an_order():
    out = compile_text("buy 10 AAPL limit 190 stop 180", ACCTS, ModelSettings(provider="stub"))
    assert out["kind"] == "order" and out["order"]["limit"] == 190 and out["order"]["bracket_stop"] == 180


class Market:
    def __init__(self, last=510.0, closes=None):
        self.last, self.closes = last, closes or []

    def quotes(self, syms):
        from countersign.types import Quote
        return {s: Quote(symbol=s, last=self.last, bid=self.last - 0.01, ask=self.last + 0.01, prev_close=500) for s in syms}

    def bars(self, sym, tf, days=None):
        start = dt.date(2026, 9, 1)
        return [Bar(time=(start + dt.timedelta(days=i)).isoformat(), open=c, high=c, low=c, close=c)
                for i, c in enumerate(self.closes)]

    held: tuple = ()

    def positions(self, account=None):
        return [p for p in self.held if account in (None, p.account)]

    def accounts(self):
        from countersign.types import Account
        return [Account(id="fake:DEMO-1", label="Demo", value=100_000, cash=100_000, buying_power=100_000)]


def step(*args):
    """The first record of one evaluation, or None."""
    return next(iter(runner.step(*args)), None)


def _row(spec):
    return {"spec": spec, "runtime": {"fires": [], "log": []}}


def test_price_trigger_is_edge_detected_and_capped():
    row = _row(_spec(mode="whenever", caps={"max_fires_per_day": 1}))
    m = Market(last=490)
    assert step(row, m, NOW) is None                  # first reading only arms
    m.last = 510
    assert step(row, m, NOW) is None
    m.last = 495
    assert step(row, m, NOW)["result"] == "alert"
    m.last = 510
    step(row, m, NOW)
    m.last = 495
    assert step(row, m, NOW)["result"] == "capped"


def test_the_daily_cap_counts_new_york_days():
    """01:00 UTC is still the evening before in New York: the same trading day as that afternoon."""
    row, m = _row(_spec(mode="whenever", caps={"max_fires_per_day": 1})), Market(last=510)
    late = dt.datetime(2026, 12, 17, 1, 0, tzinfo=dt.timezone.utc)
    step(row, m, NOW)
    m.last = 490
    assert step(row, m, NOW)["result"] == "alert"
    for now, want in ((late, "capped"), (late + dt.timedelta(hours=6), "alert"), (late + dt.timedelta(hours=6), "capped")):
        m.last = 510
        step(row, m, now)
        m.last = 490
        assert step(row, m, now)["result"] == want


def test_once_fires_once():
    row = _row(_spec())
    m = Market(last=510)
    step(row, m, NOW)
    m.last = 490
    assert step(row, m, NOW)["result"] == "alert"
    m.last, _ = 510, step(row, m, NOW)
    m.last = 490
    assert step(row, m, NOW) is None


def test_ma_close_fires_on_the_crossing_close():
    closes = [100.0 + i * 0.1 for i in range(60)] + [90.0]
    row = _row(_spec(trigger={"type": "ma_close", "symbol": "SPY", "ma": "sma", "length": 50, "op": "closes_below"}))
    assert step(row, Market(closes=closes[:-1]), NOW) is None  # the first reading only arms
    later = NOW + dt.timedelta(days=1)
    assert step(row, Market(closes=closes), later)["result"] == "alert"
    assert step(row, Market(closes=closes), later + dt.timedelta(days=1)) is None      # the same close never fires twice


def test_ticket_agent_journals_would_send_and_never_routes():
    spec = _spec(action={"alert_only": False, "ticket": {"account": "fake:DEMO-1", "symbol": "SPY", "side": "buy",
                                                          "quantity": {"kind": "notional", "value": 1000}}},
                 caps={"max_fires_per_day": 1, "max_notional_per_fire": 1000})
    row = _row(spec)
    m = Market(last=510)
    step(row, m, NOW)
    m.last = 495
    rec = step(row, m, NOW)
    assert rec["result"] == "would_send" and rec["summary"].startswith("Buy 2 SPY")
    assert [r["event"] for r in journal.tail()] == ["agent_preview"]
    assert not any(r["event"] in ("approved", "sent") for r in journal.tail())


def test_runner_never_changes_state_and_halt_stops_it():
    spec = grammar.validate(_spec())[0]
    runner.save(spec)
    runner.set_state("spy-50", "preview")
    r = runner.Runner(Market(last=510), notify=lambda n: None)
    r.tick(NOW)
    assert runner.list_agents()[0]["spec"]["state"] == "preview"
    assert runner.list_agents()[0]["runtime"]["last_check"]
    rules.set_halt(True)
    before = runner.list_agents()[0]["runtime"]["last_check"]
    r.tick(NOW + dt.timedelta(minutes=1))
    assert runner.list_agents()[0]["runtime"]["last_check"] == before


def test_saved_agents_start_paused_and_cannot_arm(client):
    out = client.post("/api/compile", json={"text": "alert me if SPY closes below its 50-day"}).json()
    saved = client.post("/api/agents", json=out["spec"] | {"state": "preview"}).json()
    assert saved["spec"]["state"] == "paused"
    assert client.post(f"/api/agents/{saved['spec']['id']}/state", json={"state": "armed"}).status_code == 400
    assert client.post(f"/api/agents/{saved['spec']['id']}/state", json={"state": "preview"}).status_code == 200


def test_a_monthly_schedule_fires_once_on_the_day_or_the_monday_after():
    t = grammar.ScheduleTrigger(type="schedule", month_day=1, time="10:00")
    fires = [d for i in range(365) if runner.scheduled(t, d := dt.date(2026, 1, 1) + dt.timedelta(days=i))]
    assert len(fires) == 12 and all(d.weekday() < 5 for d in fires)
    assert dt.date(2026, 8, 3) in fires and dt.date(2026, 8, 1) not in fires          # the 1st was a Saturday
    assert grammar.validate(_spec(trigger={"type": "schedule", "time": "10:00"}))[1]
    assert grammar.validate(_spec(trigger={"type": "schedule", "time": "10:00", "days": ["mon"], "month_day": 1}))[1]


def _ticket(side, kind, value, **caps):
    return {"action": {"alert_only": False, "ticket": {"account": "fake:DEMO-1", "symbol": "SPY", "side": side,
                                                       "quantity": {"kind": kind, "value": value}}}, "caps": caps}


def test_percent_sizes_are_worked_out_when_it_fires():
    m = Market(last=100)
    m.held = (Position(account="fake:DEMO-1", symbol="SPY", qty=300, avg=90), Position(account="other", symbol="SPY", qty=999, avg=90))
    ask = lambda spec: runner.would_send(grammar.validate(_spec(**spec))[0], m, NOW)  # noqa: E731
    assert ask(_ticket("sell", "percent_of_position", 100 / 3))["intent"]["qty"] == 100        # this account's shares only
    assert ask(_ticket("buy", "percent_of_account", 5, max_notional_per_fire=10_000))["intent"]["qty"] == 49
    assert "cap" in ask(_ticket("buy", "percent_of_account", 5, max_notional_per_fire=1_000))["why"]
    assert "holds 300" in ask(_ticket("sell", "shares", 301))["why"]
    m.held = ()
    assert "holds 0" in ask(_ticket("sell", "percent_of_position", 50))["why"]


def test_everything_held_is_watched_one_by_one_on_the_close():
    spec = _spec(trigger={"type": "pct_move", "symbol": "*", "basis": "cost_basis", "op": "drops_below", "pct": -8, "on_close": True},
                 caps={"max_fires_per_day": 20})
    assert grammar.validate(spec | _ticket("sell", "shares", 1))[1]                   # it can only alert
    m = Market(closes=[100, 91])
    m.held = (Position(account="a", symbol="AAPL", qty=10, avg=100), Position(account="a", symbol="MSFT", qty=10, avg=90),
              Position(account="b", symbol="AAPL", qty=30, avg=98), Position(account="a", symbol="SHRT", qty=-5, avg=1))
    row = _row(spec)
    assert runner.step(row, m, NOW) == []                                             # AAPL is 7.6% under its average cost
    m.closes = [100, 91, 85]
    later = NOW + dt.timedelta(days=1)
    assert [r["symbol"] for r in runner.step(row, m, later)] == ["AAPL"]
    m.closes = [100, 91, 85, 80]
    assert [r["symbol"] for r in runner.step(row, m, later + dt.timedelta(days=1))] == ["MSFT"]      # AAPL has had its one alert


def test_a_close_trigger_ignores_intraday_prices_and_looks_rarely():
    row, m = _row(_spec(trigger={"type": "price", "symbol": "SPY", "op": "drops_below", "value": 500, "on_close": True})), Market(last=400, closes=[510, 505])
    looks = []
    m.bars = lambda *a, real=m.bars: looks.append(a) or real(*a)
    for i in range(4):
        assert step(row, m, NOW + dt.timedelta(seconds=15 * i)) is None
    assert len(looks) == 1
    m.closes = [510, 505, 499]
    assert step(row, m, NOW + dt.timedelta(days=1))["result"] == "alert"
