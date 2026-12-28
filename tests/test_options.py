import math

import pandas as pd
import pytest
from conftest import bars
from fake_opend import PAPER, PAPER_OPTIONS, REAL, FakeOpenD
from fastapi.testclient import TestClient

from trader import app, broker, db, market, options, runs, strategies
from trader.ai import tools
from trader.errors import TraderError

PAPER, OPTIONS, REAL = str(PAPER), str(PAPER_OPTIONS), str(REAL)
CALL, PUT = "AAPL270115C00300000", "AAPL270115P00300000"
NOW = pd.Timestamp("2026-12-24 15:00", tz="UTC").timestamp()


def row(symbol, bid, ask, last, size="REGULAR"):
    return {"contractSymbol": symbol, "bid": bid, "ask": ask, "lastPrice": last, "volume": float("nan"), "openInterest": 10, "contractSize": size}


@pytest.fixture
def yahoo(monkeypatch):
    class Yahoo:
        now, asked = NOW, 0
        rows = [row(CALL, 9.9, 10.1, 9), row(PUT, 0, 0, 8.5), row("AAPL270115C00310000", 5, 5.2, 5), row("AAPL270115C00305000", 0, 0, 0),
                row("AAPL1270115C00300000", 1, 2, 1), row("AAPL270115C00200000", 1, 2, 1, "MINI")]

        def chain(self, symbol, expiry):
            self.asked += 1
            return {"share": {"regularMarketPrice": 300.0, "currency": "USD", "longName": "Apple Inc.", "marketState": "REGULAR"}, "rows": self.rows}
    y = Yahoo()
    monkeypatch.setattr(db, "now", lambda: y.now)
    monkeypatch.setattr(options, "_yahoo_dates", lambda s: ["2026-12-23", "2026-12-24", "2027-01-15"] if s == "AAPL" else [])
    monkeypatch.setattr(options, "_yahoo_chain", y.chain)
    monkeypatch.setattr(options, "_moomoo_after", 0.0)
    monkeypatch.setattr(options, "_next_look", 0.0)
    monkeypatch.setattr(market, "candles", lambda symbol, interval: (bars([({"MYR=X": 4.0, "^IRX": 4.0}[symbol],) * 4] * 3), None))
    options._cache.clear()
    return y


@pytest.fixture
def opend(yahoo, monkeypatch):
    monkeypatch.setattr(broker, "_link", broker.Link())
    server = FakeOpenD()
    server.options = True
    broker.configure(on=True, port=server.port)
    yield server
    broker._link.close()
    server.close()


def buy(account=OPTIONS, **kw):
    return broker.create(**{"account_id": account, "symbol": CALL, "side": "buy", "type": "limit", "qty": 2, "price": 10.1, **kw})


def test_names():
    assert options.parse(CALL) == {"underlying": "AAPL", "expiry": "2027-01-15", "kind": "call", "strike": 300}
    assert options.label("SPY270115P00612500") == "SPY 612.5 put, 15 Jan 2027"
    assert broker.code_for(CALL) == "US.AAPL270115C300000" and broker.symbol_for("US.AAPL270115C300000") == CALL
    assert broker.symbol_for("US.F270115C7500") == "F270115C00007500"
    assert options.parse("BRKB270115C00500000")["underlying"] == "BRK-B"
    assert options.parse("AAPL") is None and options.parse("AAPL279915C00300000") is None


