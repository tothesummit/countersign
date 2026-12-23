import pytest

from countersign.order import approve


class MemoryKeyring:
    def __init__(self):
        self.d = {}

    def get_password(self, service, name):
        return self.d.get((service, name))

    def set_password(self, service, name, value):
        self.d[(service, name)] = value

    def delete_password(self, service, name):
        self.d.pop((service, name), None)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test gets its own files, an empty in-memory keychain and no environment keys."""
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    for env in ("APCA_API_KEY_ID", "ALPACA_API_KEY", "APCA_API_SECRET_KEY", "ALPACA_SECRET_KEY", "ALPACA_API_SECRET",
                "SCHWAB_APP_KEY", "SCHWAB_API_KEY", "SCHWAB_APP_SECRET", "SCHWAB_API_SECRET", "ANTHROPIC_API_KEY",
                "OPENAI_API_KEY", "ALPHAVANTAGE_API_KEY", "ALPHA_VANTAGE_API_KEY", "COUNTERSIGN_MODEL"):
        monkeypatch.delenv(env, raising=False)
    kr = MemoryKeyring()
    monkeypatch.setattr("countersign.keys.keyring.get_password", kr.get_password)
    monkeypatch.setattr("countersign.keys.keyring.set_password", kr.set_password)
    monkeypatch.setattr("countersign.keys.keyring.delete_password", kr.delete_password)
    approve.drop_all()
    yield kr
    approve.drop_all()


@pytest.fixture
def fake():
    from countersign.broker.fake import FakeAdapter
    f = FakeAdapter(ticking=False)
    yield f
    f.close()


@pytest.fixture
def client(fake):
    from fastapi.testclient import TestClient

    from countersign.api.app import create_app
    c = TestClient(create_app(fake, demo=True, background=False))
    c.headers.update({"x-countersign": "1"})
    return c
