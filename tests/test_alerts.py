from countersign import alerts
from countersign.types import Bar, Quote


class Market:
    def __init__(self, last):
        self.last = last

    def quotes(self, syms):
        return {s: Quote(symbol=s, last=self.last) for s in syms}

    def bars(self, sym, tf, days=None, ext=False):
        return [Bar(time=1000, open=10, high=10, low=10, close=10, volume=100),       # an old session
                Bar(time=100000, open=20, high=21, low=19, close=20, volume=100),
                Bar(time=100060, open=20, high=23, low=20, close=22, volume=300)]

    def orders(self, account=None):
        return []


def test_session_vwap_uses_the_latest_session():
    v = alerts.session_vwap(Market(0).bars("X", "1m"))
    assert round(v, 4) == round((20 * 100 + 65 / 3 * 300) / 400, 4)


def test_price_alert_fires_once_on_a_cross():
    alerts.add(alerts.NewAlert(symbol="SPY", kind="price", op="above", value=100))
    rows = alerts.list_alerts()
    assert alerts.check(rows, Market(99)) == []          # arms
    assert alerts.check(rows, Market(101))[0]["fired_price"] == 101
    assert alerts.check(rows, Market(99)) == [] and alerts.check(rows, Market(101)) == []


def test_vwap_alert():
    alerts.add(alerts.NewAlert(symbol="SPY", kind="vwap", op="cross"))
    rows = alerts.list_alerts()
    alerts.check(rows, Market(30))
    assert alerts.check(rows, Market(10))[0]["kind"] == "vwap"


def test_watcher_turns_fills_into_notices(fake):
    from countersign.order import approve
    from countersign.order.approve import Pending
    from countersign.types import OrderIntent
    got = []
    w = alerts.Watcher(fake, got.append, desktop_on=False)
    w.tick()
    intent = OrderIntent(text="buy 1 SPY", account="fake:DEMO-1", symbol="SPY", side="buy", qty=1)
    fake.place(approve.redeem(approve.hold(Pending(ticket_id="t", kind="new", account="fake:DEMO-1", intent=intent,
                                                   summary="", at=0))))
    w.tick()
    assert got and got[0]["kind"] == "fill" and got[0]["text"].startswith("Filled: buy 1 SPY")
