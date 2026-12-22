"""Options: arithmetic, the gate, the order path on the simulator, and each broker's payloads."""
import datetime as dt
import json
from zoneinfo import ZoneInfo

import httpx
import pytest

from countersign import journal, options
from countersign.broker.alpaca import AlpacaAdapter, order_body, parse_order
from countersign.broker.schwab import SchwabAdapter
from countersign.broker.schwab import orders as so
from countersign.order import gate, rules
from countersign.types import Account, Leg, OptionIntent, OptionQuote, Position

ACCT = "fake:DEMO-1"
ET = ZoneInfo("America/New_York")
NOW = dt.datetime(2026, 12, 14, 11, 0, tzinfo=ET)
JAN, FEB = "270115", "270219"


def s(right, strike, exp=JAN):
    return f"TEST{exp}{right}{int(strike * 1000):08d}"


def legs(*xs):
    """('b', 'C', 100) buys to open; 's' sells to open; 'bc' / 'sc' close."""
    act = {"b": "buy_to_open", "s": "sell_to_open", "bc": "buy_to_close", "sc": "sell_to_close"}
    return tuple(Leg(symbol=s(*x[1:3], *x[4:5]), action=act[x[0]], ratio=x[3] if len(x) > 3 else 1) for x in xs)


def test_symbols():
    c = options.parse("SPY   270115C00500500")
    assert c.symbol == "SPY270115C00500500" and c.strike == 500.5 and c.expiry == dt.date(2027, 1, 15) and c.name == "SPY Jan 15 '27 500.5 call"
    assert so.padded("SPY270115C00500500") == "SPY   270115C00500500"
    for bad in ("SPY", "SPY270115X00500000", "SPY271315C00500000"):
        with pytest.raises(ValueError):
            options.parse(bad)
    assert options.belongs("SPXW", "SPX") and options.belongs("BRKB", "BRK.B") and options.belongs("AAPL1", "AAPL")
    assert not options.belongs("TSLA", "AAPL")


def test_black_scholes_against_the_textbook():
    """Hull: spot 42, strike 40, six months, 10% rate, 20% volatility gives 4.76 and 0.81."""
    assert options.price("C", 40, 42, 0.5, 0.2, 0.1) == pytest.approx(4.76, abs=0.005)
    assert options.price("P", 40, 42, 0.5, 0.2, 0.1) == pytest.approx(0.81, abs=0.005)
    # Hull: spot 49, strike 50, 20 weeks, 5% rate, 20% volatility
    g = options.greeks("C", 50, 49, 0.3846, 0.2, 0.05)
    assert g["delta"] == pytest.approx(0.522, abs=0.001) and g["gamma"] == pytest.approx(0.066, abs=0.001)
    assert g["theta"] * 365 == pytest.approx(-4.31, abs=0.01) and g["vega"] * 100 == pytest.approx(12.1, abs=0.05)
    assert options.implied_vol("C", 40, 42, 0.5, 4.7594, 0.1) == pytest.approx(0.2, abs=0.001)
    assert options.implied_vol("C", 40, 42, 0.5, 1.0, 0.1) is None


SPREADS = [
    ("vertical", (("b", "C", 100), ("s", "C", 105)), 2, 200, 300),
    ("vertical", (("s", "P", 100), ("b", "P", 95)), -1.5, 350, 150),
    ("single", (("b", "C", 100),), 3, 300, None),
    ("single", (("s", "P", 50),), -1, 4900, 100),
    ("single", (("s", "C", 100),), -1, None, 100),
    ("straddle", (("b", "C", 100), ("b", "P", 100)), 6, 600, None),
    ("strangle", (("s", "C", 110), ("s", "P", 90)), -2, None, 200),
    ("butterfly", (("b", "C", 95), ("s", "C", 100, 2), ("b", "C", 105)), 1, 100, 400),
    ("condor", (("b", "C", 90), ("s", "C", 95), ("s", "C", 105), ("b", "C", 110)), 2, 200, 300),
    ("iron condor", (("b", "P", 90), ("s", "P", 95), ("s", "C", 105), ("b", "C", 110)), -2, 300, 200),
    ("iron butterfly", (("b", "P", 90), ("s", "P", 100), ("s", "C", 100), ("b", "C", 110)), -6, 400, 600),
    ("custom", (("s", "C", 100), ("b", "C", 105, 2)), 0, 500, None),
    ("custom", (("b", "C", 100), ("s", "C", 105, 2)), 0, None, 500),
]


