"""Limits for real money: what they refuse, what they ask for, and that they leave everything else alone."""
import pandas as pd
import pytest
from conftest import bars
from fake_opend import PAPER, REAL, STOP, FakeOpenD, byhand
from fastapi.testclient import TestClient

from trader import alerts, broker, company, db, guard, market, suggestions
from trader.app import app
from trader.errors import TraderError

PAPER, REAL = str(PAPER), str(REAL)
WEDNESDAY = pd.Timestamp("2024-03-06 16:00", tz="UTC").timestamp()  # 11:00 in New York


class World:
    """An account of RM100,000, a dollar at RM4, and shares that closed at 100 every day before today."""

    def __init__(self, monkeypatch, opend):
        self.opend, self.now, self.closes = opend, WEDNESDAY, {}
        opend.worth = 100_000
        monkeypatch.setattr(db, "now", lambda: self.now)
        monkeypatch.setattr(market, "candles", self.candles)
        self.set(100.0)

    def set(self, price, code="AAPL"):
        self.opend.quotes = {**self.opend.quotes, code: (price, 100.0)}

    def candles(self, symbol, interval):
        rate, day = symbol == "MYR=X", pd.Timestamp(self.now, unit="s", tz="UTC").normalize()
        closes = [4.0] * 5 if rate else self.closes.get(symbol, [100.0] * 20)
        return bars([(c,) * 4 for c in closes], day - pd.Timedelta(days=len(closes))), market.Instrument(symbol, symbol, "USD", "UTC", "stock", "Test", "")

    def holds(self, code, qty, price=100.0):
        self.opend.positions.append((code, 2, qty))
        self.set(price, code)


@pytest.fixture
def w(monkeypatch):
    monkeypatch.setattr(broker, "_link", broker.Link())
    server = FakeOpenD()
    broker.configure(on=True, port=server.port, real=True, largest=1e9)
    yield World(monkeypatch, server)
    broker._link.close()
    server.close()


def buy(qty=10, stop=95, price=100, account=REAL, symbol="AAPL"):
    return broker.create(account, symbol, "buy", "limit", qty, price, stop)


def percents(t):
    return {r["name"]: round(r["percent"], 2) for r in guard.review(t["id"])["rows"]}


def test_risk_per_trade(w):
    assert percents(buy(50))["Risk of this trade"] == 1  # 50 x 5 dollars x RM4 is RM1,000
    with pytest.raises(guard.Refused, match=r"could lose 1\.02% .* RM1,020\. Your limit is 1% per trade\. .* Up to 50 shares would fit"):
        buy(51)
    broker.configure(risk_trade=2, risk_share=30)
    assert buy(51)["status"] == "waiting"


def test_share_of_the_account_counts_what_is_held_and_on_its_way(w):
    w.holds("AAPL", 25)
    byhand(w.opend, "BUY", "AAPL", 20, 100, open=True)
    assert percents(buy(5, 99))["Share of the account in AAPL"] == 20
    with pytest.raises(TraderError, match="20.4% of the account in AAPL"):
        buy(6, 99)
    w.set(100, "MSFT")
    assert buy(6, 99, symbol="MSFT")["status"] == "waiting"


def test_paper_trading_has_no_limits(w):
    t = broker.approve(buy(100_000, None, account=PAPER)["id"])
    assert t["status"] == "filled"


def test_open_risk_adds_up_every_stop_loss(w):
    broker.configure(risk_share=100)
    w.holds("MSFT", 100)
    w.opend.orders.append((w.opend.common.Order(trdSide=2, orderType=STOP, orderStatus=5, orderID=1, orderIDEx="S", code="MSFT", name="MSFT", qty=60, price=0, createTime="2024-03-01 10:00:00",
                                               updateTime="2024-03-01 10:00:00", fillQty=0, auxPrice=80, secMarket=2, currency=2, trdMarket=2), True))
    t = buy(10)
    assert percents(t)["Open risk"] == 5  # 60 x 20 and 10 x 5 dollars
    assert "RM16,000 in this account has no stop loss" in guard.review(t["id"])["notes"][0]
    with pytest.raises(TraderError, match="If every stop loss were hit at once"):
        buy(11)


def test_a_buy_without_a_stop_loss_needs_typing(w):
    t = buy(5, None)
    assert "no stop loss" in guard.review(t["id"])["accept"][0]
    for typed in (None, "", "yes"):
        with pytest.raises(TraderError, match="I accept the risk"):
            broker.approve(t["id"], typed, True)
    assert not w.opend.placed
    assert broker.approve(t["id"], " i accept  the risk ")["status"] == "filled"


def test_no_account_value_means_no_order(w):
    w.opend.worth = 0
    with pytest.raises(TraderError, match="didn't say what this account is worth"):
        buy()


def test_limits_are_checked_again_at_approval(w):
    t = buy(40)
    w.opend.worth = 50_000
    with pytest.raises(TraderError, match="limit is 1%"):
        broker.approve(t["id"])
    assert not w.opend.placed


def test_daily_limit_counts_trades_placed_by_hand(w):
    byhand(w.opend, "BUY", "TSLA", 100, 100)
    byhand(w.opend, "SELL", "TSLA", 100, 92)  # RM3,200 lost
    with pytest.raises(TraderError, match=r"today's loss limit of 3%"):
        buy()
    w.opend.worth = 10_000_000  # still so today, even when it recovers
    with pytest.raises(TraderError, match="today's loss limit"):
        buy()
    broker.configure(real_day_loss=4)
    assert buy()["status"] == "waiting"


