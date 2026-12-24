import json
import time

import pandas as pd
import pytest
from conftest import bars
from fastapi.testclient import TestClient

from trader import alerts, db, live, market, news, odds
from trader.ai import tools
from trader.app import app
from trader.errors import TraderError


class World:
    """Prices and a clock that tests move by hand."""

    def __init__(self, monkeypatch):
        self.now, self.live = pd.Timestamp("2024-03-06 15:00:20", tz="UTC").timestamp(), None
        self.minutes = [(100,) * 4]
        self.days = [100.0, 100.0]
        monkeypatch.setattr(db, "now", lambda: self.now)
        monkeypatch.setattr(market, "candles", self.candles)
        monkeypatch.setattr(live, "tick", lambda s: live.Tick(self.live, 0, self.now, self.now, "Yahoo") if self.live else None)
        monkeypatch.setattr(live, "span", lambda s: self.span)
        self.span = None
        for held in (alerts._next, alerts._looked, alerts._spans):
            held.clear()

    def candles(self, symbol, interval):
        info = market.Instrument(symbol, "Apple", "USD", "UTC", "stock", "Test", "")
        if interval == "1m":
            return bars(self.minutes, "2024-03-06 15:00", "min"), info
        end = pd.Timestamp(self.now, unit="s", tz="UTC").normalize()
        return bars([(c,) * 4 for c in self.days], end - pd.Timedelta(days=len(self.days) - 1)), info

    def check(self, wait=2):
        """One round, and the titles of what it told."""
        self.now += wait
        alerts._next.clear()
        before = alerts.since(None)["latest"]
        alerts.tick()
        return [e["title"] for e in alerts.since(before)["events"]]


@pytest.fixture
def w(monkeypatch):
    monkeypatch.setattr(news, "refresh_if_stale", lambda wait: False)
    monkeypatch.setattr(odds, "markets", lambda: [])
    return World(monkeypatch)


def test_price_alert_goes_off_once(w):
    a = alerts.save({"kind": "price", "side": "above", "value": 110}, "aapl")
    w.live = 105.0
    assert a["text"] == "AAPL goes above 110.00" and w.check() == []
    w.live = 110.5
    assert w.check() == ["AAPL is above 110.00"] and w.check() == []
    assert not alerts.listing()[0]["active"] and alerts.since(0)["unseen"] == 1


def test_price_alert_sees_a_spike_between_two_looks_but_not_one_from_before(w):
    w.live, w.span = 100.0, (89.0, 100.0)
    alerts.save({"kind": "price", "side": "below", "value": 90}, "AAPL")
    assert w.check() == []  # that low could be from before the alert
    w.span = (91.0, 100.0)
    assert w.check() == []
    w.span = (89.5, 100.0)
    assert w.check() == ["AAPL is below 90.00"]


def test_price_alert_without_live_prices_and_after_a_gap(w):
    alerts.save({"kind": "price", "side": "above", "value": 110}, "AAPL")
    w.minutes = [(100, 120, 100, 100)] + [(100,) * 4] * 5  # the spike was in the minute the alert was made, so it doesn't count
    assert w.check(300) == []
    w.minutes += [(100, 111, 100, 100)] + [(100,) * 4] * 30
    w.live = 100.0  # live prices are back, but nobody watched the minutes in between
    assert w.check(1900) == ["AAPL went above 110.00"]


def test_price_alert_must_be_away_from_the_price(w):
    with pytest.raises(TraderError, match="already at or above"):
        alerts.save({"kind": "price", "side": "above", "value": 99}, "AAPL")
    with pytest.raises(TraderError, match="can't be saved"):
        alerts.save({"kind": "price", "side": "above", "value": -1}, "AAPL")


def test_big_move_once_a_day(w):
    alerts.save({"kind": "move", "percent": 5}, "AAPL")
    w.live = 94.0
    assert w.check() == ["AAPL is down 6.0% today"] and w.check() == []
    w.days, w.live = [100.0, 100.0, 94.0], 100.0  # the next day
    w.now += 86400
    w.days = [100.0, 94.0, 94.0]
    assert w.check() == ["AAPL is up 6.4% today"]


RULE = {"kind": "rules", "interval": "1d", "rules": {"conditions": [{"left": {"kind": "price", "field": "close"}, "op": "above", "right": {"kind": "number", "value": 110}}]}}


def test_rules_tell_when_they_become_true(w):
    a = alerts.save(RULE, "AAPL")
    assert a["text"] == "AAPL: the price is above 110, on the daily chart" and w.check() == []
    w.live = 111.0
    assert w.check() == ["AAPL: your chart alert"] and w.check() == []
    w.live = 109.0
    assert w.check() == []
    w.live = 112.0
    assert w.check() == []  # the same day
    w.now, w.days = w.now + 86400, [100.0, 112.0, 112.0]
    assert w.check() == []  # still true, not newly true
    w.now, w.days, w.live = w.now + 86400, [112.0, 105.0, 105.0], 113.0
    assert w.check() == ["AAPL: your chart alert"]


def test_what_is_already_true_is_not_told_but_said(w):
    w.live = 111.0
    move, rule = alerts.save({"kind": "move", "percent": 5}, "AAPL"), alerts.save(RULE, "AAPL")
    assert "next trading day" in move["waiting"] and "already true" in rule["waiting"] and w.check() == []
    w.now, w.days, w.live = w.now + 86400, [100.0, 100.0, 100.0], 100.0
    assert w.check() == [] and [a["waiting"] for a in alerts.listing()] == [None, None]