@pytest.mark.parametrize("name, spec, net, loss, gain", SPREADS)
def test_kind_and_worst_and_best(name, spec, net, loss, gain):
    x = legs(*spec)
    assert options.kind(x) == name
    assert options.worst(x, net) == loss and options.best(x, net) == gain


def test_calendars_and_diagonals():
    cal = legs(("s", "C", 100), ("b", "C", 100, 1, FEB))
    assert options.kind(cal) == "calendar" and options.worst(cal, 1.5) == 150 and options.best(cal, 1.5) is None
    backwards = legs(("b", "C", 100), ("s", "C", 100, 1, FEB))      # the long dies first: nothing covers the short
    assert options.worst(backwards, -1.5) is None
    assert options.kind(legs(("s", "C", 105), ("b", "C", 100, 1, FEB))) == "diagonal"


def test_coverage():
    u = options.uncovered_calls
    assert u({s("C", 100): -2}, 0) == 2 and u({s("C", 100): -2}, 199) == 1 and u({s("C", 100): -2}, 200) == 0
    assert u({s("C", 100): -1, s("C", 110, FEB): 1}, 0) == 0
    assert u({s("C", 100, FEB): -1, s("C", 90, JAN): 1}, 0) == 1
    assert u({s("P", 100): -5}, 0) == 0
    assert u({s("C", 100): -1}, -100) == 1


def test_analysis_reads_like_the_textbook():
    call = legs(("b", "C", 100))
    a = options.analyze(call, 2, 3, 100, {call[0].symbol: 0.25}, now=NOW)
    assert a["breakevens"] == [103] and a["max_loss"] == 600 and a["max_gain"] is None and not a["unlimited_loss"]
    assert 0.2 < a["chance"] < 0.5 and a["greeks"]["delta"] == pytest.approx(105, abs=8) and a["greeks"]["theta"] < 0
    ic = legs(*SPREADS[9][1])
    b = options.analyze(ic, 1, -2, 100, {x.symbol: 0.25 for x in ic}, now=NOW)
    assert b["breakevens"] == [93, 107] and b["greeks"]["theta"] > 0
    assert options.analyze(ic, 1, 0, 100, {x.symbol: 0.25 for x in ic}, now=NOW)["breakevens"] == []     # flat at zero
    cc = legs(("s", "C", 105))
    c = options.analyze(cc, 1, -2, 100, {cc[0].symbol: 0.25}, shares=100, share_cost=100, now=NOW)
    assert c["breakevens"] == [98] and max(p[2] for p in c["points"]) == 700 and not c["unlimited_loss"]
    later = options.analyze(call, 1, 3, 100, {call[0].symbol: 0.25}, days=20, iv_shift=10, now=NOW)
    assert later["iv"] == 35 and later["now"] != a["now"] / 2


# ---------------------------------------------------------------- the gate
def _intent(spec, limit, qty=1, **kw):
    return OptionIntent(text="t", account="a", symbol="TEST", legs=legs(*spec), qty=qty, limit=limit, **kw)


def _gate(intent, positions=(), value=100_000, spot=100, doc=None, **kw):
    quotes = {x.symbol: OptionQuote(symbol=x.symbol, bid=1.0, ask=1.05, iv=0.3) for x in intent.legs}
    return gate.check_option(intent, doc or rules.load(), Account(id="a", label="A", value=value), list(positions), quotes, spot, 0, 0, NOW, **kw)


