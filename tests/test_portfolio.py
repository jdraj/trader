"""Suggested portfolios: the weights, the money, the assistant's part and trying one in simulation."""
import json
import time

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_ai import claude, server  # noqa: F401
from test_notes import use

from trader import db, keys, market, paper, portfolio, wealth
from trader.ai import planner, tools
from trader.app import app
from trader.errors import TraderError

# symbol: kind, currency, price today, swing a year, growth a year
FAKE = {"VT": ("etf", "USD", 100, .15, .08), "IEF": ("etf", "USD", 90, .05, .02), "IAU": ("etf", "USD", 60, .14, .06), "0820EA.KL": ("stock", "MYR", 1.7, .10, .03), "0800EA.KL": ("stock", "MYR", 1.2, .03, .03),
        "BTC-USD": ("crypto", "USD", 50000, .6, .5), "AAA": ("stock", "USD", 40, .25, .1), "BBB": ("stock", "USD", 50, .35, .1), "DEAR": ("stock", "USD", 90000, .25, .1), "NEW": ("stock", "USD", 40, .25, .1), "3X": ("etf", "USD", 40, 2.0, .1),
        "BHP.AX": ("stock", "AUD", 40, .25, .1), "MYR=X": ("forex", "MYR", 4, .05, 0), "GC=F": ("other", "USD", 3110.34768, .15, 0), "0700.HK": ("stock", "HKD", 400, .3, .1), "HKDMYR=X": ("forex", "MYR", .5, .05, 0)}
MARKETS = ["US", "Bursa Malaysia", "Crypto"]


@pytest.fixture
def prices(monkeypatch):
    market_moves = np.random.default_rng(1).standard_normal(2600)

    def candles(symbol, interval):
        if symbol not in FAKE:
            raise TraderError(f"No data for {symbol}.")
        kind, currency, last, swing, growth = FAKE[symbol]
        own = np.random.default_rng(sum(map(ord, symbol))).standard_normal(2600)
        moves = (0.5 * market_moves + 0.75**0.5 * own) * swing / 252**.5 + growth / 252
        line = np.exp(np.cumsum(moves))
        frame = pd.DataFrame({"close": line / line[-1] * last}, index=pd.bdate_range(end="2026-12-24", periods=2600, tz="America/New_York"))
        for c in ("open", "high", "low"):
            frame[c] = frame["close"]
        return (frame.iloc[-300:] if symbol == "NEW" else frame).assign(volume=1.0), market.Instrument(symbol, f"{symbol} Inc", currency, "America/New_York", kind, "T", "")
    monkeypatch.setattr(market, "candles", candles)
    return candles


def ask(**kw):
    return portfolio.Ask(**{"amount": 100_000, "markets": MARKETS, **kw})


def pick(symbol, role):
    return portfolio.Pick(symbol=symbol, role=role, reason="r")


PICKS = [pick("VT", "world"), pick("IEF", "bonds"), pick("0800EA.KL", "bonds"), pick("IAU", "gold"), pick("AAA", "company"), pick("BBB", "company"), pick("BTC-USD", "coin")]


def test_risk_rises_from_low_to_high_and_the_money_adds_up(prices):
    r = portfolio.build(ask(), PICKS)
    low, medium, high = r["plans"].values()
    assert low["swing"] < medium["swing"] < high["swing"] and low["bad_year"] < medium["bad_year"] < high["bad_year"]
    price = {h["symbol"]: h["smallest"] / h["lot"] for h in r["holdings"]}
    for level, p in r["plans"].items():
        assert p["swing"] <= portfolio.LEVELS[level]["swing"] + 0.5 and p["amount"] == 100_000
        assert sum(h["value"] for h in p["holdings"]) == pytest.approx(p["invested"]) and p["invested"] <= p["amount"]
        for h in p["holdings"]:
            assert h["qty"] * price[h["symbol"]] == pytest.approx(h["value"]) and h["weight"] == pytest.approx(h["value"] / 1000)
    held = {k: {h["symbol"]: h["weight"] for h in p["holdings"]} for k, p in r["plans"].items()}
    assert "BTC-USD" not in held["low"] and held["high"]["BTC-USD"] <= 5.01 and "IEF" not in held["high"]
    assert held["low"]["0800EA.KL"] > held["low"]["IEF"]  # calmer in ringgit
    assert max(held["high"]["AAA"], held["high"]["BBB"]) < 10
    assert high["annual_without_coins"] < high["annual"] and low["annual_without_coins"] is None
    json.dumps(r)


