"""The full path on the fake broker: preview → token → send → fill → journal."""
from countersign import journal
from countersign.order import rules

ACCT = "fake:DEMO-1"


def _on(client):
    assert client.post("/api/execution", json={"account": ACCT, "on": True, "confirm": "Demo individual"}).status_code == 200


def test_market_buy_end_to_end(client, fake):
    _on(client)
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "MSFT", "side": "buy", "qty": 5,
                                                "text": "buy 5 MSFT"}).json()
    assert p["gate"]["passed"] and p["token"] and p["value"] > 0 and p["cash_after"] is not None
    r = client.post("/api/order/send", json={"token": p["token"]})
    assert r.status_code == 200 and r.json()["status"] == "filled"
    assert any(x["symbol"] == "MSFT" and x["qty"] == 5 for x in client.get("/api/positions").json())
    events = [e["event"] for e in journal.tail(ticket=p["ticket"])]
    assert events == ["intent", "previewed", "approved", "sent"]
    assert journal.tail(ticket=p["ticket"])[0]["text"] == "buy 5 MSFT"


def test_click_without_text_journals_a_description(client):
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "buy", "qty": 1}).json()
    assert journal.tail(ticket=p["ticket"])[0]["text"].startswith("ticket: Buy 1 SPY")


def test_limit_rests_then_moves_then_fills(client, fake):
    _on(client)
    last = fake.quotes(["SPY"])["SPY"].last
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "buy", "qty": 2,
                                                "type": "limit", "limit": round(last * 0.9, 2)}).json()
    oid = client.post("/api/order/send", json={"token": p["token"]}).json()["order_id"]
    assert next(o for o in fake.orders() if o.id == oid).status == "working"
    c = client.post("/api/order/change", json={"account": ACCT, "order_id": oid, "price": round(last * 0.95, 2)}).json()
    assert c["kind"] == "replace" and c["token"]
    client.post("/api/order/send", json={"token": c["token"]})
    assert next(o for o in fake.orders() if o.id == oid).limit == round(last * 0.95, 2)
    fake.set_price("SPY", last * 0.94)
    o = next(o for o in fake.orders() if o.id == oid)
    assert o.status == "filled"


def test_stop_limit_move_keeps_the_offset(client, fake):
    _on(client)
    last = fake.quotes(["SPY"])["SPY"].last
    stop, limit = round(last * 1.05, 2), round(last * 1.06, 2)
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "buy", "qty": 1,
                                                "type": "stop_limit", "stop": stop, "limit": limit}).json()
    oid = client.post("/api/order/send", json={"token": p["token"]}).json()["order_id"]
    c = client.post("/api/order/change", json={"account": ACCT, "order_id": oid, "price": stop + 1}).json()
    assert c["intent"]["stop"] == stop + 1 and abs(c["intent"]["limit"] - (limit + 1)) < 1e-6


def test_bracket_children_activate_and_cancel_each_other(client, fake):
    _on(client)
    last = fake.quotes(["AAPL"])["AAPL"].last
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "AAPL", "side": "buy", "qty": 3,
                                                "bracket_stop": round(last * 0.95, 2),
                                                "bracket_target": round(last * 1.05, 2)}).json()
    assert "No stop attached" not in p["gate"]["cautions"]
    oid = client.post("/api/order/send", json={"token": p["token"]}).json()["order_id"]
    kids = [o for o in fake.orders() if o.parent == oid]
    assert len(kids) == 2 and all(k.status == "working" for k in kids)
    fake.set_price("AAPL", last * 1.06)
    kids = {o.type: o.status for o in fake.orders() if o.parent == oid}
    assert kids == {"limit": "filled", "stop": "canceled"}


def test_flatten_cancels_resting_then_closes(client, fake):
    _on(client)
    last = fake.quotes(["SPY"])["SPY"].last
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "sell", "qty": 10,
                                                "type": "limit", "limit": round(last * 1.2, 2)}).json()
    client.post("/api/order/send", json={"token": p["token"]})
    f = client.post("/api/order/flatten", json={"account": ACCT, "symbol": "SPY"}).json()
    assert f["summary"].startswith("Cancel 1 resting order, then Sell 40 SPY")
    r = client.post("/api/order/send", json={"token": f["token"]})
    assert r.status_code == 200
    assert not [x for x in fake.positions(ACCT) if x.symbol == "SPY"]
    assert not [o for o in fake.orders(ACCT) if o.symbol == "SPY" and o.status == "working"]


def test_gate_failure_gives_no_token(client):
    rules.set_execution(ACCT, True)
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "buy", "qty": 1000}).json()
    assert p["gate"]["passed"] is False and p["token"] is None
    assert any(c["name"] == "size" and not c["ok"] for c in p["gate"]["checks"])


def test_broker_reject_gives_no_token(client):
    rules.set_execution("fake:DEMO-2", True)
    doc = rules.load()
    doc["accounts"]["fake:DEMO-2"]["max_order_pct_of_account"] = 1000
    rules._save(doc)
    p = client.post("/api/order/preview", json={"account": "fake:DEMO-2", "symbol": "SPY", "side": "buy", "qty": 500}).json()
    assert p["broker"]["rejects"] and p["token"] is None


def test_halt_blocks_send_and_needs_typed_resume(client):
    _on(client)
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "buy", "qty": 1}).json()
    assert client.post("/api/halt", json={"on": True}).status_code == 200
    assert client.post("/api/order/send", json={"token": p["token"]}).status_code in (409, 423)
    assert client.post("/api/halt", json={"on": False}).status_code == 400
    assert client.post("/api/halt", json={"on": False, "confirm": "RESUME"}).status_code == 200


def test_turning_execution_off_drops_pending_tokens(client):
    _on(client)
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "buy", "qty": 1}).json()
    client.post("/api/execution", json={"account": ACCT, "on": False})
    _on(client)
    assert client.post("/api/order/send", json={"token": p["token"]}).status_code == 409


def test_bad_ticket_is_explained(client):
    r = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "buy", "qty": 1, "type": "limit"})
    assert r.status_code == 400 and "limit price" in r.json()["detail"]


def test_cancel_and_cancel_all(client, fake):
    _on(client)
    last = fake.quotes(["SPY"])["SPY"].last
    ids = []
    for k in (0.8, 0.85):
        p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "buy", "qty": 1,
                                                    "type": "limit", "limit": round(last * k, 2)}).json()
        ids.append(client.post("/api/order/send", json={"token": p["token"]}).json()["order_id"])
    assert client.post("/api/order/cancel", json={"account": ACCT, "order_id": ids[0]}).json() == {"ok": True}
    assert client.post("/api/order/cancel-all", json={"account": ACCT, "symbol": "SPY"}).json() == {"cancelled": 1}


def test_a_failed_flatten_says_the_stops_are_gone(client, fake, monkeypatch):
    from countersign.broker.base import OrderRefused
    _on(client)
    last = fake.quotes(["SPY"])["SPY"].last
    p = client.post("/api/order/preview", json={"account": ACCT, "symbol": "SPY", "side": "sell", "qty": 10,
                                                "type": "stop", "stop": round(last * 0.8, 2)}).json()
    client.post("/api/order/send", json={"token": p["token"]})
    f = client.post("/api/order/flatten", json={"account": ACCT, "symbol": "SPY"}).json()

    def no(ticket):
        raise OrderRefused("no")
    monkeypatch.setattr(fake, "place", no)
    r = client.post("/api/order/send", json={"token": f["token"]})
    assert r.status_code == 502 and "were already cancelled" in r.json()["detail"]