def _why(r):
    return {c.name for c in r.checks if not c.ok}


def stock(n):
    return Position(account="a", symbol="TEST", qty=n, avg=90)


def held(sym, n):
    return Position(account="a", symbol=sym, qty=n, avg=1, asset="option", underlying="TEST")


def test_gate_refuses_naked_calls():
    call = (("s", "C", 105),)
    assert _why(_gate(_intent(call, -1))) == {"size", "coverage"}
    assert _gate(_intent(call, -1), [stock(100)]).passed
    assert "coverage" in _why(_gate(_intent(call, -1, qty=2), [stock(100)]))
    assert "coverage" in _why(_gate(_intent(call, -1), [stock(100)], resting={s("C", 110): -1}))
    assert "coverage" in _why(_gate(_intent(call, -1), [stock(100), held(s("C", 110), -1)]))


def test_a_far_strike_call_covers_but_its_risk_is_counted():
    r = _gate(_intent((("s", "C", 105),), -1), [held(s("C", 305), 1)])
    assert "coverage" not in _why(r) and "size" in _why(r)          # up to $199 a share can be lost before the cover helps
    assert _gate(_intent((("s", "C", 105),), -1), [held(s("C", 110), 1)]).passed


def test_gate_sizes_on_what_can_be_lost():
    assert _gate(_intent((("b", "C", 100), ("s", "C", 105)), 2, qty=10)).passed            # $2,000 of $100,000
    assert _why(_gate(_intent((("s", "P", 150),), -1))) == {"size"}                        # $14,900
    r = _gate(_intent((("s", "P", 95),), -1))
    assert r.passed and any("may have to buy 100 TEST at 95" in c for c in r.cautions)


def test_gate_closing_and_holding():
    sym = s("C", 100)
    close = _intent((("sc", "C", 100),), -1, qty=2)
    assert _gate(close, [held(sym, 2)], value=0.0).passed           # caps never trap a close
    assert "holding" in _why(_gate(close, [held(sym, 1)]))
    assert "holding" in _why(_gate(_intent((("s", "C", 100),), -1), [held(sym, 1), stock(100)]))
    # selling the long that covers a short call is refused
    assert "coverage" in _why(_gate(_intent((("sc", "C", 100),), -1), [held(sym, 1), held(s("C", 105), -1)]))


def test_gate_lists_halt_and_cautions():
    doc = rules.load()
    doc["defaults"]["deny"] = ["TEST"]
    assert "symbol" in _why(_gate(_intent((("b", "C", 100),), 1), doc=doc))
    doc = rules.load()
    doc["global"]["halt"] = True
    assert "halt" in _why(_gate(_intent((("sc", "C", 100),), -1), [held(s("C", 100), 1)], doc=doc))
    r = _gate(_intent((("b", "C", 100),), 2))
    assert any("gives away" in c for c in r.cautions)
    soon = OptionIntent(text="t", account="a", symbol="TEST", legs=(Leg(symbol="TEST261214C00100000", action="buy_to_open"),), qty=1, limit=1)
    assert any("Expires today" in c for c in _gate(soon).cautions)


def test_a_roll_of_a_covered_call_passes():
    roll = _intent((("bc", "C", 105), ("s", "C", 110, 1, FEB)), -0.5)
    assert _gate(roll, [stock(100), held(s("C", 105), -1)]).passed


@pytest.mark.parametrize("kw", [
    dict(legs=legs(("b", "C", 100)), limit=-1), dict(legs=legs(("s", "P", 100)), limit=1), dict(legs=legs(("b", "C", 100)), limit=None),
    dict(legs=(), limit=1), dict(legs=legs(("b", "C", 100), ("s", "C", 100)), limit=1), dict(legs=legs(("b", "C", 100)), limit=1, symbol="OTHER"),
    dict(legs=legs(*(("b", "C", k) for k in range(100, 105))), limit=1), dict(legs=legs(("b", "C", 100)), limit=1, type="market"),
    dict(legs=legs(("b", "C", 100)), limit=1, source="content")])