def test_past_figures_match_a_simple_calculation():
    moves = pd.Series([0.1, -0.5] + [0.0] * 154)
    past = portfolio._past(moves)
    assert past["worst_fall"] == pytest.approx(-50) and past["worst_year"] == pytest.approx(-50) and past["annual"] == pytest.approx(100 * (0.55 ** (1 / 3) - 1))
    table = pd.DataFrame({"A": [1.0] + [0.0] * 51 + [1.0]})
    assert (1 + portfolio._path({"A": 50}, table)).prod() == pytest.approx(1.5 * 1.5)  # half in A, put back to half after a year


def test_spending_and_loss_limit_set_the_amount(prices):
    r = portfolio.build(ask(spending=5000, most_loss=5000), PICKS)
    assert r["free"] == 70_000 and r["aside"] == 30_000
    assert all(p["bad_year_money"] <= 5000 for p in r["plans"].values())
    assert r["plans"]["low"]["amount"] > r["plans"]["high"]["amount"] and r["plans"]["high"]["limited"] and r["plans"]["high"]["bad_year_money"] > 4500
    with pytest.raises(TraderError, match="less than 6 months"):
        portfolio.build(ask(amount=20_000, spending=5000), PICKS)


def test_too_dear_is_left_out_and_its_money_used(prices):
    r = portfolio.build(ask(), [*PICKS, pick("DEAR", "company")])
    assert all(p["too_dear"] == ["DEAR"] for p in r["plans"].values()) and r["plans"]["high"]["invested"] > 90_000
    with pytest.raises(TraderError, match="too small"):
        portfolio.build(ask(amount=10), PICKS)


@pytest.mark.parametrize("bad,why", [(pick("NEW", "company"), "less than 3 years"), (pick("3X", "industry"), "leveraged"), (pick("BHP.AX", "company"), "isn't a share"), (pick("MYR=X", "gold"), "can't be held"), (pick("AAA", "bonds"), "is a company"),
                                     (pick("0700.HK", "company"), "left out"), (pick("NOPE", "company"), "No data"), (pick("vt", "world"), "once")])
def test_unusable_candidates_are_refused(prices, bad, why):
    with pytest.raises(TraderError, match=why):
        portfolio.build(ask(), [PICKS[0], bad])


def test_hong_kong_lots_are_not_guessed_too_small(prices):
    m = portfolio.measure("0700.HK", "MYR")
    assert (m["lot"], m["lot_sure"]) == (500, False) and m["smallest"] == pytest.approx(100_000)


def test_a_wrong_day_in_the_prices_is_ignored():
    s = pd.Series([1.0, 1.01, 4.3, 1.0, 1.02, 1.01, 1.0])
    assert portfolio._clean(s).max() < 1.1 and portfolio._clean(pd.Series([1.0, 1, 1, 0.5, 0.5, 0.5])).tolist() == [1, 1, 1, 0.5, 0.5, 0.5]


def wait():
    for _ in range(200):
        if not planner.status()["building"]:
            return
        time.sleep(0.05)
    raise AssertionError("still building")


