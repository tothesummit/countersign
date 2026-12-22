"""Schwab, against recorded-shape payloads and a mock client. Nothing here reaches Schwab."""
import json
import time
from pathlib import Path

import pytest

from countersign import keys
from countersign.broker.base import AuthExpired, BrokerError
from countersign.broker.schwab import SchwabAdapter
from countersign.broker.schwab import orders as so
from countersign.broker.schwab.client import token_expiry
from countersign.broker.schwab.stream import SchwabStream
from countersign.order import approve
from countersign.order.approve import Pending
from countersign.types import Bracket, OrderIntent

FIX = Path(__file__).parent / "fixtures"
BRACKET = json.loads((FIX / "schwab_order_bracket.json").read_text())


def _i(**kw):
    return OrderIntent(**(dict(text="t", account="schwab:0000", symbol="TEST", side="buy", qty=10) | kw))


def test_build_simple_and_prices():
    p = so.build_payload(_i(type="limit", limit=101.5))
    assert p["orderType"] == "LIMIT" and p["price"] == "101.50" and p["orderStrategyType"] == "SINGLE"
    assert so.build_payload(_i(type="limit", limit=0.51234))["price"] == "0.5123"
    p = so.build_payload(_i(type="trailing_stop", trail=2, side="sell"))
    assert p["stopPriceOffset"] == 2 and p["stopPriceLinkType"] == "PERCENT" and p["stopPriceLinkBasis"] == "BID"
    assert so.build_payload(_i(type="limit", limit=1, session="extended"))["session"] == "SEAMLESS"


def test_build_bracket_is_trigger_with_oco():
    p = so.build_payload(_i(type="limit", limit=101.5, bracket=Bracket(stop=97.25, target=110)))
    assert p["orderStrategyType"] == "TRIGGER"
    oco = p["childOrderStrategies"][0]
    assert oco["orderStrategyType"] == "OCO"
    kids = {c["orderType"]: c for c in oco["childOrderStrategies"]}
    assert kids["LIMIT"]["price"] == "110.00" and kids["STOP"]["stopPrice"] == "97.25"
    assert all(c["orderLegCollection"][0]["instruction"] == "SELL" for c in kids.values())
    short = so.build_payload(_i(side="sell_short", type="limit", limit=100, bracket=Bracket(stop=105)))
    assert short["childOrderStrategies"][0]["orderLegCollection"][0]["instruction"] == "BUY_TO_COVER"


def test_rebuild_round_trips_a_bracket():
    p = so.rebuild(BRACKET)
    assert "orderId" not in p and "status" not in p
    assert p["price"] == "101.50"
    assert p["childOrderStrategies"][0]["childOrderStrategies"][1]["stopPrice"] == "97.25"
    assert so.needs_place_again(p)


def test_changed_payload_moves_and_resizes():
    p = so.changed_payload(BRACKET, 102.0, 7)
    assert p["price"] == "102.00"
    qtys = [p["orderLegCollection"][0]["quantity"]] + [c["orderLegCollection"][0]["quantity"]
                                                       for c in p["childOrderStrategies"][0]["childOrderStrategies"]]
    assert qtys == [7, 7, 7]


def test_changed_payload_keeps_stop_limit_offset():
    o = {"orderType": "STOP_LIMIT", "price": 50.5, "stopPrice": 50.0, "orderStrategyType": "SINGLE",
         "orderLegCollection": [{"instruction": "BUY", "quantity": 1, "instrument": {"symbol": "X", "assetType": "EQUITY"}}]}
    p = so.changed_payload(o, 52.0, None)
    assert p["stopPrice"] == "52.00" and p["price"] == "52.50"
    with pytest.raises(ValueError):
        so.changed_payload({"orderType": "MARKET", "orderLegCollection": []}, 1.0, None)


def test_flatten_rows():
    rows = so.flatten(BRACKET, "schwab:0000")
    assert [r.id for r in rows] == ["900001", "900002", "900003"]
    assert rows[0].status == "working" and rows[1].status == "pending"
    assert rows[1].parent == rows[2].parent == "900001"
    assert rows[2].type == "stop" and rows[2].stop == 97.25 and rows[2].tif == "gtc"


