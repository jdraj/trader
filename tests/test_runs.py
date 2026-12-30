"""Strategies on Moomoo: what they write, what they may sell, and what stops them."""
import pandas as pd
import pytest
from conftest import bars
from fake_opend import PAPER, REAL, STOP, FakeOpenD, byhand
from fastapi.testclient import TestClient

from trader import alerts, broker, db, live, market, runs, strategies
from trader.app import app
from trader.errors import TraderError

PAPER, REAL = str(PAPER), str(REAL)


def close_is(op, value):
    return {"conditions": [{"left": {"kind": "price", "field": "close"}, "op": op, "right": {"kind": "number", "value": value}}]}


SPEC = {"entry": close_is("above", 105), "exit": close_is("below", 95), "stop": {"type": "percent", "value": 10}, "target": {"type": "percent", "value": 20}}


class World:
    """Daily bars at Moomoo's stand-in, with a clock and a price that tests move by hand."""

    def __init__(self, monkeypatch, opend):
        self.opend, self.days, self.price = opend, [100.0] * 20, 100.0
        self.now = pd.Timestamp("2024-03-06 15:00", tz="UTC").timestamp()
        monkeypatch.setattr(db, "now", lambda: self.now)
        monkeypatch.setattr(market, "candles", self.candles)
        monkeypatch.setattr(live, "tick", lambda s: None)
        monkeypatch.setattr(runs.time, "sleep", lambda s: None)
        self.set(100.0)

    def set(self, price):
        self.price = price
        self.opend.quotes = {"AAPL": (price, 100.0)}

    def candles(self, symbol, interval):
        info = market.Instrument(symbol, symbol, "USD", "UTC", "stock", "Test", "")
        if symbol == "MYR=X":
            return bars([(4,) * 4] * 3), info
        if interval == "1m":
            return bars([(self.price,) * 4]), info
        days = [*self.days, self.price]
        end = pd.Timestamp(self.now, unit="s", tz="UTC").normalize()
        return bars([(c,) * 4 for c in days], end - pd.Timedelta(days=len(days) - 1)), info

    def next_day(self, close, price=None):
        """Today closes, and tomorrow begins."""
        self.days.append(close)
        self.now += 86400
        self.set(price or close)
        return self.look()

    def look(self, wait=15):
        self.now += wait
        broker.tick()
        runs.tick()
        waiting = broker.tickets("waiting")
        return waiting[0] if waiting else None


@pytest.fixture
def w(monkeypatch):
    monkeypatch.setattr(broker, "_link", broker.Link())
    server = FakeOpenD()
    server.worth = 10_000_000
    broker.configure(on=True, port=server.port, real=True, largest=100_000, day_loss=1e6)
    yield World(monkeypatch, server)
    broker._link.close()
    server.close()


def start(account=PAPER, budget=1100, **change):
    s = strategies.save("Breakout", strategies.parse({**SPEC, **change}), "you")
    return runs.start(s["id"], account, "AAPL", "1d", budget)


def titles():
    return [e["title"] for e in alerts.events()][::-1]


def run():
    return runs.listing()[0]


def test_signal_writes_an_order_and_nothing_is_sent_without_approval(w):
    start()
    assert w.look() is None and run()["message"] == "Waiting for the next bar to close"
    t = w.next_day(110)
    assert (t["side"], t["qty"], t["type"], t["watch_stop"], t["stop_loss"], t["target"]) == ("buy", 9, "market", 99, None, 132)
    assert not w.opend.placed and titles() == ["Buy 9 AAPL?"] and "stop loss 99" in alerts.events()[0]["text"]
    assert alerts.events()[0]["ticket_id"] == t["id"]
    assert w.look()["id"] == t["id"]  # not written twice
    broker.approve(t["id"])
    w.look()
    assert len(w.opend.placed) == 1 and run()["held"] == 9 and run()["message"] == "Holding 9 shares"
    assert w.next_day(112) is None and run()["message"] == "Holding 9 shares" and run()["result"] == 18


def test_exit_signal_sells_only_what_the_strategy_bought(w):
    w.opend.positions = [("AAPL", 2, 50)]  # the user's own
    start()
    broker.approve(w.next_day(110)["id"])
    t = w.next_day(94, 100)
    assert (t["side"], t["qty"], t["why"]) == ("sell", 9, "signal")
    broker.approve(t["id"])
    w.look()
    assert run()["held"] == 0 and sum(p[2] for p in w.opend.positions) == 50 and run()["result"] == -90