def test_the_assistant_chooses_and_the_app_calculates(prices, server):
    keys.save("anthropic", "sk-ant-test-key")
    client = TestClient(app, base_url="http://127.0.0.1:8787")
    words = {"summary": "s", "low": "l", "medium": "m", "high": "h", "risks": ["r"]}
    chosen = [p.model_dump() for p in PICKS]
    server.replies = [claude([use("finish", "t0", **words), use("look_up", "t1", symbols=["AAA", "NOPE"])], "tool_use"), claude([use("build_portfolios", "t2", candidates=[*chosen[:3], {**chosen[4], "role": "bonds"}])], "tool_use"),
                      claude([use("build_portfolios", "t3", candidates=chosen)], "tool_use"), claude([use("finish", "t4", **words)], "tool_use")]
    r = client.post("/api/portfolio", json={"provider": "anthropic", "ask": ask(wishes="No <banks>").model_dump()})
    assert r.status_code == 200, r.text
    wait()
    got = client.get("/api/portfolio").json()
    assert got["error"] is None and got["current"]["words"] == words and len(got["saved"]) == 1 and got["last_ask"]["wishes"] == "No <banks>"
    replies = [m["content"] for m in server.requests[3][2]["messages"] if m["role"] == "user"][1:]
    assert [x["is_error"] for m in replies for x in m] == [True, False, True, False]
    assert "NOPE" in replies[0][1]["content"] and "is a company" in replies[1][0]["content"]
    assert "IAU" in server.requests[0][2]["messages"][0]["content"][0]["text"] and db.row("SELECT COUNT(*) AS n FROM ai_spend")["n"] == 4
    brief, bad = tools.call("get_suggested_portfolio", {}, None)
    assert not bad and brief["portfolios"]["low"]["holdings"] and len(json.dumps(brief)) < 8000


def test_running_out_of_the_daily_limit_keeps_the_figures(prices, server, monkeypatch):
    keys.save("anthropic", "sk-ant-test-key")
    server.replies = [claude([use("build_portfolios", "t1", candidates=[p.model_dump() for p in PICKS])], "tool_use")]
    real, asked = planner.spend.ask, []

    def once(*a):
        asked.append(1)
        if len(asked) > 1:
            raise planner.spend.LimitReached("limit")
        return real(*a)
    monkeypatch.setattr(planner.spend, "ask", once)
    planner.start("anthropic", ask())
    wait()
    assert portfolio.get()["words"] is None and planner.status()["error"] is None


def test_without_a_key_broad_funds_are_used_and_can_be_simulated(prices):
    client = TestClient(app, base_url="http://127.0.0.1:8787")
    assert client.get("/api/portfolio").json()["current"] is None
    assert client.post("/api/portfolio", json={"provider": "anthropic", "ask": ask().model_dump()}).status_code == 400
    assert not planner.status()["building"]
    client.post("/api/portfolio", json={"ask": ask().model_dump()})
    wait()
    p = client.get("/api/portfolio").json()["current"]
    assert {h["symbol"] for h in p["holdings"]} == {"VT", "IEF", "IAU", "0820EA.KL", "0800EA.KL", "BTC-USD"}
    assert client.get(f"/api/portfolio/{p['id']}/since").json() == pytest.approx({"low": 0, "medium": 0, "high": 0}, abs=1e-9)
    r = client.post(f"/api/portfolio/{p['id']}/simulate", json={"level": "medium"}).json()
    assert r["failed"] == {} and [paper.account(a)["currency"] for a in r["accounts"]] and {paper.account(a)["currency"] for a in r["accounts"]} == {"USD", "MYR"}
    ordered = {o["symbol"]: o["qty"] for a in r["accounts"] for o in paper.orders(a)}
    assert ordered == {h["symbol"]: h["qty"] for h in p["plans"]["medium"]["holdings"]}
    assert client.post(f"/api/portfolio/{p['id']}/simulate", json={"level": "medium"}).status_code == 400 and len(paper.accounts()) == len(r["accounts"])
    client.delete(f"/api/portfolio/{p['id']}")
    assert client.get("/api/portfolio").json()["current"] is None


def own(**kw):
    wealth.save(wealth.Wealth(**kw))


def test_gold_epf_and_income_add_up(prices):
    client = TestClient(app, base_url="http://127.0.0.1:8787")
    assert client.get("/api/wealth").json()["total"] == 0
    r = client.put("/api/wealth", json={"owned": {"gold": 50, "epf": 100_000, "property": 400_000}, "debts": {"home_loan": 300_000}, "income": {"salary": 5000, "rental": 1500}, "spending": 4000}).json()
    assert r["values"]["gold"] == pytest.approx(50 * 100 * 4) and r["net"] == pytest.approx(220_000) and r["month"] == {"income": 6500, "passive": 1500, "spending": 4000, "left": 2500}
    assert client.get("/api/wealth").json()["entered"]["owned"]["gold"] == 50
    assert client.put("/api/wealth", json={"owned": {"gold": -1}}).status_code == 422 and client.put("/api/wealth", json={"owned": {"yacht": 1}}).status_code == 422
    own(owned={"gold": 9000}, gold_in="ringgit")
    assert wealth.page()["values"] == {"gold": 9000}