def test_fill_price_averages_execution_legs():
    o = {"orderActivityCollection": [{"executionLegs": [{"price": 10, "quantity": 1}, {"price": 13, "quantity": 2}]}]}
    assert so.fill_price(o) == 12.0


def test_parse_preview():
    pv = so.parse_preview(json.loads((FIX / "schwab_preview.json").read_text()))
    assert pv.rejects == ["Insufficient buying power"]
    assert pv.warnings == ["Limit price is far from the market"]
    assert pv.notes == ["Your order will be held until the market opens"]
    assert pv.order_value == 1015.0 and pv.commission == 0.0 and not pv.local_only


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.text = json.dumps(body) if body is not None else ""
        self.content = self.text.encode()

    def json(self):
        return self._body


class MockClient:
    """Records every call. Only returns what a test scripts."""

    def __init__(self, order_states):
        self.calls, self.states = [], list(order_states)

    def get_account_numbers(self):
        return Resp(200, [{"accountNumber": "TEST0000", "hashValue": "HASH"}])

    def get_order(self, oid, h):
        self.calls.append(("get_order", oid))
        st = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return Resp(200, BRACKET | {"status": st})

    def cancel_order(self, oid, h):
        self.calls.append(("cancel", oid))
        return Resp(200, None)

    def place_order(self, h, payload):
        self.calls.append(("place", payload))
        return Resp(201, None, {"Location": "https://api/accounts/HASH/orders/900099"})

    def replace_order(self, h, oid, payload):
        self.calls.append(("replace", oid))
        return Resp(201, None, {"Location": "https://api/accounts/HASH/orders/900098"})


def _ticket(price, qty=10):
    intent = _i(type="limit", limit=price, qty=qty)
    tok = approve.hold(Pending(ticket_id="t", kind="replace", account="schwab:0000", intent=intent, summary="", at=0,
                               replaces="900001"))
    return approve.redeem(tok)


def test_replace_with_children_cancels_confirms_then_places(monkeypatch):
    c = MockClient(["WORKING", "WORKING", "CANCELED"])
    a = SchwabAdapter(client=c)
    monkeypatch.setattr("countersign.broker.schwab.client.time.sleep", lambda s: None)
    ack = a.replace(_ticket(102.0))
    kinds = [k for k, _ in c.calls]
    assert kinds.index("cancel") < kinds.index("place") and "replace" not in kinds
    assert ack.order_id == "900099" and "placed again" in ack.detail
    placed = next(p for k, p in c.calls if k == "place")
    assert placed["price"] == "102.00" and placed["childOrderStrategies"]


def test_replace_sends_nothing_if_the_old_order_filled(monkeypatch):
    filled = MockClient(["WORKING"])
    filled.get_order = lambda oid, h: Resp(200, BRACKET | {"status": "WORKING", "filledQuantity": 10.0}) \
        if any(k == "cancel" for k, _ in filled.calls) else Resp(200, BRACKET)
    a = SchwabAdapter(client=filled)
    monkeypatch.setattr("countersign.broker.schwab.client.time.sleep", lambda s: None)
    with pytest.raises(BrokerError, match="filled"):
        a.replace(_ticket(102.0))
    assert not any(k == "place" for k, _ in filled.calls)


def test_replace_sends_nothing_if_the_cancel_never_confirms(monkeypatch):
    c = MockClient(["WORKING"])
    a = SchwabAdapter(client=c)
    monkeypatch.setattr("countersign.broker.schwab.client.time.sleep", lambda s: None)
    with pytest.raises(BrokerError, match="not confirmed|isn't confirmed"):
        a.replace(_ticket(102.0))
    assert not any(k == "place" for k, _ in c.calls)


def test_replace_without_children_uses_replace(monkeypatch):
    single = {k: v for k, v in BRACKET.items() if k != "childOrderStrategies"} | {"orderStrategyType": "SINGLE"}
    c = MockClient(["WORKING"])
    c.get_order = lambda oid, h: Resp(200, single)
    ack = SchwabAdapter(client=c).replace(_ticket(102.0))
    assert [k for k, _ in c.calls] == ["replace"] and ack.order_id == "900098"