def test_unapproved_buy_gives_way_to_the_next_bar(w):
    start()
    first = w.next_day(110)
    second = w.next_day(111)
    assert second["id"] != first["id"] and broker.ticket(first["id"])["status"] == "expired"
    assert w.next_day(100) is None


def test_dismissed_signal_is_not_repeated_until_a_new_one(w):
    start()
    broker.dismiss(w.next_day(110)["id"])
    assert w.next_day(111) is None and "dismissed" in run()["message"]
    assert w.next_day(100) is None
    assert w.next_day(110)["side"] == "buy"


def test_paper_stop_loss_is_watched_even_after_stopping(w):
    r = start()
    broker.approve(w.next_day(110)["id"])
    w.look()
    assert runs.stop(r["id"]) == 1
    w.set(99.5)
    assert w.look() is None
    w.set(98)
    t = w.look()
    assert (t["side"], t["qty"], t["why"]) == ("sell", 9, "stop") and titles()[-1] == "Sell 9 AAPL?"
    broker.dismiss(t["id"])
    assert w.look() is None  # the user said no


def test_take_profit(w):
    start()
    broker.approve(w.next_day(110)["id"])
    w.set(133)
    assert w.look()["why"] == "target"


def test_real_stop_loss_sits_at_moomoo_and_makes_way_for_a_sale(w):
    start(REAL)
    t = w.next_day(110)
    assert t["stop_loss"] == 99 and titles()[-1] == "Real money: buy 9 AAPL?"
    broker.approve(t["id"])
    assert broker.ticket(t["id"])["stop_state"] == "placed" and [p.orderType for p in w.opend.placed][-1] == STOP
    sell = w.next_day(94, 101)
    assert w.look()["id"] == sell["id"] and w.opend.orders[1][0].orderStatus == 5  # still protected while waiting
    broker.approve(sell["id"])
    w.look()
    assert w.opend.orders[1][0].orderStatus == 15 and not w.opend.positions and broker.ticket(t["id"])["stop_state"] is None
    assert run()["held"] == 0


def test_stop_loss_comes_back_when_the_sale_fails(w):
    start(REAL)
    buy = w.next_day(110)
    broker.approve(buy["id"])
    sell = w.next_day(94, 101)
    w.opend.reject = "Market is halted"
    assert broker.approve(sell["id"])["status"] == "failed" and broker.ticket(buy["id"])["stop_state"] == "released"
    assert broker.stops_to_place() == 1
    w.opend.reject = None
    w.look()
    w.look()
    assert broker.ticket(buy["id"])["stop_state"] == "placed"
    stops = [o for o, _ in w.opend.orders if o.orderType == STOP]
    assert [o.orderStatus for o in stops] == [15, 5] and stops[0].remark != stops[1].remark


def test_stop_loss_filled_or_cancelled_at_moomoo_is_noticed(w):
    start(REAL)
    buy = w.next_day(110)
    broker.approve(buy["id"])
    w.opend.stop_fills(98.5)
    w.look()
    assert run()["held"] == 0 and titles()[-1] == "Stop loss sold 9 AAPL" and broker.ticket(buy["id"])["stop_state"] == "filled"
    w.next_day(100)
    again = w.next_day(110)
    broker.approve(again["id"])
    w.look()
    broker.cancel(REAL, broker.ticket(again["id"])["stop_order_id"])
    w.look()
    assert titles()[-1] == "No stop loss for AAPL" and broker.ticket(again["id"])["stop_state"] == "gone" and run()["held"] == 9


def test_part_of_the_stop_loss_fills_then_the_rest_is_protected_again(w):
    start(REAL)
    buy = w.next_day(110)
    broker.approve(buy["id"])
    w.opend.stop_fills(98.5, 4)
    w.look()
    w.look()
    assert run()["held"] == 5 and broker.ticket(buy["id"])["stop_state"] == "placed" and w.opend.placed[-1].qty == 5


def test_shares_sold_in_the_moomoo_app(w):
    start()
    broker.approve(w.next_day(110)["id"])
    w.opend.positions = []
    w.look(300)
    assert run()["held"] == 9  # could be a slow answer
    w.look(300)
    assert run()["held"] == 0 and "outside" in run()["message"]