def test_rules_are_described_in_words(w):
    def said(left, right):
        return alerts.save({"kind": "rules", "interval": "1h", "rules": {"conditions": [{"left": left, "op": "crosses_above", "right": right}]}}, "AAPL")["text"]
    assert said({"kind": "indicator", "name": "rsi", "params": {"length": 14}}, {"kind": "number", "value": 70}) == "AAPL: RSI 14 crosses above 70, on the hourly chart"
    assert "Bollinger Bands 20, 2 upper" in said({"kind": "price", "field": "close"}, {"kind": "indicator", "name": "bbands", "output": "upper"})


def test_rules_can_wait_for_the_close(w):
    alerts.save({**RULE, "wait_for_close": True}, "AAPL")
    w.live = 111.0
    assert w.check() == []
    w.now, w.days, w.live = w.now + 86400, [100.0, 111.0, 100.0], None
    assert w.check() == ["AAPL: your chart alert"]


def test_a_problem_is_shown_and_goes_away(w, monkeypatch):
    alerts.save(RULE, "AAPL")
    good = w.candles

    def broken(*_):
        raise TraderError("No internet")
    monkeypatch.setattr(market, "candles", broken)
    assert w.check() == [] and alerts.listing()[0]["problem"] == "No internet"
    monkeypatch.setattr(market, "candles", good)
    w.check()
    assert alerts.listing()[0]["problem"] is None


def story(title, publisher, now, kind="world", symbol=None):
    i = db.run("INSERT INTO news(source,publisher,kind,title,url,summary,published) VALUES('x',?,?,?,?,'',?)", (publisher, kind, title, f"https://e.com/{publisher}/{title}", now))
    if symbol:
        db.run("INSERT INTO news_symbols VALUES(?,?)", (i, symbol))


def test_major_news_needs_three_outlets_and_is_told_once(w):
    alerts.save({"kind": "news"})
    w.now += 60
    story("China halts rare earth exports to the United States", "Reuters", w.now)
    story("Rare earth exports to United States halted by China", "BBC World", w.now)
    story("China's rare earth exports halted: what it means", "BBC Business", w.now)  # the same outlet
    story("Football club wins the cup in extra time", "Reuters", w.now)
    assert w.check() == []
    story("China rare earth exports halted as talks fail", "Al Jazeera", w.now)
    assert w.check() == ["Major news"]
    story("China rare earth exports halted, markets fall", "Bloomberg", w.now)
    assert w.check() == []


def test_news_about_a_symbol_and_words(w):
    with pytest.raises(TraderError, match="watchlist first"):
        alerts.save({"kind": "news"}, "AAPL")
    db.run("INSERT INTO watchlist VALUES('AAPL','Apple',1)")
    story("Apple old story", "A", w.now - 50, symbol="AAPL")
    alerts.save({"kind": "news"}, "AAPL")
    alerts.save({"kind": "news", "words": "chip export"})
    w.now += 60
    story("Apple unveils something", "A", w.now, symbol="AAPL")
    story("New chip export rules", "B", w.now)
    assert sorted(w.check()) == ["News about AAPL", "News: chip export"] and w.check() == []


def test_odds_that_jump(w, monkeypatch):
    m = {"id": "1", "title": "Will the Fed cut rates?", "topic": "economy", "url": "https://p", "volume_day": 1e6, "biggest_move": 5, "outcomes": [{"name": "Yes", "chance": 60, "change": 5}]}
    monkeypatch.setattr(odds, "markets", lambda: [m])
    alerts.save({"kind": "news"})
    assert w.check() == []
    m.update(biggest_move=30, outcomes=[{"name": "Yes", "chance": 85, "change": 30}])
    assert w.check() == ["Betting odds jumped"] and w.check() == []


def test_changing_switching_and_deleting(w):
    client = TestClient(app, base_url="http://localhost")
    a = client.post("/api/alerts", json={"symbol": "AAPL", "spec": {"kind": "price", "side": "above", "value": 110}}).json()
    assert client.put(f"/api/alerts/{a['id']}/on", json={"on": False}).json()["active"] is False
    w.live = 120.0
    assert w.check() == []
    assert "already" in client.put(f"/api/alerts/{a['id']}/on", json={"on": True}).json()["error"]
    assert client.put(f"/api/alerts/{a['id']}", json={"symbol": "AAPL", "spec": {"kind": "price", "side": "below", "value": 110}}).json()["active"]
    client.delete(f"/api/alerts/{a['id']}")
    assert client.get("/api/alerts").json() == []


def test_numbering_goes_on_after_clearing(w):
    alerts.tell("One", "", "price")
    first = alerts.since(None)["latest"]
    alerts.clear()
    alerts.tell("Two", "", "price")
    assert [e["title"] for e in alerts.since(first)["events"]] == ["Two"]


def test_the_assistant_can_set_alerts(w):
    said = []
    r, failed = tools.call("create_alert", {"symbol": "AAPL", "price_above": 110}, said.append)
    assert not failed and r["tells_when"] == "AAPL goes above 110.00" and said == [{"type": "refresh", "what": "alerts"}]
    assert not tools.call("create_alert", {"news": "major"}, said.append)[1]
    assert not tools.call("create_alert", {"news": "words", "news_words": "tariff"}, said.append)[1]
    for bad in ({"symbol": "AAPL"}, {"symbol": "AAPL", "price_above": 110, "day_move_percent": 5}, {"news": "words"}, {"news": "about_symbol"}, {"news": "major", "symbol": "AAPL"}):
        assert tools.call("create_alert", bad, said.append)[1], bad
    listed, _ = tools.call("list_alerts", {}, None)
    assert len(listed["alerts"]) == 3 and json.dumps(listed)
