"""The market scanner."""
import httpx
import pytest

from countersign import scan
from countersign.broker.alpaca import AlpacaAdapter
from countersign.broker.base import BrokerError
from countersign.broker.schwab import SchwabAdapter
from countersign.types import Listing, Quote


def row(s, last, change, volume=1e6, name=""):
    return Listing(symbol=s, name=name), Quote(symbol=s, last=last, change_pct=change, volume=volume)


ROWS = [row("UP", 10, 8), row("DOWN", 50, -6, 9e6), row("FLAT", 100, 0.1, 5e6), row("PENNY", 0.4, 90), row("THIN", 20, 12, 900),
        row("BLANK", None, None), row("NOVOL", 20, 5, None)]


@pytest.mark.parametrize("f, want", [
    ({}, ["PENNY", "THIN", "UP", "NOVOL", "FLAT", "DOWN"]),
    ({"min_price": 5, "min_change": 3, "min_volume": 500_000}, ["UP"]),
    ({"max_change": -3, "sort": "down"}, ["DOWN"]),
    ({"sort": "volume", "min_volume": 5e6}, ["DOWN", "FLAT"]),
    ({"max_price": 10, "min_change": 8}, ["PENNY", "UP"]),              # the edges count
])
def test_filters(f, want):
    out = scan.run(ROWS, scan.Filters(**f))
    assert [r["symbol"] for r in out["rows"]] == want and out["matched"] == len(want) and out["scanned"] == 6


def test_it_shows_the_top_rows_but_counts_them_all():
    out = scan.run([row(f"A{i}", 10, i) for i in range(150)], scan.Filters())
    assert len(out["rows"]) == 100 and out["matched"] == 150 and out["rows"][0]["change_pct"] == 149


def test_ordinary_shares_only():
    ok = lambda s, n="": bool(scan.ordinary(Listing(symbol=s, name=n)))  # noqa: E731
    assert ok("BRK.B") and ok("PFBC", "Preferred Bank") and ok("PFF", "iShares Preferred ETF") and ok("GOOGL", "Alphabet Class A")
    assert not ok("FGIWW", "FG Acquisition Corp. Warrant") and not ok("AGNCN", "AGNC Preferred Stock") and not ok("KKR.PRD") and not ok("BAC$B")


def test_nasdaq_file_drops_test_issues_and_the_footer():
    text = "\n".join(["Nasdaq Traded|Symbol|Security Name|Listing Exchange|Market Category|ETF|Round Lot Size|Test Issue|Financial Status",
                      "Y|A|Agilent|N| |N|100|N||A", "Y|ZTEST|Test Stk|F| |N|40|Y||ZTEST", "N|OLD|Gone|N| |N|100|N||OLD", "File Creation Time: 1222|||||"])
    assert [x.symbol for x in scan.parse_listed(text)] == ["A"]
    with pytest.raises(BrokerError):
        scan.parse_listed("<html>down for maintenance</html>")


def snap(price, trade, bar, close, prev, volume=1000):
    return {"latestTrade": {"p": price, "t": trade}, "dailyBar": {"t": bar, "o": 1, "h": 1, "l": 1, "c": close, "v": volume}, "prevDailyBar": {"c": prev}}


def alpaca(snaps, seen=None):
    def reply(r):
        if r.url.path == "/v2/assets":
            return httpx.Response(200, json=[{"symbol": s, "name": s, "tradable": True, "exchange": "OTC" if s == "OTCO" else "NYSE"} for s in snaps])
        if seen is not None:
            seen.append(dict(r.url.params))
        return httpx.Response(200, json={s: snaps[s] for s in r.url.params["symbols"].split(",")})
    return AlpacaAdapter(client=httpx.Client(transport=httpx.MockTransport(reply)))


def test_alpaca_scans_the_full_market_feed_and_skips_stocks_that_have_not_traded_today():
    seen = []
    a = alpaca({"NEW": snap(99, "2026-12-22T22:00:00.123456789Z", "2026-12-22T05:00:00Z", 11, 10), "OTCO": snap(9, "2026-12-22T18:00:00Z", "2026-12-22T05:00:00Z", 9, 1),
                "OLD": snap(9, "2026-12-18T18:00:00Z", "2026-12-18T05:00:00Z", 9, 5)}, seen)
    rows = a.market()
    assert [x.symbol for x, _ in rows] == ["NEW"] and (rows[0][1].last, rows[0][1].change_pct) == (11, pytest.approx(10))      # not the 99 after the close
    assert {p["feed"] for p in seen} == {"delayed_sip"} and not any("OTCO" in p["symbols"] for p in seen)


def test_schwab_asks_for_the_listed_symbols_in_batches(monkeypatch):
    names = [Listing(symbol=s) for s in ["BRK.B", *(f"{a}{b}{c}" for a in "ABCDEFGHIJ" for b in "ABCDEFGHIJ" for c in "ABCDEF")]]
    monkeypatch.setattr(scan, "listed", lambda: names)
    sizes = []

    class Client:
        def get_quotes(self, symbols):
            sizes.append(len(symbols))
            return httpx.Response(200, json={s: {
                "quote": {"lastPrice": 99, "netPercentChange": 900, "totalVolume": 7},
                "regular": {"regularMarketLastPrice": 5, "regularMarketPercentChange": 1, "regularMarketTradeTime": 1797973802340 - (s == "AAB") * 5 * 86400000}}
                for s in symbols if s != "AAA"})
    rows = SchwabAdapter(client=Client()).market()
    assert sorted(sizes) == [101, 500] and len(rows) == 599 and rows[0][0].symbol == "BRK.B"
    assert (rows[0][1].last, rows[0][1].change_pct, rows[0][1].volume) == (5, 1, 7)          # not the stray trade after the close


def test_one_download_serves_a_minute_of_scans(client, fake, monkeypatch):
    calls, real = [], fake.market
    monkeypatch.setattr(fake, "market", lambda: calls.append(1) or real())
    a, b = client.post("/api/scan", json={}).json(), client.post("/api/scan", json={"sort": "volume"}).json()
    assert len(calls) == 1 and a["at"] == b["at"] and a["scanned"] == 40 and "made-up" in a["note"]
    assert client.post("/api/scan", json={"sort": "best"}).status_code == 422