def test_daily_loss_limit_stops_buying_but_not_the_stop_loss(w):
    start()
    broker.approve(w.next_day(110)["id"])
    broker.configure(day_loss=300)
    w.set(103)  # 7 x 9 shares x RM4 is RM252
    w.look()
    assert run()["active"] and runs.day()["paper"]["result"] == -252
    w.set(101)
    w.look()
    assert not run()["active"] and "loss limit" in run()["message"] and titles()[-1] == "Daily loss limit reached"
    with pytest.raises(TraderError, match="loss limit"):
        broker.create(PAPER, "AAPL", "buy", "market", 1)
    with pytest.raises(TraderError, match="loss limit"):
        start()
    w.set(98)
    assert w.look()["why"] == "stop"
    w.now += 86400
    assert broker.create(PAPER, "AAPL", "buy", "market", 1)["status"] == "waiting"


def test_the_loss_limit_counts_from_yesterdays_close(w):
    start()
    broker.approve(w.next_day(110)["id"])
    w.next_day(120, 118)
    assert runs.day()["paper"]["result"] == pytest.approx(-2 * 9 * 4)
    broker.configure(day_loss=50)
    w.look()
    assert not run()["active"]
    broker.configure(day_loss=5000)  # raising it is the way to go on today
    start()


def test_stop_everything(w):
    w.opend.fill = False
    start(REAL)
    t = w.next_day(110)
    broker.approve(t["id"])
    mine = broker.create(REAL, "AAPL", "buy", "limit", 1, 90, 85)
    s = strategies.save("Paper", strategies.parse(SPEC), "you")
    runs.start(s["id"], PAPER, "AAPL", "1d", 1100)
    paper = broker.create(PAPER, "AAPL", "buy", "limit", 1, 90)
    other = broker.approve(broker.create(PAPER, "AAPL", "buy", "limit", 2, 90)["id"])
    byhand(w.opend, "BUY", "AAPL", 3, 95, open=True)  # in Moomoo's own app
    byhand(w.opend, "SELL", "MSFT", 3, 95, open=True)
    client = TestClient(app, base_url="http://localhost")
    assert client.get("/api/busy").json()["real"]
    r = client.post("/api/stop-everything").json()
    assert r == {"strategies": 1, "withdrawn": 1, "cancelled": 2, "problems": []}
    assert broker.ticket(mine["id"])["status"] == "dismissed" and [o.orderStatus for o, _ in w.opend.orders] == [15, 5, 15, 5]
    assert broker.ticket(paper["id"])["status"] == "waiting"
    w.look()
    assert broker.ticket(t["id"])["status"] == "cancelled" and broker.ticket(other["id"])["status"] == "sent"
    assert {r["env"]: r["active"] for r in runs.listing()} == {"real": False, "paper": True}


def test_stop_everything_keeps_a_buy_that_closes_a_short_and_says_when_moomoo_is_gone(w):
    w.opend.positions, w.opend.shorts = [("TSLA", 2, 5)], {"TSLA"}
    byhand(w.opend, "BUY", "TSLA", 5, 120, open=True)
    assert runs.stop_everything()["cancelled"] == 0 and w.opend.orders[0][0].orderStatus == 5
    broker.configure(port=1)
    assert "isn't running" in runs.stop_everything()["problems"][0]


def test_a_signal_beyond_the_real_money_limits_is_skipped_until_the_next_bar(w):
    broker.configure(risk_trade=0.0001)
    start(REAL)
    assert w.next_day(110) is None and run()["message"].startswith("Buy signal, but skipped.") and titles() == ["Skipped a buy signal for AAPL"]
    w.look()
    assert len(titles()) == 1
    broker.configure(risk_trade=1)
    assert w.next_day(111)["side"] == "buy"


def test_what_cannot_run(w):
    s = strategies.save("Short", strategies.parse({**SPEC, "direction": "short"}), "you")
    with pytest.raises(TraderError, match="sells short"):
        runs.start(s["id"], PAPER, "AAPL", "1d", 1000)
    ok = strategies.save("Long", strategies.parse(SPEC), "you")["id"]
    for args, says in ((("AAPL", "5m", 1000), "15 minutes"), (("AAPL", "1d", 0), "how much money"), (("1155.KL", "1d", 1000), "can't trade"), (("BTC-USD", "1d", 1000), "can't be traded")):
        with pytest.raises(TraderError, match=says):
            runs.start(ok, PAPER, *args)
    with pytest.raises(TraderError, match="limit of RM"):
        runs.start(ok, REAL, "AAPL", "1d", 90_000)
    start()
    with pytest.raises(TraderError, match="already trades"):
        start()