def test_values_match_the_textbook():
    # Hull, Options, Futures and Other Derivatives: 42, 40, 10%, 20%, half a year
    assert options.value("call", 42, 40, 0.5, 0.1, 0.2) == pytest.approx(4.76, abs=0.01)
    assert options.value("put", 42, 40, 0.5, 0.1, 0.2) == pytest.approx(0.81, abs=0.01)
    assert options.implied("put", options.value("put", 42, 40, 0.5, 0.1, 0.35), 42, 40, 0.5, 0.1) == pytest.approx(0.35, abs=1e-6)
    assert options.value("call", 42, 40, 0, 0.1, 0.2) == 2 and options.implied("call", 0.5, 42, 40, 0.5, 0.1) is None
    call, put = (options.estimates(k, options.value(k, 100, 100, 1, 0, 0.2), 100, 100, 1, 0) for k in ("call", "put"))
    assert call["delta"] - put["delta"] == pytest.approx(1) and call["theta"] < 0 and put["theta"] < 0
    assert call["breakeven"] == pytest.approx(107.97, abs=0.01) and 0.25 < call["chance"] < 0.4 and 0.3 < put["chance"] < 0.45


def test_chain(yahoo):
    c = options.chain("AAPL")
    assert c["expiry"] == "2027-01-15" and [d["expiry"] for d in c["dates"]] == ["2026-12-24", "2027-01-15"] and c["days"] == 22
    assert [r["strike"] for r in c["rows"]] == [300, 305, 310]  # odd sizes are left out
    first, empty = c["rows"][0], c["rows"][1]["call"]
    assert first["call"]["price"] == pytest.approx(10) and first["call"]["volume"] is None and first["call"]["breakeven"] == pytest.approx(310)
    assert first["put"]["price"] == 8.5 and first["put"]["bid"] is None and first["put"]["breakeven"] == pytest.approx(291.5)
    assert empty["price"] is None and empty["iv"] is None
    options.chain(CALL)
    assert yahoo.asked == 1
    with pytest.raises(TraderError, match="end on"):
        options.chain("AAPL", "2027-01-16")
    for other in ("1155.KL", "BTC-USD", "MSFT"):
        with pytest.raises(TraderError):
            options.chain(other)


def test_moomoo_prices_when_the_plan_has_them(opend):
    names = [CALL, PUT, "AAPL270115C00310000", "AAPL270115C00305000"]
    assert options.chain("AAPL")["source"].startswith("Yahoo")
    opend.quotes = {broker.code_for(n)[3:]: (12.0, 11.0) for n in names}
    options._cache.clear()
    assert options.chain("AAPL")["source"].startswith("Yahoo")  # refused a moment ago, so not asked again yet
    options._cache.clear()
    options._moomoo_after = 0
    c = options.chain("AAPL")
    assert c["source"] == "Moomoo, live" and c["rows"][0]["call"]["ask"] == pytest.approx(12.1)
    assert broker.quote(CALL)["bid"] == pytest.approx(11.9)


def test_accounts_know_what_they_can_trade(opend):
    assert [(a["id"], a["shares"], a["options"]) for a in broker.accounts()] == [(PAPER, True, False), (OPTIONS, False, True), (REAL, True, True)]
    assert broker.accounts()[1]["label"] == "Moomoo Paper Trading options, US"
    with pytest.raises(TraderError, match="separate Paper Trading account"):
        buy(PAPER)
    with pytest.raises(TraderError, match="shares, not options"):
        rule = {"left": {"kind": "price", "field": "close"}, "op": "above", "right": {"kind": "number", "value": 1}}
        runs.start(strategies.save("Any", strategies.parse({"entry": {"conditions": [rule]}, "stop": {"type": "percent", "value": 5}}), "you")["id"], OPTIONS, "AAPL", "1d", 100)


def test_buy_then_sell_a_call(opend):
    t = buy()
    assert t["name"] == "AAPL 300 call, 15 Jan 2027" and t["multiplier"] == 100 and not opend.placed
    t = broker.approve(t["id"])
    sent = opend.placed[0]
    assert t["status"] == "filled" and sent.code == "AAPL270115C300000" and sent.qty == 2 and sent.price == 10.1
    assert broker.account(OPTIONS)["positions"][0]["symbol"] == CALL
    with pytest.raises(TraderError, match="hold 2 contracts of AAPL 300 call"):
        buy(side="sell", qty=3)
    assert broker.approve(buy(side="sell", price=9.9)["id"])["status"] == "filled"
    assert broker.account(OPTIONS)["positions"] == []
    with pytest.raises(TraderError, match="hold 0"):  # selling one you don't have could lose more than you have
        buy(side="sell", qty=1)