def test_token_expiry_and_hard_stop():
    now = time.time()
    assert token_expiry(json.dumps({"creation_timestamp": now})) == pytest.approx(now + 7 * 86400)
    keys.put("schwab.app_key", "k")
    keys.put("schwab.app_secret", "s")
    keys.put("schwab.token", json.dumps({"creation_timestamp": now - 8 * 86400, "token": {}}))
    a = SchwabAdapter()
    st = a.auth_status()
    assert not st.ok and "expired" in st.detail
    with pytest.raises(AuthExpired):
        a.accounts()
    keys.put("schwab.token", json.dumps({"creation_timestamp": now - 6.5 * 86400, "token": {}}))
    assert SchwabAdapter().auth_status().warn


def test_a_connected_client_still_expires_and_a_new_login_replaces_it(monkeypatch):
    monkeypatch.setattr("schwab.auth.client_from_access_functions", lambda *a, **k: object())
    token = lambda age: keys.put("schwab.token", json.dumps({"creation_timestamp": time.time() - age * 86400, "token": {}}))  # noqa: E731
    keys.put("schwab.app_key", "k")
    keys.put("schwab.app_secret", "s")
    token(6)
    a = SchwabAdapter()
    first = a._get()
    assert a._get() is first
    token(8)
    with pytest.raises(AuthExpired):
        a._get()
    token(0)
    a.reset()
    assert a._get() is not first
    keys.delete("schwab.token")
    with pytest.raises(AuthExpired):
        a._get()


def test_share_classes_go_out_with_a_slash_and_come_back_as_asked():
    asked = []

    class Client:
        def get_quotes(self, symbols):
            asked.extend(symbols)
            return type("R", (), {"status_code": 200, "content": b"x", "json": lambda s: {"BRK/B": {"quote": {"lastPrice": 5.0}}}})()

    q = SchwabAdapter(client=Client()).quotes(["BRK.B", "NOPE"])
    assert asked == ["BRK/B", "NOPE"] and list(q) == ["BRK.B"] and q["BRK.B"].last == 5.0
    leg = so.build_payload(_i(symbol="BRK.B", type="limit", limit=1))["orderLegCollection"][0]
    assert leg["instrument"]["symbol"] == "BRK/B"


def test_no_keys_is_a_hard_stop():
    with pytest.raises(AuthExpired):
        SchwabAdapter().quotes(["SPY"])


def test_stream_handlers():
    s = SchwabStream(lambda: None)
    s.on_quote({"content": [{"key": "TEST", "LAST_PRICE": 10.5, "BID_PRICE": 10.4}]})
    s.on_book({"content": [{"key": "TEST", "BIDS": [{"BID_PRICE": 10.4, "TOTAL_VOLUME": 300}],
                            "ASKS": [{"ASK_PRICE": 10.6, "TOTAL_VOLUME": 200}]}]})
    s.on_book({"content": [{"key": "TEST", "BIDS": [], "ASKS": []}]})        # the other exchange's empty book
    out = s.changes(frozenset({"TEST"}), "TEST", 0)
    assert out["q"]["TEST"] == {"last": 10.5, "bid": 10.4}
    assert out["book"]["bids"] == [[10.4, 300]]
    assert s.changes(frozenset({"TEST"}), "TEST", s._version) == {}


def test_two_accounts_with_the_same_last_four_stop_everything():
    from countersign.broker.base import BrokerError

    class Client:
        def get_account_numbers(self):
            return Resp(200, [{"accountNumber": "TEST0000", "hashValue": "A"}, {"accountNumber": "TOAST0000", "hashValue": "B"}])
    a = SchwabAdapter(client=Client())
    with pytest.raises(BrokerError, match="end in 0000"):
        a._hash("schwab:0000")
    assert not a._hashes


def test_streamed_share_classes_come_back_in_our_spelling():
    s = SchwabStream(lambda: None)
    s.on_quote({"content": [{"key": "BRK/B", "LAST_PRICE": 5.0}]})
    assert s.changes(frozenset({"BRK.B"}), None, 0)["q"]["BRK.B"] == {"last": 5.0}