def test_no_real_money_on_malaysian_shares(w, monkeypatch):
    with pytest.raises(TraderError, match="Moomoo app"):
        runs.start(strategies.save("Test", strategies.parse(SPEC), "you")["id"], REAL, "1155.KL", "1d", 1000)
    start(REAL)
    db.run("UPDATE runs SET symbol='1155.KL'")  # as started by an older version
    w.look()
    assert not run()["active"] and "Moomoo app" in run()["message"] and titles() == ["Stopped Breakout on 1155.KL"]
    start()
    db.run("UPDATE runs SET symbol='1155.KL' WHERE env='paper'")
    assert broker.by_hand("1155.KL", False) is None and db.row("SELECT active FROM runs WHERE env='paper'")["active"]


def test_too_little_money_for_one_share(w):
    start(budget=50)
    assert w.next_day(110) is None and "isn't enough" in run()["message"]


def test_a_lost_connection_is_shown_until_it_is_back(w):
    start()
    broker.configure(port=1)
    w.look()
    assert run()["message"].startswith("Waiting for Moomoo")
    broker.configure(port=w.opend.port)
    w.look()
    assert run()["message"] == "Waiting for the next bar to close" and w.next_day(110)


def test_price_steps():
    for price, currency, expected in ((99.999, "USD", 99.99), (0.5678, "USD", 0.5678), (1.239, "MYR", 1.23), (0.877, "MYR", 0.875), (10.03, "MYR", 10.02), (33.37, "HKD", 33.3), (412.35, "HKD", 412.2)):
        assert runs.round_price(price, currency) == pytest.approx(expected)


def test_tables_of_an_earlier_version_get_the_new_columns(tmp_path):
    import sqlite3
    c = sqlite3.connect(tmp_path / "trader.db")
    c.executescript("CREATE TABLE alert_events(id INTEGER PRIMARY KEY AUTOINCREMENT, alert_id INTEGER, kind TEXT NOT NULL, symbol TEXT, title TEXT NOT NULL, text TEXT NOT NULL, url TEXT, created REAL NOT NULL, seen INTEGER NOT NULL DEFAULT 0);"
                    "INSERT INTO alert_events(kind,title,text,created) VALUES('price','Old','',1);")
    c.close()
    alerts.tell("New", "", "order", ticket_id=3)
    assert [e["ticket_id"] for e in alerts.events()] == [3, None]


def moomoo_days(w, closes):
    end = pd.Timestamp(w.now, unit="s", tz="UTC").normalize()
    w.opend.history = {"AAPL": [(f"{end - pd.Timedelta(days=len(closes) - 1 - i):%Y-%m-%d} 00:00:00", c) for i, c in enumerate(closes)]}
    broker._history.clear()


def test_signals_use_moomoos_prices_when_the_account_has_them(w):
    moomoo_days(w, [100] * 20)
    start()
    assert run()["prices"] == "Moomoo"
    w.now += 86400
    moomoo_days(w, [100] * 19 + [110, 110])  # Yahoo still says 100, which is no signal
    assert w.look()["side"] == "buy"


def test_yahoo_is_used_when_moomoo_refuses_but_not_when_it_is_briefly_gone(w):
    start()
    assert run()["prices"] == "Yahoo Finance"
    broker._refused.clear()
    w.opend.history_error = "Request frequency is too high"
    w.days.append(110)
    w.now += 86400
    assert w.look() is None and "frequency" in run()["message"]
    w.opend.history_error = "History K-line quota is used up"
    assert w.look()["side"] == "buy" and run()["prices"] == "Yahoo Finance"


def test_moomoo_bars_are_named_by_when_they_start(w):
    ends = ["10:30", "11:30", "12:30", "13:30", "14:30", "15:30", "16:00"]
    starts = ["09:30", "10:30", "11:30", "12:30", "13:30", "14:30", "15:30"]
    for given in (ends, starts):
        w.opend.history = {"AAPL": [(f"2024-03-0{d} {t}:00", 100 + d) for d in (4, 5) for t in given]}
        broker._history.clear()
        f = broker.history("AAPL", "1h")
        assert [f"{x:%H:%M}" for x in f.index[:7]] == starts and str(f.index.tz) == "America/New_York" and list(f.columns) == market.COLUMNS
    w.opend.history = {"AAPL": [("2024-02-23 00:00:00", 1), ("2024-03-01 00:00:00", 2)]}
    assert [f"{x:%a %d}" for x in broker.history("AAPL", "1wk").index] == ["Mon 19", "Mon 26"]
    assert broker.history("AAPL", "1m") is None
