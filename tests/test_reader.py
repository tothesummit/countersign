"""The built-in reader is exact or it asks: a phrase it can't represent never becomes something close."""
import pathlib
import re

import pytest

from countersign import grammar
from countersign.model import reader
from countersign.model.compile import ModelSettings, compile_text

ACCTS = [{"id": "fake:DEMO-1", "label": "Demo individual"}, {"id": "fake:DEMO-2", "label": "Demo IRA"}]
README = (pathlib.Path(__file__).parent.parent / "README.md").read_text()


def go(text, accounts=ACCTS):
    return compile_text(text, accounts, ModelSettings(provider="stub"))


def drafted(text):
    out = go(text)
    assert not out["errors"] and not out["questions"], out
    return out["spec"] or out["order"]


def test_every_example_in_the_readme_compiles():
    table = README.split("| You type |")[1].split("\n\n")[0]
    said = re.findall(r"^\| `([^`]+)`", table, re.M)
    assert len(said) >= 4
    for text in said:
        drafted(text)


def test_what_the_readme_examples_mean():
    a = drafted("sell a third of my AAPL in the IRA if it closes below the 50-day")
    k = a["action"]["ticket"]
    assert a["trigger"] == {"type": "ma_close", "symbol": "AAPL", "ma": "sma", "length": 50, "op": "closes_below", "account": None}
    assert (k["account"], k["side"], k["quantity"]["kind"], round(k["quantity"]["value"], 2)) == ("fake:DEMO-2", "sell", "percent_of_position", 33.33)
    b = drafted("buy $2,000 of VTI in the IRA on the first of every month")
    assert b["trigger"]["month_day"] == 1 and not b["trigger"]["days"] and b["mode"] == "whenever"
    assert b["action"]["ticket"]["quantity"] == {"kind": "notional", "value": 2000} and b["caps"]["max_notional_per_fire"] == 2000
    c = drafted("if SPY closes below its 200-day, put 5% of the individual account into SGOV, at most $5,000")
    assert c["action"]["ticket"]["symbol"] == "SGOV" and c["action"]["ticket"]["quantity"] == {"kind": "percent_of_account", "value": 5}
    d = drafted("tell me if anything I own closes 8% below cost — don't sell")
    assert d["action"]["alert_only"] and d["trigger"]["symbol"] == "*" and d["trigger"]["pct"] == -8 and d["trigger"]["on_close"]


@pytest.mark.parametrize("text", [
    "sell a third of my AAPL in the pension if it closes below the 50-day",      # no such account
    "first monday of every month buy $200 of VTI in the IRA",
    "every other monday buy $200 of VTI in the IRA",
    "buy 10 NVDA in the IRA if SPY closes above 500 and QQQ closes above 400",
    "alert me if SPY or QQQ closes below 400",
    "alert me if SPY drops 8% this week",
    "alert me if SPY drops below its 50-day",
    "alert me unless SPY is above 500",
    "alert me if SPY doesn't close above 500",
    "buy 2 SPY 600 calls in the IRA",
    "buy 10 AAPL at 190 in the IRA",
    "buy 10 AAPL in the IRA before earnings",
    "buy 10 AAPL in the IRA and sell 5 MSFT",
    "buy 10 TSLA in the IRA if it rises above 300, at most $4,000, stop 280",
    "buy 10 TSLA in the IRA if it rises above 300, at most $4,000 twice a week",
    "short 10 TSLA in the IRA if it drops below 200",
    "sell 10 AAPL in the IRA with a trailing stop of 5%",
    "on the 31st of every month buy $50 of VTI in the IRA",
    "don't buy AAPL in the IRA if it closes below 200",
    "buy 10 AAPL in the IRA and the individual",
    "buy 5% AAPL in the IRA",
    "buy 1.5 AAPL in the IRA",
    "buy 10 AAPL",                                                          # two accounts
    "alert me at 3 every friday",
    "sell everything", "hello", "if", "$5",
])
def test_anything_it_cannot_say_exactly_is_a_question(text):
    out = go(text)
    assert out["questions"] and out["spec"] is None and out["order"] is None and not out["errors"], out


