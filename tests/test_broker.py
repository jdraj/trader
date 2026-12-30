import pytest
from conftest import bars
from fake_opend import PAPER, REAL, STOP, FakeOpenD
from fastapi.testclient import TestClient

from trader import broker, db, market
from trader.ai import tools
from trader.errors import TraderError
from trader.guard import ACCEPT

PAPER, REAL = str(PAPER), str(REAL)


@pytest.fixture
def opend(monkeypatch):
    prices = {"AAPL": 100.0, "1155.KL": 10.0, "0700.HK": 400.0, "MYR=X": 4.0}

    def candles(symbol, interval):
        p = prices[symbol]
        return bars([(p,) * 4] * 3), market.Instrument(symbol, symbol, "USD", "UTC", "stock", "Test", "")
    monkeypatch.setattr(market, "candles", candles)
    monkeypatch.setattr(broker, "_link", broker.Link())
    server = FakeOpenD()
    server.prices, server.worth = prices, 200_000
    broker.configure(on=True, port=server.port)
    yield server
    broker._link.close()
    server.close()


def buy(account=PAPER, **kw):
    return broker.create(**{"account_id": account, "symbol": "AAPL", "side": "buy", "type": "limit", "qty": 4, "price": 100, **kw})


def test_symbols():
    for ours, theirs in (("AAPL", "US.AAPL"), ("BRK-B", "US.BRK.B"), ("0700.HK", "HK.00700"), ("1155.KL", "MY.1155"), ("D05.SI", "SG.D05")):
        assert broker.code_for(ours) == theirs and broker.symbol_for(theirs) == ours
    for bad in ("BTC-USD", "MYR=X", "DEMO:TREND", "^GSPC"):
        with pytest.raises(TraderError):
            broker.code_for(bad)


def test_off_and_not_running():
    with pytest.raises(TraderError, match="switched off"):
        broker.account(PAPER)
    broker.configure(on=True, port=1)
    assert "isn't running" in broker.status()["message"]


def test_accounts(opend):
    s = broker.status()
    assert s["connected"] and [(a["id"], a["real"], a["currency"]) for a in s["accounts"]] == [(PAPER, False, "USD"), (REAL, True, "MYR")]
    a = broker.account(REAL)
    assert a["label"].endswith("4321") and a["total"] == 200_000 and a["positions"] == []


def test_nothing_is_sent_before_approval_and_only_once_after(opend):
    t = buy()
    assert t["status"] == "waiting" and not opend.placed
    t = broker.approve(t["id"])
    assert (t["status"], t["filled"], t["order_id"]) == ("filled", 4, "X1")
    with pytest.raises(TraderError, match="no longer waiting"):
        broker.approve(t["id"])
    assert len(opend.placed) == 1
    a = broker.account(PAPER)
    assert a["positions"][0]["symbol"] == "AAPL" and a["positions"][0]["gain"] == 40 and not a["orders"][0]["open"]


def test_double_click_sends_one_order(opend, monkeypatch):
    t = buy()
    check = broker._check

    def second_click_wins(*args, **kw):
        check(*args, **kw)
        monkeypatch.setattr(broker, "_check", check)
        broker.approve(t["id"])
    monkeypatch.setattr(broker, "_check", second_click_wins)
    with pytest.raises(TraderError, match="already handled"):
        broker.approve(t["id"])
    assert len(opend.placed) == 1


def test_real_money_needs_the_switch_and_respects_the_limit(opend):
    with pytest.raises(TraderError, match="switched off"):
        buy(REAL)
    broker.configure(real=True)
    t = buy(REAL)  # 4 x 100 USD = RM1,600
    with pytest.raises(TraderError, match="above your limit"):
        buy(REAL, qty=6)
    broker.configure(real=False)
    with pytest.raises(TraderError, match="switched off"):
        broker.approve(t["id"])
    assert not opend.placed


