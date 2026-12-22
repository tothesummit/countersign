"""The local-only guard on every mutating route."""


def test_foreign_host_is_refused(client):
    assert client.get("/api/status", headers={"host": "evil.example"}).status_code == 403


def test_cross_origin_post_is_refused(client):
    r = client.post("/api/halt", json={"on": True}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_post_without_the_header_is_refused(client):
    del client.headers["x-countersign"]
    assert client.post("/api/halt", json={"on": True}).status_code == 403


def test_keys_are_never_returned(client):
    r = client.post("/api/keys", json={"name": "model.anthropic", "value": "sk-test-not-a-real-key"})
    assert r.status_code == 200 and "sk-test" not in r.text
    assert "sk-test" not in client.get("/api/status").text
    assert "sk-test" not in client.get("/api/journal").text


def test_schwab_token_cannot_be_set_through_the_api(client):
    assert client.post("/api/keys", json={"name": "schwab.token", "value": "{}"}).status_code == 400


def test_changing_a_key_resets_the_broker_client(client, fake, monkeypatch):
    calls = []
    monkeypatch.setattr(fake, "reset", lambda: calls.append(1))
    client.post("/api/keys", json={"name": "alpaca.key_id", "value": "test"})
    client.delete("/api/keys/alpaca.key_id")
    assert len(calls) == 2


def test_the_schwab_login_can_be_deleted_but_not_set_from_the_command_line():
    from countersign import cli, keys
    keys.put("schwab.token", "{}")
    assert cli.main(["keys", "set", "schwab.token"]) == 1
    assert cli.main(["keys", "delete", "schwab.token"]) == 0
    assert keys.get("schwab.token") is None