def test_intent_refuses(kw):
    with pytest.raises(ValueError):
        OptionIntent(**(dict(text="t", account="a", symbol="TEST", qty=1) | kw))


# ---------------------------------------------------------------- the whole path on the simulator
def _pick(client, right="C", offset=0):
    exp = client.get("/api/options/SPY/expirations").json()[3]
    ch = client.get(f"/api/options/SPY/chain?expiry={exp}").json()
    mid = min(range(len(ch["rows"])), key=lambda i: abs(ch["rows"][i][0] - ch["spot"]))
    return ch["rows"][mid + offset][1 if right == "C" else 2]


def _send(client, body):
    p = client.post("/api/option/preview", json={"account": ACCT, "symbol": "SPY", "qty": 1} | body).json()
    assert p["token"], p
    return p, client.post("/api/order/send", json={"token": p["token"]})


def test_vertical_end_to_end(client, fake):
    a, b = _pick(client), _pick(client, offset=2)
    two = [{"symbol": a["symbol"], "action": "buy_to_open"}, {"symbol": b["symbol"], "action": "sell_to_open"}]
    net = round(a["ask"] - b["bid"], 2)
    body = {"legs": two, "limit": net}
    p, r = _send(client, body)
    assert r.status_code == 423                                     # execution is off for options too
    assert p["option"]["max_loss"] == pytest.approx(net * 100) and len(p["option"]["breakevens"]) == 1 and 0 < p["option"]["chance"] < 1
    rules.set_execution(ACCT, True)
    from countersign import alerts
    w = alerts.Watcher(fake, lambda n: None, desktop_on=False)
    w.check_orders()
    cash = fake.accounts()[0].cash
    _, r = _send(client, body)
    assert r.json()["status"] == "filled"
    w.check_orders()
    fills = [x for x in journal.tail() if x["event"] == "fill"]
    assert [(f["symbol"], f["side"]) for f in fills] == [(a["symbol"], "buy_to_open"), (b["symbol"], "sell_to_open")]
    assert all(f["ticket"] for f in fills)
    assert fake.accounts()[0].cash == pytest.approx(cash - net * 100, abs=0.01)
    opts = {x["symbol"]: x for x in client.get("/api/positions").json() if x["asset"] == "option"}
    assert opts[a["symbol"]]["qty"] == 1 and opts[b["symbol"]]["qty"] == -1 and opts[a["symbol"]]["underlying"] == "SPY"
    book = client.get(f"/api/portfolio?account={ACCT}").json()
    row = next(x for x in book["rows"] if x["symbol"] == a["symbol"])
    assert 0 < row["delta"] <= 100 and row["theta"] < 0 and row["beta"] == 1 and not book["missing"]
    _, r = _send(client, {"legs": [{"symbol": a["symbol"], "action": "sell_to_close"}, {"symbol": b["symbol"], "action": "buy_to_close"}], "type": "market"})
    assert r.json()["status"] == "filled" and not [x for x in fake.positions(ACCT) if x.asset == "option"]
    w.check_orders()
    trips = client.get("/api/review").json()
    assert trips["stats"]["trades"] == 2 and trips["by"]["symbol"][0]["name"] == "SPY"


def test_options_limit_rests_moves_and_cancels(client, fake):
    rules.set_execution(ACCT, True)
    put = _pick(client, "P", -4)
    _, r = _send(client, {"legs": [{"symbol": put["symbol"], "action": "buy_to_open"}], "limit": 0.05})
    oid = r.json()["order_id"]
    o = next(x for x in client.get("/api/orders").json() if x["id"] == oid)
    assert o["status"] == "working" and "put" in o["desc"] and o["limit"] == 0.05
    c = client.post("/api/order/change", json={"account": ACCT, "order_id": oid, "price": put["ask"] + 0.5}).json()
    assert c["kind"] == "replace" and c["token"]
    assert client.post("/api/order/send", json={"token": c["token"]}).json()["status"] == "filled"