@pytest.mark.parametrize("extra", ["unless it rains", "twice", "tomorrow", "not", "except fridays", "or MSFT", "900", "slowly"])
@pytest.mark.parametrize("text", ["buy 10 AAPL limit 190 in the IRA", "sell half my VTI in the IRA if it closes below the 50-day",
                                  "alert me if NVDA rises above 140", "every monday at 10am buy $200 of VTI in the IRA"])
def test_one_unknown_word_stops_the_draft(text, extra):
    drafted(text)
    assert go(f"{text} {extra}")["questions"]
    assert go(f"{extra} {text}")["questions"]


@pytest.mark.parametrize("text,answers", [
    ("if SPY closes below its 200-day, put 20% of my account into SGOV", ["individual", "$20,000"]),
    ("sell AAPL if it closes below 150", ["half", "IRA"]),
    ("buy 10 AAPL if it closes above 200", ["IRA", "at most $3,000"]),
])
def test_answers_go_on_the_next_line(text, answers):
    for a in answers:
        assert go(text)["questions"]
        text += "\n" + a
    assert drafted(text)["prompt"] == text


def test_a_stop_protects_a_buy_and_is_the_order_on_a_sell():
    buy, sell = drafted("buy 10 AAPL limit 190 stop 180 target 220 in the IRA"), drafted("sell 10 AAPL stop 180 in the IRA")
    assert (buy["type"], buy["bracket_stop"], buy["bracket_target"], buy["stop"]) == ("limit", 180, 220, None)
    assert (sell["type"], sell["stop"], sell["bracket_stop"]) == ("stop", 180, None)


def test_lowercase_tickers_are_read_and_said():
    out = go("buy $1k of nvda in the ira")
    assert out["order"]["symbol"] == "NVDA" and out["order"]["notional"] == 1000 and any("NVDA" in a for a in out["assumptions"])


def test_accounts_go_by_the_words_that_tell_them_apart():
    accts = [{"id": "x:1", "label": "Broker Margin ····0001"}, {"id": "x:2", "label": "Broker Margin ····0002"}]
    assert go("buy 10 AAPL in 0002", accts)["order"]["account"] == "x:2"
    assert go("buy 10 AAPL in the margin account", accts)["questions"]


def test_a_model_cannot_name_an_account_you_do_not_have_or_rewrite_your_words():
    spec = reader.read("buy $200 of VTI in the IRA every monday", ACCTS)["spec"]
    import json
    doc = {"kind": "agent", "spec": spec | {"prompt": "something else"}}
    assert compile_text("my words", ACCTS, call=lambda p: json.dumps(doc))["spec"]["prompt"] == "my words"
    spec["action"]["ticket"]["account"] = "fake:NOPE"
    assert compile_text("my words", ACCTS, call=lambda p: json.dumps(doc | {"spec": spec}))["errors"]


def test_a_question_means_no_draft_and_no_retry():
    import json
    calls = []
    out = compile_text("x", ACCTS, call=lambda p: calls.append(p) or json.dumps({"kind": "agent", "spec": None, "questions": ["Which symbol?"]}))
    assert len(calls) == 1 and out["questions"] == ["Which symbol?"] and not out["errors"] and out["spec"] is None


def test_orders_are_sized_from_the_book(client, fake):
    say = lambda t: client.post("/api/compile", json={"text": t}).json()  # noqa: E731
    half = say("sell half my AAPL in the individual account")["order"]
    assert half["qty"] == 12 and half["account"] == "fake:DEMO-1"                      # half of 25, rounded down
    ask = fake.quotes(["AAPL"])["AAPL"].ask
    assert say("buy $2,000 of AAPL in the IRA")["order"]["qty"] == int(2000 // ask)
    assert say("buy $5 of AAPL in the IRA")["errors"] and say("sell half my NVDA in the IRA")["errors"]


def test_descriptions_read_as_english():
    said = lambda t: grammar.describe(grammar.validate(drafted(t))[0])  # noqa: E731
    assert said("tell me if anything I own closes 8% below cost").startswith("When anything you hold closes 8% below your cost, alert you")
    assert said("buy $2,000 of VTI in the IRA on the 1st of every month").startswith("On day 1 of every month (or the next weekday) at 10:00")
