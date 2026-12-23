"""The earnings calendar."""
import datetime as dt

import httpx
import pytest

from countersign import earnings, keys
from countersign.broker.base import BrokerError
from countersign.types import Listing

HEAD = "symbol,name,reportDate,fiscalDateEnding,estimate,currency,timeOfTheDay\r\n"
SOON = dt.datetime.now(earnings.ET).date() + dt.timedelta(days=3)
GOOD = HEAD + f"ZZ,LATER INC,{SOON},2026-12-31,,USD,\r\nAA,EARLY INC,{SOON},2026-12-31,-0.41,USD,pre-market\r\nOLD,PAST INC,2020-01-02,2019-12-31,1,USD,post-market\r\n"
# What a refusal looks like: their message, cut into letters, or as JSON that repeats the key
REFUSED = [HEAD + "I,n,f,o,r,m,a\r\n", '{"Information": "We have detected your API key as SECRET123 and our standard rate limit is 25 requests per day"}', "", HEAD]


@pytest.fixture
def web(monkeypatch):
    """Stands in for Alpha Vantage: set `reply`, count the calls."""
    class Web:
        reply, calls = httpx.Response(200, text=GOOD), []

    def get(url, params, timeout):
        Web.calls.append(params)
        if isinstance(Web.reply, Exception):
            raise Web.reply
        return Web.reply
    Web.calls = []
    monkeypatch.setattr(earnings.httpx, "get", get)
    keys.put(earnings.KEY, "SECRET123")
    return Web


def test_reads_the_table():
    rows = earnings.parse(GOOD)
    assert [r.symbol for r in rows] == ["OLD", "AA", "ZZ"]
    assert (rows[1].when, rows[1].estimate, rows[2].when, rows[2].estimate) == ("before open", -0.41, "", None)      # no time: only projected


@pytest.mark.parametrize("text", REFUSED)
def test_a_refusal_is_an_error_that_never_shows_the_key(web, text):
    web.reply = httpx.Response(200, text=text)
    with pytest.raises(BrokerError) as e:
        earnings.Calendar().get()
    assert "25 free requests" in str(e.value) and "SECRET123" not in str(e.value)


def test_a_failed_connection_never_shows_the_key(web):
    web.reply = httpx.ConnectError("https://www.alphavantage.co/query?apikey=SECRET123")
    with pytest.raises(BrokerError) as e:
        earnings.Calendar().get()
    assert "SECRET123" not in str(e.value) and e.value.__cause__ is None


def test_one_request_a_day_names_no_symbols_and_hides_past_reports(web):
    c = earnings.Calendar()
    a, b = c.get(), c.get()
    assert len(web.calls) == 1 and "symbol" not in web.calls[0] and a["at"] == b["at"]
    assert [r["symbol"] for r in a["rows"]] == ["AA", "ZZ"]


def test_a_failure_waits_before_trying_again_but_a_new_key_tries_at_once(web):
    web.reply = httpx.Response(200, text="")
    c = earnings.Calendar()
    for _ in range(3):
        with pytest.raises(BrokerError):
            c.get()
    assert len(web.calls) == 1
    keys.put(earnings.KEY, "OTHER")
    web.reply = httpx.Response(200, text=GOOD)
    assert len(c.get()["rows"]) == 2 and len(web.calls) == 2


def test_yesterdays_calendar_stays_up_when_todays_fails(web):
    c = earnings.Calendar()
    c.get()
    c.at -= 86400
    c.tried = 0
    web.reply = httpx.Response(500)
    out = c.get()
    assert len(out["rows"]) == 2 and out["error"] and out["at"] == c.at


def test_without_a_key_it_asks_for_one_and_sends_nothing(web):
    keys.delete(earnings.KEY)
    assert earnings.Calendar().get()["needs_key"] and not web.calls


def test_the_demo_makes_up_weekdays_and_leaves_out_funds(client, web):
    out = client.get("/api/earnings").json()
    names = {r["symbol"] for r in out["rows"]}
    assert "AAPL" in names and "SPY" not in names and "GLD" not in names and not web.calls and "Made-up" in out["note"]
    assert all(dt.date.fromisoformat(r["date"]).weekday() < 5 for r in out["rows"])
    assert earnings.made_up([Listing(symbol="AAPL", name="Apple Inc.")], SOON)[0].date >= SOON
