"""Live prices: reading Yahoo's stream, preferring Moomoo's, and filling simulated orders with them."""
import base64
import json
import time

import pytest
from conftest import bars
from fake_opend import FakeOpenD
from fastapi.testclient import TestClient

from trader import broker, live, market, paper
from trader.app import app


@pytest.fixture(autouse=True)
def quiet():
    for held in (live._wanted, live._ticks, live._spans, live._no_right, live._unknown):
        held.clear()
    live._up.update(Yahoo=True, Moomoo=False)
    yield
    live._up.update(Yahoo=False, Moomoo=False)


def message(symbol, price, age=1.0, session=1):
    from yfinance.pricing_pb2 import PricingData
    p = PricingData(id=symbol, price=price, time=int((time.time() - age) * 1000), change_percent=1.5, market_hours=session)
    return json.dumps({"type": "pricing", "message": base64.b64encode(p.SerializeToString()).decode()})


def stream(symbol, price, **kw):
    found = live.read_yahoo(message(symbol, price, **kw), time.time())
    if found:
        live._put(*found)


def test_yahoo_prices_are_kept_for_symbols_someone_asked_for():
    stream("AAPL", 100)
    assert live.tick("AAPL") is None
    live.want(["AAPL"])
    stream("AAPL", 101)
    stream("AAPL", 90, session=0)  # before the market opens
    stream("AAPL", 95, age=30)  # an older trade arriving late
    assert live.snapshot(["AAPL"])["AAPL"] | {"time": 0} == {"price": 101, "change_percent": 1.5, "time": 0, "source": "Yahoo", "late": False}


def test_late_prices_are_marked_and_never_fill_orders():
    live.want(["AAPL", "0700.HK"])
    stream("AAPL", 101)
    stream("0700.HK", 400, age=900)
    assert live.tick("0700.HK").late and live.fresh("0700.HK") is None and live.fresh("AAPL") == 101


def test_prices_stop_when_the_connection_does():
    live.want(["AAPL"])
    stream("AAPL", 101)
    live._ticks["AAPL"].received -= 61
    assert live.tick("AAPL")
    live._up["Yahoo"] = False
    assert live.tick("AAPL") is None


def test_symbols_nobody_needs_are_dropped(monkeypatch):
    live.want(["AAPL"])
    live._wanted["AAPL"] = time.time() - 1
    assert live.wanted() == set()


def test_a_short_spike_is_remembered_once():
    live.want(["AAPL"])
    for p in (100, 110, 101):
        stream("AAPL", p, age=0)
    assert live.span("AAPL") == (100, 110) and live.span("AAPL") == (101, 101)


@pytest.fixture
def opend(monkeypatch):
    monkeypatch.setattr(broker, "_link", broker.Link())
    server = FakeOpenD()
    broker.configure(on=True, port=server.port)
    yield server
    broker._link.close()
    server.close()


def test_moomoo_comes_first_and_yahoo_fills_in(opend):
    opend.quotes = {"AAPL": (200.0, 190.0), "MSFT": (50.0, 50.0)}
    live.want(["AAPL", "MSFT", "WRONG", "0700.HK", "BTC-USD"])  # one share it doesn't know, and a market without the right to prices
    assert live.moomoo_once() == 2
    live._up["Moomoo"] = True
    t = live.tick("AAPL")
    assert (t.price, t.source, t.time) == (200, "Moomoo", None) and t.change_percent == pytest.approx(5.263, abs=0.001)
    assert set(live._unknown) == {"US.WRONG"} and set(live._no_right) == {"HK"}
    stream("AAPL", 199)
    stream("BTC-USD", 9)
    assert live.tick("AAPL").price == 200 and live.tick("BTC-USD").price == 9
    opend.quotes["AAPL"] = (201.0, 190.0)
    asked = opend.asked
    live.moomoo_once()
    assert opend.asked == asked + 1 and live.tick("AAPL").time  # it traded, so its time counts now
    live._up["Moomoo"] = False
    stream("AAPL", 202)
    assert live.tick("AAPL").price == 202


def test_simulated_orders_fill_at_the_live_price(monkeypatch):
    old = bars([(100,) * 4] * 3, "2024-01-01", "min")
    monkeypatch.setattr(market, "candles", lambda s, i: (old, market.Instrument(s, s, "USD", "UTC", "stock", "Test", "")))
    a = paper.create_account("Test", "USD", 10_000)
    live.want(["AAPL"])
    assert paper.place(a["id"], "AAPL", "buy", "market", 1)["status"] == "open"  # the newest bar is old, so the market looks closed
    stream("AAPL", 105)
    done = paper.place(a["id"], "AAPL", "buy", "market", 1)
    assert done["status"] == "filled" and done["fill_price"] == pytest.approx(105, rel=0.001)


def test_the_page_gets_demo_prices_too():
    r = TestClient(app, base_url="http://localhost").post("/api/live", json={"symbols": ["demo:trend", "AAPL"]}).json()
    assert list(r) == ["DEMO:TREND"] and r["DEMO:TREND"]["price"] > 0
