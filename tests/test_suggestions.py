"""Trades the assistant suggests: what the card shows, and what a click places."""
import threading

import pytest
from fastapi.testclient import TestClient
from test_broker import PAPER, REAL, opend  # noqa: F401

from trader import broker, paper, suggestions
from trader.ai import tools
from trader.app import app
from trader.errors import TraderError


def suggest(**kw):
    events = []
    result, bad = tools.call("suggest_trade", {"symbol": "AAPL", "side": "buy", "stop_loss": 95, "take_profit": 110, "reason": "Test", **kw}, events.append)
    assert not bad, result
    return events[0]["card"]["suggestion"]


@pytest.fixture
def account():
    return paper.create_account("Practice", "USD", 10_000)["id"]


def test_a_suggestion_places_nothing_until_confirmed(fake_market, account):
    s = suggestions.get(suggest())
    assert s["can_place"] and not paper.orders(account)
    p = s["plan"]
    assert (p["account"], p["price"], p["qty"], p["problem"]) == (str(account), 100, 20, None)  # 1% of 10,000 over 5 a share
    done = suggestions.place(s["id"], str(account), p["qty"], p["price"])
    assert done["order"]["status"] == "filled" and not done["can_place"] and done["plan"] is None
    orders = paper.orders(account)
    assert {(o["role"], o["price"]) for o in orders if o["status"] == "open"} == {("stop", 95), ("target", 110)}
    assert all(o["source"] == "ai" for o in orders)
    with pytest.raises(TraderError, match="already placed"):
        suggestions.place(s["id"], str(account), 20, 100)


def test_two_clicks_place_one_order(fake_market, account):
    n, failed = suggest(), []

    def click():
        try:
            suggestions.place(n, str(account), 1, 100)
        except TraderError as e:
            failed.append(e)
    clicks = [threading.Thread(target=click) for _ in range(4)]
    [t.start() for t in clicks]
    [t.join() for t in clicks]
    assert len(failed) == 3 and paper.account(account)["positions"][0]["qty"] == 1


def test_levels_must_fit(fake_market, account):
    for kw, why in (({"stop_loss": 101}, "stop loss"), ({"take_profit": 99}, "target"), ({"stop_loss": None}, "stop loss with every buy"),
                    ({"type": "limit"}, "needs a price"), ({"type": "stop", "price": 98}, "past the trigger")):
        result, bad = tools.call("suggest_trade", {"symbol": "AAPL", "side": "buy", "stop_loss": 95, "take_profit": 110, "reason": "Test", **kw}, print)
        assert bad and why in result["error"]


def test_a_price_that_moved(fake_market, account):
    n = suggest()
    fake_market.bar(102, 102, 102, 102)
    with pytest.raises(TraderError, match="moved from 100 to 102"):
        suggestions.place(n, str(account), 1, 100)
    assert "moved from 100 to 102" in suggestions.get(n)["plan"]["notes"][0]
    fake_market.bar(94, 94, 94, 94)
    assert "below the stop loss" in suggestions.get(n)["plan"]["problem"]
    with pytest.raises(TraderError, match="below the stop loss"):
        suggestions.place(n, str(account), 1, 94)
    assert not paper.orders(account)


def test_size_never_exceeds_buying_power(fake_market, account):
    p = suggestions.get(suggest(stop_loss=99.9))["plan"]
    assert 99.9 < p["qty"] < 100 and p["qty"] * 100 * 1.0005 * 1.0003 + 0.99 <= 10_000
    assert suggestions.place(1, str(account), 99, 100)["order"]["status"] == "filled"


def test_selling_a_holding(fake_market, account):
    n = suggest(side="sell", stop_loss=None, take_profit=None)
    assert "nothing to sell" in suggestions.get(n)["plan"]["problem"]
    paper.place(account, "AAPL", "buy", "market", 7)
    assert suggestions.get(n)["plan"]["qty"] == 7
    with pytest.raises(TraderError, match="You hold 7"):
        suggestions.place(n, str(account), 8, 100)
    suggestions.place(n, str(account), 7, 100)
    assert not paper.account(account)["positions"]


def test_the_account_must_fit_the_currency(fake_market):
    ringgit = paper.create_account("Ringgit", "MYR", 10_000)["id"]
    n = suggest()
    s = suggestions.get(n)
    assert s["accounts"] == [] and s["plan"] is None
    with pytest.raises(TraderError, match="can't be placed in that account"):
        suggestions.place(n, str(ringgit), 1, 100)


def test_a_reset_account_forgets_what_was_placed(fake_market, account):
    n = suggest()
    suggestions.place(n, str(account), 1, 100)
    paper.reset_account(account)
    paper.place(account, "AAPL", "buy", "market", 3)  # takes the old order's number
    assert suggestions.get(n)["order"] is None


def test_moomoo_still_needs_approval(opend, account):  # noqa: F811
    n = suggest(moomoo_account_id=PAPER)
    s = suggestions.get(n)
    assert s["plan"]["account"] == f"m{PAPER}" and s["plan"]["qty"] and "stop orders" in s["plan"]["notes"][0]
    s = suggestions.place(n, f"m{PAPER}", 2, 100)
    assert s["ticket"]["status"] == "waiting" and not opend.placed and not s["can_place"]
    broker.dismiss(s["ticket"]["id"])
    assert suggestions.get(n)["can_place"]
    s = suggestions.place(n, f"m{PAPER}", 2, 100)
    broker.approve(s["ticket"]["id"])
    assert suggestions.get(n)["ticket"]["status"] == "filled" and len(opend.placed) == 1


def test_real_money(opend, account):  # noqa: F811
    n = suggest(moomoo_account_id=REAL)
    assert "switched off" in suggestions.get(n)["plan"]["problem"]
    broker.configure(real=True, largest=1000)
    p = suggestions.get(n)["plan"]
    assert p["problem"] is None and p["qty"] == 2  # RM1,000 is 2.5 shares of 100 dollars
    s = suggestions.place(n, f"m{REAL}", 2, 100)
    assert s["ticket"]["stop_loss"] == 95 and s["ticket"]["env"] == "real" and not opend.placed


def test_simulation_is_the_default(opend, account):  # noqa: F811
    s = suggestions.get(suggest())
    assert s["plan"]["account"] == str(account) and [a["real"] for a in s["accounts"]] == [False, False, True]


def test_real_money_is_never_picked_by_itself(opend):  # noqa: F811
    broker.configure(real=True)
    n = suggest(symbol="1155.KL", stop_loss=9, take_profit=12)
    s = suggestions.get(n, prefer=f"m{REAL}")
    assert [a["real"] for a in s["accounts"]] == [True] and s["plan"] is None
    p = suggestions.get(n, account=f"m{REAL}")["plan"]
    assert p["account"] == f"m{REAL}" and "Moomoo app" in p["problem"]  # it doesn't take Malaysian shares from other programs


def test_api(fake_market, account):
    web = TestClient(app, base_url="http://127.0.0.1")
    n = suggest()
    assert web.get(f"/api/suggestions/{n}?prefer=").json()["plan"]["qty"] == 20
    r = web.post(f"/api/suggestions/{n}/place", json={"account": str(account), "qty": 5, "seen": 100})
    assert r.json()["order"]["qty"] == 5
    assert web.post(f"/api/suggestions/{n}/place", json={"account": str(account), "qty": 5, "seen": 100}).status_code == 400
