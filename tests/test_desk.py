"""What v0.2 adds around the stock order path: pairs, scaled exits, alerts, columns, the review."""
import pytest

from countersign import alerts, journal, portfolio, review
from countersign.broker.alpaca import order_body, parse_order
from countersign.broker.schwab import orders as so
from countersign.order import rules
from countersign.types import Bar, Bracket, Exit, OrderIntent, Position, Quote

ACCT = "fake:DEMO-1"


def _i(**kw):
    return OrderIntent(**(dict(text="t", account=ACCT, symbol="TEST", side="buy", qty=10) | kw))


def _send(client, **body):
    rules.set_execution(ACCT, True)
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY"} | body)
    assert p.status_code == 200 and p.json()["token"], p.text
    return p.json(), client.post("/api/order/send", json={"token": p.json()["token"]}).json()


# ---------------------------------------------------------------- a stop and a target on what you hold
def test_oco_closes_once(client, fake):
    last = fake.quotes(["SPY"])["SPY"].last
    p, r = _send(client, side="sell", qty=40, type="oco", limit=round(last * 1.02, 2), stop=round(last * 0.98, 2), tif="gtc")
    assert any(c["name"] == "closing" for c in p["gate"]["checks"]) and p["loss_at_stop"] == pytest.approx(last * 0.02 * 40, abs=1) and p["stop_distance"] == pytest.approx(2, abs=0.01)
    two = [o for o in fake.orders(ACCT) if o.group == r["order_id"]]
    assert {o.type for o in two} == {"limit", "stop"} and all(o.status == "working" for o in two)
    fake.set_price("SPY", last * 0.97)
    assert {o.type: o.status for o in fake.orders(ACCT) if o.group} == {"limit": "canceled", "stop": "filled"}
    assert not [x for x in fake.positions(ACCT) if x.symbol == "SPY"]


def test_flatten_clears_a_resting_pair_first(client, fake):
    last = fake.quotes(["SPY"])["SPY"].last
    _send(client, side="sell", qty=40, type="oco", limit=round(last * 1.2, 2), stop=round(last * 0.8, 2))
    f = client.post("/api/order/flatten", json={"account": ACCT, "symbol": "SPY"}).json()
    assert client.post("/api/order/send", json={"token": f["token"]}).status_code == 200
    assert not [o for o in fake.orders(ACCT) if o.status == "working"]


@pytest.mark.parametrize("kw", [
    dict(side="sell", type="oco", limit=90, stop=95), dict(side="buy", type="oco", limit=110, stop=95), dict(side="sell", type="oco", limit=110),
    dict(tif="close", type="stop", stop=9), dict(tif="close", bracket=Bracket(stop=1)), dict(scale=(Exit(qty=5, stop=9),)),
    dict(bracket=Bracket(stop=9), scale=(Exit(qty=10, stop=9),)), dict(bracket=Bracket(stop=9), scale=(Exit(qty=1),)),
    dict(type="limit", limit=10, bracket=Bracket(stop=9), scale=(Exit(qty=1, target=8),))])
def test_bad_shapes(kw):
    with pytest.raises(ValueError):
        _i(**kw)


def test_scaled_exits_fill_in_parts(client, fake):
    last = fake.quotes(["MSFT"])["MSFT"].last
    at = lambda k: round(last * k, 2)  # noqa: E731
    p, r = _send(client, symbol="MSFT", side="buy", qty=9, bracket_stop=at(0.95), bracket_target=at(1.10),
                 scale=[{"qty": 3, "stop": at(0.95), "target": at(1.02)}, {"qty": 3, "stop": at(0.95), "target": at(1.05)}])
    assert "No stop attached" not in p["gate"]["cautions"] and "3 with stop" in p["summary"]
    assert len([o for o in fake.orders(ACCT) if o.parent == r["order_id"]]) == 6
    fake.set_price("MSFT", last * 1.03)
    assert next(x for x in fake.positions(ACCT) if x.symbol == "MSFT").qty == 6
    fake.set_price("MSFT", last * 0.94)
    assert not [x for x in fake.positions(ACCT) if x.symbol == "MSFT"]
    assert not [o for o in fake.orders(ACCT) if o.symbol == "MSFT" and o.status == "working"]