def test_the_last_gold_price_is_kept_when_none_loads(prices, monkeypatch):
    own(owned={"gold": 10})
    def fail(*a):
        raise TraderError("offline")
    monkeypatch.setattr(market, "candles", fail)
    assert wealth.page()["values"]["gold"] is None
    with pytest.raises(TraderError, match="gold"):
        portfolio.standing(ask())
    db.set_setting("gold_gram", [400, 1.0])
    assert wealth.page()["values"]["gold"] == 4000


def weights(r, level):
    return {h["symbol"]: h["weight"] for h in r["plans"][level]["holdings"]}


def test_what_is_owned_changes_what_to_buy(prices):
    plain = portfolio.build(ask(), PICKS)
    assert portfolio.standing(ask()) is None and plain["own"] is None
    own(owned={"gold": 20_000, "coins": 30_000}, gold_in="ringgit")
    a = ask()
    r = portfolio.build(a, PICKS, portfolio.standing(a))
    for level in portfolio.LEVELS:
        assert "IAU" not in weights(r, level) and "BTC-USD" not in weights(r, level)
        assert r["plans"][level]["swing"] <= portfolio.LEVELS[level]["swing"] + 0.5
    assert weights(r, "medium")["VT"] > weights(plain, "medium")["VT"] and r["own"]["changed"]["low"] == {"gold": [8, 0.0]} and r["own"]["total"] == 150_000
    assert portfolio.standing(ask(count_owned=False)) is None
    json.dumps(r)


def test_epf_stands_in_for_bonds_only_when_the_money_is_needed_late(prices):
    own(owned={"epf": 200_000})
    def made(years):
        a = ask(years=years)
        return portfolio.build(a, PICKS, portfolio.standing(a))
    bonds = {"IEF", "0800EA.KL"}
    def held(r):
        return sum(w for s, w in weights(r, "medium").items() if s in bonds)
    late, soon = made("long"), made("middle")
    assert held(soon) / 2 - 2 < held(late) < held(soon) - 8 and weights(late, "medium")["VT"] > weights(soon, "medium")["VT"] and late["plans"]["medium"]["swing"] <= 12.5 and bonds & set(weights(made("long"), "low"))


def test_fixed_deposits_cover_the_six_months_first(prices):
    own(owned={"deposits": 20_000, "asb": 5000}, income={"salary": 9000})
    a = ask(spending=5000)
    r = portfolio.build(a, PICKS, portfolio.standing(a))
    assert (r["aside"], r["free"], r["own"]["covered"]) == (5000, 95_000, 25_000) and r["own"]["changed"]["medium"] == {} and r["own"]["month"]["left"] == 4000
    dollars = portfolio.standing(ask(currency="USD"))
    assert dollars["values"]["deposits"] == pytest.approx(5000) and dollars["month"]["income"] == pytest.approx(2250)


def test_the_assistant_sees_what_is_owned_only_if_it_counts(prices, server):
    keys.save("anthropic", "sk-ant-test-key")
    own(owned={"epf": 123_456}, income={"rental": 1500})
    for count in (True, False):
        server.requests.clear()
        server.replies = [claude([use("build_portfolios", "t1", candidates=[p.model_dump() for p in PICKS])], "tool_use"), claude([use("finish", "t2", summary="s", low="l", medium="m", high="h", risks=["r"])], "tool_use")]
        planner.start("anthropic", ask(count_owned=count))
        wait()
        assert planner.status()["error"] is None
        assert ("123456" in json.dumps(server.requests[0][2]["messages"])) is count
    assert tools.call("get_suggested_portfolio", {}, None)[0]["held_outside_trader"]["owned"] == {"EPF": 123_456}
