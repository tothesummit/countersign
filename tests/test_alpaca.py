"""Alpaca against a mock transport. Nothing here reaches Alpaca."""
import json

import httpx

from countersign.broker.alpaca import AlpacaAdapter, order_body, parse_order
from countersign.order import approve
from countersign.order.approve import Pending
from countersign.types import Bracket, OrderIntent


def _i(**kw):
    return OrderIntent(**(dict(text="t", account="alpaca:paper", symbol="TEST", side="buy", qty=3) | kw))


def test_order_body():
    b = order_body(_i(type="limit", limit=10, bracket=Bracket(stop=9, target=12)))
    assert b == {"symbol": "TEST", "qty": "3", "side": "buy", "type": "limit", "time_in_force": "day",
                 "limit_price": "10.00", "order_class": "bracket", "take_profit": {"limit_price": "12.00"},
                 "stop_loss": {"stop_price": "9.00"}}
    assert order_body(_i(bracket=Bracket(stop=9)))["order_class"] == "oto"
    assert order_body(_i(side="sell", type="trailing_stop", trail=1.5))["trail_percent"] == "1.5"


def test_parse_nested_order():
    o = {"id": "p", "symbol": "TEST", "side": "buy", "qty": "3", "filled_qty": "3", "type": "limit", "limit_price": "10",
         "time_in_force": "day", "status": "filled", "filled_avg_price": "9.99", "submitted_at": "2026-12-17T15:00:00Z",
         "legs": [{"id": "c", "symbol": "TEST", "side": "sell", "qty": "3", "type": "stop", "stop_price": "9",
                   "time_in_force": "gtc", "status": "held"}]}
    rows = parse_order(o, "alpaca:paper")
    assert rows[0].status == "filled" and rows[0].fill_price == 9.99
    assert rows[1].parent == "p" and rows[1].status == "pending" and rows[1].stop == 9


def _adapter(handler):
    return AlpacaAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_reads_and_places_through_the_mock():
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.method, req.url.path))
        if req.url.path == "/v2/account":
            return httpx.Response(200, json={"account_number": "PA0000TEST", "equity": "1000", "cash": "1000",
                                             "buying_power": "2000", "last_equity": "990"})
        if req.url.path == "/v2/orders" and req.method == "POST":
            body = json.loads(req.content)
            assert body["client_order_id"].startswith("tkt")
            return httpx.Response(200, json={"id": "abc", "status": "accepted"})
        if req.url.path == "/v2/stocks/snapshots":
            return httpx.Response(200, json={"TEST": {"latestTrade": {"p": 10}, "latestQuote": {"bp": 9.99, "ap": 10.01},
                                                      "dailyBar": {"o": 9.5, "h": 10.2, "l": 9.4, "v": 100},
                                                      "prevDailyBar": {"c": 9.6}}})
        return httpx.Response(404)
    a = _adapter(handler)
    acct = a.accounts()[0]
    assert acct.label.endswith("TEST") and acct.day_pnl == 10 and acct.paper
    q = a.quotes(["TEST"])["TEST"]
    assert q.last == 10 and q.bid == 9.99 and round(q.change_pct, 2) == 4.17
    assert a.preview(_i()).local_only
    tok = approve.hold(Pending(ticket_id="tkt_1", kind="new", account="alpaca:paper", intent=_i(), summary="", at=0))
    assert a.place(approve.redeem(tok)).order_id == "abc"


def test_bad_keys_are_a_hard_stop():
    a = _adapter(lambda req: httpx.Response(401, json={"message": "forbidden"}))
    assert not a.auth_status().ok


def test_no_keys_is_a_hard_stop():
    assert not AlpacaAdapter().auth_status().ok


def test_a_clear_no_is_refused_and_a_server_error_is_unclear():
    import pytest

    from countersign import journal
    from countersign.order import route, rules
    for status, event, said in ((422, "refused", "refused it: cannot replace order"), (500, "unclear", "did not confirm it")):
        a = _adapter(lambda req: httpx.Response(status, json={"message": "cannot replace order"}))
        rules.set_execution("alpaca:paper", True)
        tok = approve.hold(Pending(ticket_id="tkt_2", kind="replace", account="alpaca:paper", intent=_i(), summary="", at=0, replaces="x"))
        with pytest.raises(route.Refused, match=said):
            route.send(a, tok)
        assert journal.tail(1)[0]["event"] == event


def test_403_on_an_order_is_about_the_order_and_on_a_read_about_the_keys():
    import pytest

    from countersign.broker.base import AuthExpired, OrderRefused
    a = _adapter(lambda req: httpx.Response(403, json={"message": "insufficient buying power"}))
    with pytest.raises(OrderRefused, match="insufficient buying power"):
        a._json("POST", f"{a.base}/v2/orders", json={})
    with pytest.raises(AuthExpired):
        a._json("GET", f"{a.base}/v2/account")


def test_prices_under_a_dollar_keep_four_places():
    b = order_body(_i(type="limit", limit=0.1234, bracket=Bracket(stop=0.1111, target=0.2222)))
    assert (b["limit_price"], b["stop_loss"]["stop_price"], b["take_profit"]["limit_price"]) == ("0.1234", "0.1111", "0.2222")