def test_stop_loss_follows_the_fill(opend):
    broker.configure(real=True)
    opend.fill = False
    t = broker.approve(buy(REAL, stop_loss=90)["id"])
    assert (t["status"], t["stop_state"], len(opend.placed)) == ("sent", "waiting", 1)
    o = opend.orders[0][0]
    o.orderStatus, o.fillQty, o.fillAvgPrice = 11, 4, 100
    opend.positions.append(("AAPL", 2, 4))
    broker.tick()
    broker.tick()
    t, stop = broker.ticket(t["id"]), opend.placed[1]
    assert (t["status"], t["stop_state"], len(opend.placed)) == ("filled", "placed", 2)
    assert (stop.orderType, stop.auxPrice, stop.qty, stop.trdSide) == (STOP, 90, 4, 2)
    with pytest.raises(TraderError, match="Cancel them first"):  # the stop still covers these shares
        broker.create(REAL, "AAPL", "sell", "market", 4)
    broker.cancel(REAL, t["stop_order_id"])
    assert broker.create(REAL, "AAPL", "sell", "market", 4)["status"] == "waiting"


def test_failed_stop_loss_is_reported_and_can_be_retried(opend, monkeypatch):
    broker.configure(real=True)
    follow = broker.follow

    def refuse_stops(t):
        opend.reject = "Stop orders aren't supported"
        follow(t)
    monkeypatch.setattr(broker, "follow", refuse_stops)
    t = broker.approve(buy(REAL, stop_loss=90)["id"])
    assert t["status"] == "filled" and t["stop_state"] == "failed" and "aren't supported" in t["stop_message"]
    opend.reject = None
    assert broker.retry_stop(t["id"])["stop_state"] == "placed"


def test_lost_reply_is_looked_up_and_never_resent(opend, monkeypatch):
    from moomoo.common import open_context_base
    monkeypatch.setattr(open_context_base.ReqInfo, "wait", lambda self: self.event.wait(0.5) or self.set_result(
        open_context_base.PacketErr.Timeout, "Abnormal event timeout", None))
    opend.lose_reply = True
    t = broker.approve(buy()["id"])
    assert (t["status"], t["order_id"], len(opend.placed)) == ("filled", "X1", 1)


def test_locked_and_rejected(opend):
    broker.configure(real=True)
    opend.locked = True
    t = broker.approve(buy(REAL)["id"], ACCEPT)
    assert t["status"] == "failed" and "OpenD window" in t["message"]
    opend.reject = "Market is closed"
    t = broker.approve(buy()["id"])
    assert (t["status"], t["message"]) == ("failed", "Moomoo: Market is closed")


def test_market_order_stops_when_the_price_moved(opend):
    t = buy(type="market", price=None)
    opend.prices["AAPL"] = 105.0
    with pytest.raises(TraderError, match="moved from 100 to 105"):
        broker.approve(t["id"])
    assert not opend.placed and broker.approve(t["id"])["status"] == "filled"


def test_old_tickets_expire(opend, monkeypatch):
    t, now = buy(), db.now()
    monkeypatch.setattr(db, "now", lambda: now + 31 * 60)
    with pytest.raises(TraderError):
        broker.approve(t["id"])
    assert broker.ticket(t["id"])["status"] == "expired"


def test_bad_orders(opend):
    broker.configure(real=True, largest=1e9)
    for bad in ({"qty": 1.5}, {"qty": 0}, {"price": None}, {"price": float("nan")}, {"stop_loss": 90}, {"symbol": "1155.KL", "qty": 100},
                {"side": "sell"}, {"account": REAL, "stop_loss": 101}, {"account": REAL, "symbol": "1155.KL", "qty": 50}, {"account": "5"}):
        with pytest.raises(TraderError):
            buy(**bad)


def test_assistant_can_only_propose(opend):
    events = []
    result, bad = tools.call("propose_moomoo_order", {"account_id": PAPER, "symbol": "AAPL", "side": "buy", "qty": 4, "price": 100, "reason": "r"}, events.append)
    assert not bad and "not sent" in result["status"] and events == [{"type": "card", "card": {"ticket": result["id"]}}, {"type": "refresh", "what": "moomoo"}] and not opend.placed
    assert not [n for n in tools.TOOLS if "approve" in n]