def test_naked_call_gets_no_token(client):
    call = _pick(client)
    p = client.post("/api/option/preview", json={"account": ACCT, "symbol": "SPY", "qty": 1, "limit": -1,
                                                 "legs": [{"symbol": call["symbol"], "action": "sell_to_open"}]}).json()
    assert p["token"] is None and any(c["name"] == "coverage" and not c["ok"] for c in p["gate"]["checks"])


def test_analyze_endpoint(client):
    call = _pick(client)
    a = client.post("/api/options/analyze", json={"symbol": "SPY", "legs": [{"symbol": call["symbol"], "action": "buy_to_open"}], "price": call["ask"]}).json()
    assert len(a["points"]) > 100 and a["max_loss"] == pytest.approx(call["ask"] * 100) and a["quotes"][call["symbol"]]["mark"] > 0


# ---------------------------------------------------------------- broker payloads
def test_schwab_payloads():
    p = so.build_payload(_intent((("b", "C", 100), ("s", "C", 105)), 2.1, qty=3))
    assert p["orderType"] == "NET_DEBIT" and p["price"] == "2.10" and p["complexOrderStrategyType"] == "VERTICAL"
    assert [(x["instruction"], x["quantity"], x["instrument"]["symbol"]) for x in p["orderLegCollection"]] == [
        ("BUY_TO_OPEN", 3, "TEST  270115C00100000"), ("SELL_TO_OPEN", 3, "TEST  270115C00105000")]
    assert so.build_payload(_intent(SPREADS[9][1], -2))["orderType"] == "NET_CREDIT"
    assert so.build_payload(_intent(SPREADS[9][1], -2))["complexOrderStrategyType"] == "IRON_CONDOR"
    one = so.build_payload(_intent((("s", "P", 95),), -1.25, tif="gtc"))
    assert one["orderType"] == "LIMIT" and one["price"] == "1.25" and one["duration"] == "GOOD_TILL_CANCEL" and one["complexOrderStrategyType"] == "NONE"
    even = so.build_payload(_intent((("bc", "C", 105), ("s", "C", 110, 1, FEB)), 0))
    assert even["orderType"] == "NET_ZERO" and even["price"] == "0.00"


def test_schwab_reads_back_a_spread():
    o = so.build_payload(_intent((("b", "C", 100), ("s", "C", 105)), 2.1, qty=3)) | {
        "orderId": 900010, "status": "FILLED", "quantity": 3, "filledQuantity": 3, "enteredTime": "2026-12-14T15:00:00+0000"}
    for i, x in enumerate(o["orderLegCollection"]):
        x["legId"] = i + 1
        x["instrument"]["underlyingSymbol"] = "TEST"
    o["orderActivityCollection"] = [{"executionLegs": [{"legId": 1, "price": 3.0, "quantity": 3}, {"legId": 2, "price": 0.95, "quantity": 3}]}]
    row = so.flatten(o, "schwab:0000")[0]
    assert row.symbol == "TEST" and row.qty == 3 and row.limit == 2.1 and row.fill_price == 2.05 and row.status == "filled"
    assert [(x.action, x.ratio, x.fill_price) for x in row.legs] == [("buy_to_open", 1, 3.0), ("sell_to_open", 1, 0.95)]
    credit = so.flatten(so.build_payload(_intent(SPREADS[9][1], -2)) | {"orderId": 900011, "status": "WORKING", "quantity": 1}, "schwab:0000")[0]
    assert credit.limit == -2 and credit.side == "sell" and "iron condor" in credit.desc


class Resp:
    def __init__(self, body):
        self.status_code, self._b, self.text, self.content = 200, body, "x", b"x"

    def json(self):
        return self._b


