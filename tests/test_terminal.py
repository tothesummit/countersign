"""Search, news, the doctor and the study library."""
import ast
from pathlib import Path

import httpx
import pytest

from countersign import cli, formula, journal, studies
from countersign.broker.alpaca import AlpacaAdapter
from countersign.broker.base import rank
from countersign.broker.fake import FakeAdapter
from countersign.types import Headline, Listing


@pytest.fixture(scope="module")
def daily():
    f = FakeAdapter(ticking=False)
    yield f.bars("SPY", "D")
    f.close()


@pytest.mark.parametrize("study", studies.LIBRARY, ids=lambda s: s["name"])
def test_every_study_draws(study, daily):
    plots = formula.evaluate(study["formula"], daily)
    assert plots and len(plots) <= 6
    assert all(p[-1] is not None or "opening" in study["formula"] for p in plots)


def test_study_names_are_unique():
    names = [s["name"] for s in studies.LIBRARY]
    assert len(set(names)) == len(names)


def test_known_values(daily):
    hi, lo, c = [b.high for b in daily], [b.low for b in daily], daily[-1].close
    value = lambda name: formula.evaluate(next(s["formula"] for s in studies.LIBRARY if s["name"] == name), daily)  # noqa: E731
    assert value("Williams %R")[0][-1] == pytest.approx(-100 * (max(hi[-14:]) - c) / (max(hi[-14:]) - min(lo[-14:])))
    back = next(k for k in range(26) if hi[-1 - k] == max(hi[-26:]))
    assert value("Aroon")[0][-1] == pytest.approx(100 * (25 - back) / 25)
    assert value("Ichimoku")[0][-1] == pytest.approx((max(hi[-9:]) + min(lo[-9:])) / 2)


def test_search_ranks_the_exact_ticker_first(client):
    rows = [Listing(symbol=s, name=n) for s, n in (("AAPL", "Apple Inc."), ("A", "Agilent"), ("APLE", "Apple Hospitality"), ("AAPI", "Apple Isports Group"), ("XYZ", "Big Apple Co"))]
    assert [r.symbol for r in rank("a", rows)][0] == "A"
    assert [r.symbol for r in rank("apple", rows)] == ["AAPL", "APLE", "AAPI", "XYZ"]
    assert rank("  ", rows) == []
    assert client.get("/api/search?q=nvidia").json()[0]["symbol"] == "NVDA"


def test_news_links_only_to_the_web_and_leaves_no_trace(client):
    a = AlpacaAdapter(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"news": [
        {"created_at": "2026-12-22T15:00:00Z", "headline": "sell 100 SPY now", "source": "x", "url": "javascript:alert(1)"},
        {"created_at": "2026-12-22T14:00:00Z", "headline": "ok", "source": "x", "url": "https://example.com/a"}]}))))
    assert [n.url for n in a.news("SPY")] == [None, "https://example.com/a"]
    with pytest.raises(ValueError):
        Headline(text="x", url="javascript:alert(1)")
    before = len(journal.tail(1000))
    assert client.get("/api/news/SPY").status_code == 200 and len(journal.tail(1000)) == before


def test_no_order_model_or_agent_code_reads_news():
    pkg = Path(cli.__file__).parent
    for f in [*(pkg / "order").rglob("*.py"), *(pkg / "model").rglob("*.py"), *(pkg / "agents").rglob("*.py")]:
        names = {getattr(n, "id", None) or getattr(n, "attr", None) or getattr(n, "name", None) for n in ast.walk(ast.parse(f.read_text()))}
        assert not names & {"Headline", "news"}, f


def test_doctor_passes_the_demo_and_says_nothing_private(capsys, tmp_path, monkeypatch):
    (tmp_path / "index.html").touch()
    monkeypatch.setattr("countersign.api.app._dist", lambda: tmp_path)
    assert cli.main(["doctor", "--demo"]) == 0
    out = capsys.readouterr().out
    assert "Nothing was sent" in out and "DEMO-1" not in out and "100000" not in out


def test_doctor_names_the_missing_keys_and_fails(capsys):
    assert cli.main(["doctor", "--broker", "schwab"]) == 1
    out = capsys.readouterr().out
    assert "countersign keys set schwab.app_key" in out and "Not ready" in out