def test_order_rules(opend, yahoo):
    for change, said in (({"type": "market"}, "limit orders only"), ({"stop_loss": 5}, "don't take a stop loss"), ({"price": 1.234}, "two decimals"), ({"qty": 1.5}, "whole number of contracts")):
        with pytest.raises(TraderError, match=said):
            buy(**change)
    t = buy()
    yahoo.now = pd.Timestamp("2027-01-15 21:00", tz="UTC").timestamp()
    with pytest.raises(TraderError):
        broker.approve(t["id"])
    with pytest.raises(TraderError, match="has expired"):
        buy()
    assert not opend.placed


def test_real_money_needs_its_own_switch_and_counts_100_shares(opend):
    broker.configure(real=True, largest=5000)
    with pytest.raises(TraderError, match="Buying options with real money is switched off"):
        buy(REAL)
    broker.configure(real_options=True)
    with pytest.raises(TraderError, match="RM8,080"):
        buy(REAL)
    broker.configure(largest=9000)
    with pytest.raises(TraderError, match="could lose 89.8% of the account"):
        buy(REAL)
    opend.worth = 1_000_000
    t = buy(REAL)
    broker.configure(real_options=False)
    with pytest.raises(TraderError, match="switched off"):
        broker.approve(t["id"])
    opend.positions.append(("AAPL270115C300000", 2, 1))
    assert broker.approve(buy(REAL, side="sell", qty=1)["id"])["status"] == "filled"  # getting out is always possible


def test_a_late_fill_is_announced(opend):
    opend.fill = False
    broker.approve(buy()["id"])
    opend.orders[0][0].orderStatus, opend.orders[0][0].fillQty, opend.orders[0][0].fillAvgPrice = 11, 2, 10
    broker.tick()
    assert db.rows("SELECT title FROM alert_events") == [{"title": "Bought 2 contracts of AAPL 300 call, 15 Jan 2027"}]


def test_reminder_before_the_last_day(opend, yahoo):
    opend.positions.append(("AAPL270115C300000", 2, 2))
    options.tick()
    yahoo.now = pd.Timestamp("2027-01-14 15:00", tz="UTC").timestamp()
    for _ in range(3):
        options._next_look = 0
        options.tick()
    told = db.rows("SELECT * FROM alert_events WHERE text LIKE '%Paper Trading options%'")  # the stand-in shows the same holdings in each account
    assert len(told) == 1 and told[0]["title"] == "AAPL 300 call, 15 Jan 2027 ends tomorrow" and "buying 100 shares at 300" in told[0]["text"]
    yahoo.now += 86400
    options._next_look = 0
    options.tick()
    assert db.rows("SELECT title FROM alert_events ORDER BY id")[-1]["title"].endswith("ends today")


def test_assistant(opend):
    out, failed = tools.call("get_options", {"symbol": "AAPL", "kind": "call", "strikes": 2}, lambda e: None)
    assert not failed and [r["strike"] for r in out["rows"]] == [300, 305] and "put" not in out["rows"][0]
    out, failed = tools.call("propose_option_order", {"account_id": OPTIONS, "contract": CALL, "side": "buy", "contracts": 1, "price": 10.1, "reason": "Test"}, lambda e: None)
    assert not failed and out["total"] == pytest.approx(1010) and not opend.placed


def test_api(yahoo):
    c = TestClient(app.app, base_url="http://127.0.0.1:8787")
    r = c.get("/api/options?symbol=AAPL").json()
    assert r["name"] == "Apple Inc." and math.isclose(r["price"], 300)
    assert c.get(f"/api/options/contract?symbol={CALL}").json()["label"].startswith("AAPL 300 call")
    assert c.get("/api/options?symbol=0700.HK").status_code == 400