def test_payloads_for_the_new_orders():
    oco = _i(side="sell", type="oco", limit=110, stop=95, tif="gtc")
    p = so.build_payload(oco)
    assert p["orderStrategyType"] == "OCO" and [c["orderType"] for c in p["childOrderStrategies"]] == ["LIMIT", "STOP"] and "orderType" not in p
    rows = so.flatten(p | {"orderId": 900020, "childOrderStrategies": [c | {"orderId": 900021 + i, "status": "WORKING"} for i, c in enumerate(p["childOrderStrategies"])]}, "schwab:0000")
    assert [(r.id, r.group, r.parent) for r in rows] == [("900021", "900020", None), ("900022", "900020", None)]
    b = order_body(oco)
    assert b["order_class"] == "oco" and b["type"] == "limit" and b["take_profit"] == {"limit_price": "110.00"} and b["stop_loss"] == {"stop_price": "95.00"}
    assert so.build_payload(_i(tif="close"))["orderType"] == "MARKET_ON_CLOSE"
    assert so.build_payload(_i(tif="close", type="limit", limit=5))["orderType"] == "LIMIT_ON_CLOSE"
    assert order_body(_i(tif="close"))["time_in_force"] == "cls"
    assert parse_order({"id": "a", "symbol": "TEST", "side": "buy", "type": "market", "time_in_force": "cls", "status": "new"}, "x")[0].tif == "close"
    s = so.build_payload(_i(bracket=Bracket(stop=9, target=12), scale=(Exit(qty=4, target=11),)))
    kids = s["childOrderStrategies"]
    assert kids[0]["childOrderStrategies"][0]["orderLegCollection"][0]["quantity"] == 6 and kids[1]["orderLegCollection"][0]["quantity"] == 4


def test_selling_shares_behind_a_short_call_is_flagged(client, fake):
    fake._pos[(ACCT, "SPY")]["qty"] = 100.0
    exp = fake.expirations("SPY")[4]
    call = fake.chain("SPY", exp).rows[-1][1]
    fake._pos[(ACCT, call.symbol)] = {"qty": -1.0, "avg": 1.0, "option": "SPY"}
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "sell", "qty": 50}).json()
    assert any("covering 1 short call" in c for c in p["gate"]["cautions"])


# ---------------------------------------------------------------- alerts, columns, charts
class Market:
    def __init__(self, last, pct=0.0, rows=()):
        self.last, self.pct, self.rows = last, pct, list(rows)

    def quotes(self, symbols):
        return {s: Quote(symbol=s, last=self.last, change_pct=self.pct) for s in symbols}

    def bars(self, *a, **k):
        return self.rows


def _days(closes):
    return [Bar(time=f"2026-12-{i + 1:02d}", open=c, high=c, low=c, close=c, volume=1) for i, c in enumerate(closes)]


def _alert(**kw):
    return [alerts.add(alerts.NewAlert(**({"symbol": "SPY"} | kw)))]


def test_formula_alert_fires_when_it_becomes_true():
    rows = _alert(kind="formula", formula="close > 10", tf="D")
    assert alerts.check(rows, Market(1, rows=_days([11]))) == []        # already true: that's not news
    assert alerts.check(rows, Market(1, rows=_days([9]))) == []
    fired = alerts.check(rows, Market(12, rows=_days([12])))
    assert len(fired) == 1 and "true on D" in alerts.say(fired[0])


def test_line_and_move_alerts():
    d = _days([10, 10, 10, 10])
    assert alerts.line_at([("2026-12-01", 10), ("2026-12-02", 11)], d) == 13
    rows = _alert(kind="line", line=[("2026-12-01", 10), ("2026-12-02", 11)])
    alerts.check(rows, Market(12, rows=d))
    assert "your line at 13.00" in alerts.say(alerts.check(rows, Market(14, rows=d))[0])
    gone = _alert(kind="line", line=[("2020-01-01", 10), ("2020-01-02", 11)])
    assert alerts.check(gone, Market(12, rows=d)) == [] and "older" in gone[0]["error"]
    move = _alert(kind="move", op="below", value=-3)
    alerts.check(move, Market(10, pct=-1))
    assert "below -3% on the day" in alerts.say(alerts.check(move, Market(10, pct=-3.5))[0])


@pytest.mark.parametrize("kw", [dict(kind="price", value=-1), dict(kind="move"), dict(kind="line"), dict(kind="formula", formula="nope"),
                                dict(kind="formula", formula="close", tf="9h")])
def test_bad_alerts(client, kw):
    assert client.post("/api/alerts", json={"symbol": "SPY"} | kw).status_code == 400


def test_rearm_at_a_new_price(client):
    a = client.post("/api/alerts", json={"symbol": "SPY", "kind": "price", "value": 5}).json()
    client.post(f"/api/alerts/{a['id']}/rearm", json={"value": 7})
    assert client.get("/api/alerts").json()[0]["value"] == 7