def test_approval_needs_the_app(opend):
    from trader.app import app
    client, t = TestClient(app, base_url="http://127.0.0.1:8787"), buy()
    path = f"/api/moomoo/tickets/{t['id']}/approve"
    assert client.post(path).status_code == 400
    assert client.post(path, headers={"origin": "http://evil.example"}).status_code == 403
    assert not opend.placed
    assert client.post(path, headers={"origin": "http://127.0.0.1:8787"}).json()["status"] == "filled"


def test_stop_loss_waits_for_the_new_shares_to_show_up(opend, monkeypatch):
    broker.configure(real=True)
    opend.fill = False
    t = broker.approve(buy(REAL, stop_loss=90)["id"])
    o = opend.orders[0][0]
    o.orderStatus, o.fillQty, o.fillAvgPrice = 11, 4, 100
    broker.tick()
    assert broker.ticket(t["id"])["stop_state"] == "waiting"
    broker.configure(real=False)  # an approved stop loss still goes in after the switch is turned off
    opend.positions.append(("AAPL", 2, 4))
    broker.tick()
    assert broker.ticket(t["id"])["stop_state"] == "placed"


def test_stop_loss_gives_up_and_says_so_when_shares_are_gone(opend, monkeypatch):
    broker.configure(real=True)
    opend.fill = False
    t, now = broker.approve(buy(REAL, stop_loss=90)["id"]), db.now()
    o = opend.orders[0][0]
    o.orderStatus, o.fillQty, o.fillAvgPrice = 11, 4, 100
    broker.tick()
    monkeypatch.setattr(db, "now", lambda: now + 200)
    broker.tick()
    t = broker.ticket(t["id"])
    assert t["stop_state"] == "failed" and "You hold 0" in t["stop_message"] and len(opend.placed) == 1


def test_bursa_shares_with_real_money(opend):
    broker.configure(real=True)
    opend.positions.append(("1155", 71, 100))  # bought in the Moomoo app
    p = broker.account(REAL)["positions"][0]
    assert (p["symbol"], p["qty"], p["currency"]) == ("1155.KL", 100, "MYR")
    for side in ("buy", "sell"):
        with pytest.raises(TraderError, match="Moomoo app"):
            broker.create(REAL, "1155.KL", side, "limit", 100, 10)
    assert not broker.tickets() and not opend.placed


def test_bursa_orders_written_by_an_older_version_are_not_sent(opend, monkeypatch):
    broker.configure(real=True)
    opend.positions.append(("1155", 71, 100))
    with monkeypatch.context() as m:
        m.setattr(broker, "by_hand", lambda *a: None)
        t = broker.create(REAL, "1155.KL", "sell", "limit", 100, 11)
        bought = broker.create(REAL, "1155.KL", "buy", "limit", 100, 10, stop_loss=9)
    with pytest.raises(TraderError, match="Moomoo app"):
        broker.approve(t["id"], ACCEPT)
    assert broker.ticket(t["id"])["status"] == "waiting"
    db.run("UPDATE tickets SET status='filled', filled=100 WHERE id=?", (bought["id"],))
    broker.tick()
    b = broker.ticket(bought["id"])
    assert b["stop_state"] == "failed" and "Moomoo app" in b["stop_message"] and not opend.placed


def test_older_rows_get_moomoos_own_name():
    with db.connect() as c:
        for label in ("Moomoo paper, US", "Real account ending 1234"):
            c.execute("INSERT INTO runs(account,env,label,name,spec,symbol,currency,interval,budget,last_bar,created) VALUES('1','paper',?,'n','{}','AAPL','USD','1d',1,0,0)", (label,))
    for _ in range(2):  # a second start changes nothing more
        db._ready.clear()
        assert [r["label"] for r in db.rows("SELECT label FROM runs ORDER BY id")] == ["Moomoo Paper Trading, US", "Real account ending 1234"]