def test_losses_count_what_is_still_held_from_the_close_before(w):
    w.holds("TSLA", 100, 98)
    w.closes["TSLA"] = [100.0] * 17 + [105.0] * 3  # closes of Sunday to Tuesday
    x = guard.overview(REAL)["losses"]
    assert (x["day"]["result"], x["week"]["result"]) == (pytest.approx(-7 * 400), pytest.approx(-7 * 400))
    w.closes["TSLA"] = [100.0] * 18 + [105.0] * 2
    x = guard.overview(REAL)["losses"]
    assert (x["day"]["result"], x["week"]["result"]) == (pytest.approx(-7 * 400), pytest.approx(-2 * 400))


def test_weekly_limit_lasts_until_monday(w):
    byhand(w.opend, "BUY", "TSLA", 100, 100, "2024-03-04 10:00:00")
    byhand(w.opend, "SELL", "TSLA", 100, 84, "2024-03-05 10:00:00")
    with pytest.raises(TraderError, match="this week's loss limit of 6%"):
        buy()
    w.now = pd.Timestamp("2024-03-10 23:00", tz="UTC").timestamp()
    with pytest.raises(TraderError, match="this week's"):
        buy()
    w.now += 7200
    assert buy()["status"] == "waiting"


def test_pause_after_three_losses_in_a_row(w):
    for n, price in enumerate((101, 99, 99)):
        byhand(w.opend, "BUY", "TSLA", 1, 100, f"2024-03-0{n + 4} 10:00:00")
        byhand(w.opend, "SELL", "TSLA", 1, price, f"2024-03-0{n + 4} 10:30:00")
    assert guard.overview(REAL)["losses"]["streak"] == {"count": 2, "limit": 3, "hit": False}
    byhand(w.opend, "BUY", "MSFT", 1, 100, "2024-03-06 10:31:00")
    byhand(w.opend, "SELL", "MSFT", 1, 99, "2024-03-06 10:32:00")
    with pytest.raises(TraderError, match="last 3 trades with real money lost"):
        buy()
    w.now += 86400
    assert buy()["status"] == "waiting"


def test_selling_is_never_held_back(w):
    w.holds("AAPL", 100)
    w.opend.worth = 0
    byhand(w.opend, "BUY", "TSLA", 100, 100)
    byhand(w.opend, "SELL", "TSLA", 100, 10)
    t = broker.create(REAL, "AAPL", "sell", "market", 100)
    assert broker.approve(t["id"])["status"] == "filled"


def test_closing_a_short_position_is_not_held_back(w):
    w.holds("AAPL", 100)
    w.opend.shorts = {"AAPL"}
    assert broker.approve(buy(100, None)["id"])["status"] == "filled"


def test_unknown_losses_are_said_and_need_typing(w, monkeypatch):
    def gone(*args):
        raise TraderError("Moomoo: Request frequency is too high")
    monkeypatch.setattr(broker, "past_orders", gone)
    t = buy()
    assert "couldn't check your loss limits" in guard.review(t["id"])["accept"][0] and "frequency" in guard.overview(REAL)["problem"]
    with pytest.raises(TraderError, match="couldn't check your loss limits"):
        broker.approve(t["id"], None, True)
    assert broker.approve(t["id"], guard.ACCEPT, True)["status"] == "filled"


def test_warnings_are_shown_and_the_notification_button_does_not_skip_them(w, monkeypatch):
    monkeypatch.setattr(company, "next_report", lambda s: {"day": "2024-03-08", "estimate": True})
    t = buy()
    w.set(103)
    buy()
    found = guard.review(t["id"])["warnings"]
    assert [f.split(" ")[0] for f in found] == ["AAPL", "The", "This"] and "in 2 days" in found[0] and "from 100 to 103" in found[1] and "waiting for your approval" in found[2]
    client, path, headers = TestClient(app, base_url="http://localhost"), f"/api/moomoo/tickets/{t['id']}/approve", {"origin": "http://localhost"}
    assert "Open the order in Trader" in client.post(path, headers=headers).json()["error"] and not w.opend.placed
    assert client.post(path, headers=headers, json={"seen": True}).json()["status"] == "filled"


def test_an_order_placed_in_moomoos_app_counts_as_a_duplicate(w):
    byhand(w.opend, "BUY", "AAPL", 7, 90, open=True)
    assert "already has an order to buy 7 AAPL" in guard.review(buy()["id"])["warnings"][0]


def test_reaching_a_limit_is_told_once_and_withdraws_buys(w):
    t = buy()
    w.holds("TSLA", 100, 90)
    guard.tick()
    guard._next = 0
    guard.tick()
    assert broker.ticket(t["id"])["status"] == "dismissed" and [e["title"] for e in alerts.events()] == ["Daily loss limit reached"]
    assert "RM4,000 (3.8%) today" in alerts.events()[0]["text"]


def test_the_assistants_size_fits_the_limits(w):
    s = suggestions.save("AAPL", "buy", "limit", "r", 100, 95, 120, risk_percent=5, moomoo_account_id=REAL)
    w.opend.worth = 20_000
    p = suggestions.get(s["id"])["plan"]
    assert p["qty"] == 9 and "limits for real money" in " ".join(p["notes"])
    assert suggestions.place(s["id"], f"m{REAL}", p["qty"], 100)["ticket"]["status"] == "waiting"


def test_settings(w):
    for bad in ({"risk_trade": 0}, {"risk_open": 101}, {"real_week_loss": 2}, {"loss_streak": 0}, {"risk_share": float("nan")}):
        with pytest.raises(TraderError):
            broker.configure(**bad)
    r = TestClient(app, base_url="http://localhost").put("/api/moomoo", json={"risk_trade": 0.5, "loss_streak": 4}).json()
    assert (r["risk_trade"], r["loss_streak"], r["risk_share"]) == (0.5, 4, 20)