def test_schwab_chain():
    c = {"symbol": "TEST  270115C00100000", "bid": 1.0, "ask": 1.1, "last": 0, "totalVolume": 5, "openInterest": 9, "volatility": 25.5, "delta": 0.5,
         "gamma": -999.0, "theta": float("nan"), "vega": 0.1, "nonStandard": False}

    class C:
        def get_option_chain(self, symbol, **kw):
            assert kw["from_date"] == kw["to_date"] == dt.date(2027, 1, 15)
            return Resp({"underlying": {"last": 101.0}, "callExpDateMap": {"2027-01-15:32": {"100.0": [c, c | {"nonStandard": True, "bid": 9}]}}, "putExpDateMap": {}})

        def get_option_expiration_chain(self, symbol):
            return Resp({"expirationList": [{"expirationDate": "2027-02-19"}, {"expirationDate": "2027-01-15"}]})
    a = SchwabAdapter(client=C())
    assert a.expirations("TEST") == ["2027-01-15", "2027-02-19"]
    ch = a.chain("TEST", "2027-01-15")
    k, call, put = ch.rows[0]
    assert ch.spot == 101 and k == 100 and put is None and call.symbol == s("C", 100)
    assert call.iv == 0.255 and call.gamma is None and call.theta is None and call.last is None and call.bid == 1.0


def test_alpaca_payloads():
    b = order_body(_intent((("b", "C", 100), ("s", "C", 105, 2)), -0.4, qty=3))
    assert b["order_class"] == "mleg" and b["limit_price"] == "-0.40" and b["qty"] == "3" and "symbol" not in b
    assert b["legs"][1] == {"symbol": s("C", 105), "side": "sell", "position_intent": "sell_to_open", "ratio_qty": "2"}
    one = order_body(_intent((("s", "P", 95),), -1.25))
    assert one == {"qty": "1", "type": "limit", "time_in_force": "day", "symbol": s("P", 95), "side": "sell", "position_intent": "sell_to_open", "limit_price": "1.25"}
    back = parse_order(one | {"id": "x", "status": "new", "submitted_at": "2026-12-17T15:00:00Z"}, "alpaca:paper")[0]
    assert back.limit == -1.25 and back.symbol == "TEST" and back.legs[0].action == "sell_to_open"
    multi = parse_order(b | {"id": "y", "status": "filled", "symbol": "", "filled_qty": "3", "filled_avg_price": "-0.5"}, "alpaca:paper")[0]
    assert multi.fill_price == -0.5 and multi.legs[1].ratio == 2 and multi.qty == 3


def test_alpaca_chain_pages():
    def handler(req: httpx.Request):
        q = dict(req.url.params)
        if req.url.path == "/v2/options/contracts":
            rows = [{"symbol": s("C", 100), "expiration_date": "2027-01-15", "open_interest": "12"}, {"symbol": s("P", 100), "expiration_date": "2027-01-15"}]
            return httpx.Response(200, json={"option_contracts": rows, "next_page_token": None})
        if req.url.path == "/v1beta1/options/snapshots/TEST":
            assert q["feed"] == "indicative"
            if "page_token" not in q:
                return httpx.Response(200, json={"snapshots": {}, "next_page_token": "n"})
            return httpx.Response(200, json={"snapshots": {s("C", 100): {"latestQuote": {"bp": 1, "ap": 1.2}, "impliedVolatility": 0.3, "greeks": {"delta": 0.5}}}})
        return httpx.Response(200, json={"TEST": {"latestTrade": {"p": 101}, "dailyBar": {}, "prevDailyBar": {}}})
    a = AlpacaAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert a.expirations("TEST") == ["2027-01-15"]
    ch = a.chain("TEST", "2027-01-15")
    assert ch.spot == 101 and ch.rows[0][1].open_interest == 12 and ch.rows[0][1].delta == 0.5 and ch.rows[0][2].bid is None
    assert json.loads(ch.model_dump_json())["rows"][0][0] == 100