def test_chart_columns_and_library(client):
    c = client.post("/api/chart", json={"symbol": "SPY", "tf": "10m", "studies": ["sma(close, 5)", "nope"], "profile": True}).json()
    assert len(c["studies"][0]["plots"][0]) == len(c["bars"]) and "Unknown name" in c["studies"][1]["error"] and c["profile"]["rows"]
    assert client.post("/api/chart", json={"symbol": "=SPY/QQQ", "tf": "D"}).json()["bars"]
    assert client.post("/api/chart", json={"symbol": "SPY", "tf": "9h"}).status_code == 400
    assert client.post("/api/chart", json={"symbol": "=SPY.x", "tf": "D"}).status_code == 400
    e = client.post("/api/evaluate", json={"symbols": ["SPY", "QQQ"], "formulas": ["close > 0", "rsi(close, 14)"]}).json()
    assert e["rows"]["SPY"][0] == 1 and 0 < e["rows"]["QQQ"][1] < 100 and not e["errors"]
    assert client.post("/api/evaluate", json={"symbols": ["SPY"], "formulas": ["nope"]}).status_code == 400
    mine = {"studies": [{"name": "Mine", "formula": "close", "pane": "price"}], "columns": []}
    assert client.put("/api/library", json=mine).status_code == 200 and client.get("/api/library").json()["mine"] == mine
    assert client.put("/api/library", json=mine | {"columns": [{"name": "x", "formula": "import os"}]}).status_code == 400
    assert client.get("/api/profile/SPY").json()["peak"] > 0


# ---------------------------------------------------------------- the book and the record
def test_beta():
    r = [((i * 7) % 11 - 5) / 1000 for i in range(120)]

    def walk(k):
        px, out = 100.0, []
        for i, x in enumerate(r):
            px *= 1 + k * x
            out.append(Bar(time=f"2026-{i // 28 + 1:02d}-{i % 28 + 1:02d}", open=px, high=px, low=px, close=px))
        return out
    assert portfolio.beta(walk(2), walk(1)) == pytest.approx(2, rel=1e-6)
    assert portfolio.beta(walk(2)[:30], walk(1)) is None
    v = portfolio.view([Position(account="a", symbol="X", qty=10, avg=90, value=1000, price=100)], {"X": Quote(symbol="X", last=100), "SPY": Quote(symbol="SPY", last=500)},
                       {}, {"X": 2.0}, "SPY")
    assert v["rows"][0]["index_delta"] == 4 and v["rows"][0]["open_pnl"] == 100 and v["total"]["index_delta"] == 4


def _fill(side, qty, price, at, sym="X", **kw):
    return {"event": "fill", "at": f"2026-12-14T{at}:00.000-05:00", "account": "a", "symbol": sym, "side": side, "qty": qty, "price": price,
            "ticket": f"tkt_{at.replace(':', '')}", **kw}


def test_review_pairs_first_in_first_out():
    rows = [_fill("buy", 10, 100, "10:00"), _fill("buy", 10, 110, "10:30"), _fill("sell", 15, 120, "11:00"), _fill("sell_short", 5, 50, "12:00", "Y"),
            _fill("buy_to_cover", 5, 60, "12:05", "Y"), _fill("sell", 99, 1, "13:00", "Z"),
            _fill("sell_to_open", 1, 2, "14:00", "X270115P00100000", mult=100, underlying="X"), _fill("buy_to_close", 1, 0.5, "15:00", "X270115P00100000", mult=100, underlying="X"),
            {"event": "note", "at": "x", "ticket": "tkt_1000", "text": "early", "tags": ["breakout"]}]
    out = review.review(rows)
    assert [(t["symbol"][:1], t["qty"], t["pnl"]) for t in reversed(out["trips"])] == [("X", 10, 200), ("X", 5, 50), ("Y", 5, -50), ("X", 1, 150)]
    s = out["stats"]
    assert s["trades"] == 4 and s["pnl"] == 350 and s["win_rate"] == 75 and s["profit_factor"] == 8 and s["expectancy"] == 87.5 and s["max_drawdown"] == 50
    assert out["orphans"] == 1 and out["by"]["symbol"][0]["name"] == "X" and out["by"]["tag"][0]["name"] == "breakout"


def test_notes_need_a_real_ticket(client):
    assert client.post("/api/review/note", json={"ticket": "../x", "text": "a"}).status_code == 422
    assert client.post("/api/review/note", json={"ticket": "tkt_0123456789", "tags": [" Late "]}).json()["tags"] == ["late"]


def test_the_board_survives_a_restart(client):
    journal.write("alert", alert="a", symbol="SPY", text="SPY above 5")
    journal.write("intent", ticket="t", text="not for the board")
    for leg in "ab":
        journal.write("fill", order_id="1", symbol=leg, text="Filled: a spread")
    assert [n["text"] for n in client.get("/api/notices").json()] == ["Filled: a spread", "SPY above 5"]
