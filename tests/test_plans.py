"""Step plans: sizes that keep the limits, steps that wait for approval, and stop losses."""
import numpy as np
import pytest
from conftest import bars
from fake_opend import PAPER, REAL
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_runs import start as start_strategy
from test_runs import w  # noqa: F401

from trader import alerts, automation, broker, db, paper, plans, runs
from trader.app import app
from trader.errors import TraderError
from trader.plans import Plan
from trader.strategy import Costs

FREE = Costs(per_order=0, percent=0, per_unit=0, slippage_bps=0)
FEES = Costs()
TREND = {"kind": "trend", "steps": 3, "budget": 3000, "max_loss": 150, "step_percent": 5, "stop_percent": 5}
DIP = {"kind": "dip", "steps": 3, "budget": 3000, "max_loss": 200, "step_percent": 5, "stop_percent": 5}


# ---- Sizes ----

def test_what_a_plan_refuses():
    for bad in ({**DIP, "steps": 4}, {**TREND, "steps": 1}, {**TREND, "max_loss": 5000}, {**TREND, "budget": -1}, {**TREND, "stop_percent": 0}):
        with pytest.raises(ValidationError):
            Plan(**bad)


@pytest.mark.parametrize("kind", ["trend", "dip"])
@pytest.mark.parametrize("costs", [FREE, FEES])
def test_no_step_can_break_the_budget_or_the_most_to_lose(kind, costs):
    rng = np.random.default_rng(1)
    tried = 0
    for _ in range(400):
        price = float(rng.uniform(2, 400))
        plan = Plan(kind=kind, steps=int(rng.integers(2, 4)), budget=float(rng.uniform(500, 50_000)), max_loss=float(rng.uniform(20, 500)), step_percent=float(rng.uniform(1, 15)), stop_percent=float(rng.uniform(1, 15)))
        qty = plans.units(plan, price, 1, costs)
        if not qty:
            continue
        tried += 1
        rows = plans.schedule(plan, price, 1, costs, "USD")
        assert all(r["spent"] <= plan.budget and -r["if_stopped"] <= plan.max_loss for r in rows)
        assert {r["qty"] for r in rows} == {qty}
        more = [(qty + 1, p * plans.HEADROOM) for p, _ in plans.path(plan, price)]
        stops = [s for _, s in plans.path(plan, price)]
        assert plans.cost(more, costs) > plan.budget or any(plans.loss(more[:k + 1], stops[k], costs) > plan.max_loss for k in range(plan.steps))  # nor is it needlessly small
    assert tried > 100


@pytest.mark.parametrize("kind", ["trend", "dip"])
def test_small_plans_in_parts_of_a_share(kind):
    rng, tried, missed = np.random.default_rng(2), 0, 0
    for _ in range(400):
        price, budget = float(rng.uniform(2, 900)), float(rng.uniform(8, 150))
        plan = Plan(kind=kind, steps=int(rng.integers(2, 4)), budget=budget, max_loss=budget * float(rng.uniform(0.05, 0.5)), step_percent=float(rng.uniform(1, 15)), stop_percent=float(rng.uniform(1, 15)))
        qty = plans.units(plan, price, 0.0001, FEES, 5)
        if not qty:
            missed += 1
            with pytest.raises(TraderError, match="needs at least"):
                plans.schedule(plan, price, 0.0001, FEES, "USD", 5)
            continue
        tried += 1
        way = plans.path(plan, price)
        assert qty % 1 == 0 or qty * min(p for p, _ in way) >= 5
        buys = [(qty, p * plans.HEADROOM) for p, _ in way]
        assert plans.cost(buys, FEES) <= plan.budget and all(plans.loss(buys[:k + 1], s, FEES) <= plan.max_loss for k, (_, s) in enumerate(way))
    assert tried > 100 and missed > 10


def test_a_small_plan_buys_parts_in_simulation(fake_market):
    a = paper.create_account("Small", "USD", 100)["id"]
    p = plans.start(Plan(kind="trend", steps=3, budget=60, max_loss=6, step_percent=5, stop_percent=5), "sim", str(a), "AAPL")
    o = plans.approve(p["waiting"]["id"])
    held = paper.account(a)["positions"][0]["qty"]
    assert o["status"] == "filled" and 0.05 < held < 0.3 and plans.get(p["id"])["held"] == held
    fake_market.bar(105, 105.5, 105, 105.5)
    plans.tick_sim()
    step = plans.get(p["id"])["waiting"]
    assert 0 < step["qty"] <= held
    plans.approve(step["id"])
    fake_market.bar(98, 98, 98, 98)
    paper.process("AAPL")
    plans.tick_sim()
    assert not paper.account(a)["positions"] and not plans.get(p["id"])["active"] and paper.account(a)["cash"] > 94


def test_schedules():
    up = plans.schedule(Plan(**TREND), 100, 1, FREE, "USD")
    assert [round(r["price"], 2) for r in up] == [100, 105, 110.25] and [round(r["stop"], 2) for r in up] == [95, 99.75, 104.74]
    down = plans.schedule(Plan(**DIP), 100, 1, FREE, "USD")
    assert [round(r["price"], 2) for r in down] == [100, 95, 90.25] and {round(r["stop"], 2) for r in down} == {85.74}
    with pytest.raises(TraderError, match="at least USD .* as the most you can lose"):
        plans.schedule(Plan(**{**TREND, "max_loss": 3}), 100, 1, FREE, "USD")
    with pytest.raises(TraderError, match="before step 3"):
        plans.schedule(Plan(**TREND, target_percent=6), 100, 1, FREE, "USD")


# ---- Simulation ----

@pytest.fixture
def sim(fake_market):
    fake_market.account = paper.create_account("Test", "USD", 10_000, FREE)["id"]
    return fake_market


def begin(m, **change):
    return plans.start(Plan(**{**TREND, **change}), "sim", str(m.account), "AAPL")


def look(m, price):
    """The price goes there, and Trader looks."""
    m.bar(price, price, price, price)
    paper.tick()
    plans.tick_sim()
    return now()


def now():
    return plans.listing()[0]


def yes():
    return plans.approve(now()["waiting"]["id"])


def stop_order(m):
    return next((o for o in paper.orders(m.account) if o["role"] == "stop" and o["status"] == "open"), None)


def test_trend_buys_step_by_step_and_raises_the_stop(sim):
    p = begin(sim)
    assert p["waiting"]["step"] == 1 and not paper.orders(sim.account)
    look(sim, 100)
    assert not paper.orders(sim.account) and len(alerts.events()) == 1  # nothing without approval, and asked once
    qty = p["waiting"]["qty"]
    assert yes()["status"] == "filled"
    assert (now()["held"], stop_order(sim)["price"], stop_order(sim)["qty"]) == (qty, 95, qty)
    assert look(sim, 104)["waiting"] is None
    step = look(sim, 105.2)["waiting"]
    assert step["step"] == 2 and step["qty"] <= qty and stop_order(sim)["price"] == 95  # raised only with the step
    yes()
    assert stop_order(sim)["price"] == pytest.approx(99.94) and stop_order(sim)["qty"] == now()["held"]
    look(sim, 110.5)
    yes()
    assert now()["done"] == 3 and "All 3 steps" in now()["message"]
    p = look(sim, 117)  # it goes on following, without another buy
    assert p["waiting"] is None and stop_order(sim)["price"] == pytest.approx(111.15) and p["done"] == 3
    p = look(sim, 111)
    assert p["held"] == 0 and not p["active"] and p["orders"][-1]["why"] == "stop" and p["result"] > 0
    assert p["result"] == pytest.approx(paper.account(sim.account)["equity"] - 10_000, abs=1e-6)
    assert "ended" in alerts.events()[0]["title"]


def test_dip_keeps_one_stop_and_never_loses_more_than_agreed(sim):
    begin(sim, **DIP)
    yes()
    sizes = [now()["held"]]
    for price in (95, 90.2):
        assert stop_order(sim)["price"] == pytest.approx(85.7375)
        look(sim, price)
        sizes.append(now()["waiting"]["qty"])
        yes()
    assert sizes[0] >= sizes[1] >= sizes[2]
    p = look(sim, 86)
    assert p["waiting"] is None and p["done"] == 3  # no fourth step
    p = look(sim, 85.7)
    assert not p["active"] and -200 <= p["result"] < -100


def test_skipping_waits_for_another_whole_step(sim):
    begin(sim)
    yes()
    plans.skip(look(sim, 105)["waiting"]["id"])
    assert look(sim, 106)["waiting"] is None and now()["done"] == 1
    assert look(sim, 110.3)["waiting"]["step"] == 2


def test_no_to_the_first_step_ends_the_plan(sim):
    p = begin(sim)
    plans.skip(p["waiting"]["id"])
    assert not now()["active"] and not look(sim, 105)["waiting"]


def test_a_step_is_withdrawn_when_the_price_moves_away(sim):
    begin(sim)
    yes()
    first = look(sim, 105)["waiting"]
    sim.bar(102, 102, 102, 102)
    with pytest.raises(TraderError, match="price moved"):
        plans.approve(first["id"])
    assert look(sim, 102)["waiting"] is None and paper.account(sim.account)["positions"][0]["qty"] == now()["held"]
    assert look(sim, 105)["waiting"]["id"] != first["id"] and len(alerts.events()) == 2  # brought up to date without another notification


def test_nothing_is_asked_while_the_market_is_closed(sim):
    begin(sim)
    sim.sleep(7200)
    plans.tick_sim()
    assert now()["waiting"] is None and "market to open" in now()["message"]


def test_stopping_keeps_the_shares_and_the_stop(sim):
    begin(sim)
    yes()
    look(sim, 105)
    p = plans.stop(now()["id"])
    assert not p["active"] and p["waiting"] is None and p["held"] and stop_order(sim)["price"] == 95
    assert look(sim, 111)["waiting"] is None
    assert look(sim, 94)["held"] == 0


def test_a_removed_stop_pauses_the_plan(sim):
    begin(sim)
    yes()
    paper.cancel(stop_order(sim)["id"])
    p = look(sim, 105)
    assert p["waiting"] is None and "paused" in p["message"]
    paper.protect(sim.account, "AAPL", 97, None)
    assert look(sim, 105)["waiting"]["stop"] >= 97


def test_selling_a_part_by_hand_ends_the_buying(sim):
    begin(sim)
    yes()
    paper.place(sim.account, "AAPL", "sell", "market", 2)
    p = look(sim, 105)
    assert not p["active"] and p["waiting"] is None and p["orders"][-1]["why"] == "you"


def test_take_profit_is_part_of_the_steps(sim):
    begin(sim, target_percent=15)
    yes()
    look(sim, 105)
    yes()
    assert next(o for o in paper.orders(sim.account) if o["role"] == "target" and o["status"] == "open")["price"] == pytest.approx(now()["average"] * 1.15, rel=1e-4)
    p = look(sim, 119)
    assert p["orders"][-1]["why"] == "target" and p["result"] > 0


def test_plans_and_other_trading_stay_apart(sim):
    paper.place(sim.account, "AAPL", "buy", "market", 1)
    with pytest.raises(TraderError, match="already holds"):
        begin(sim)
    paper.close_position(sim.account, "AAPL")
    begin(sim)
    with pytest.raises(TraderError, match="step plan already"):
        begin(sim)
    with pytest.raises(TraderError, match="step plan already"):
        plans.using("sim", sim.account, "AAPL")
    with pytest.raises(TraderError, match="can only spend"):
        plans.start(Plan(**{**TREND, "budget": 20_000}), "sim", str(sim.account), "MSFT")
    paper.reset_account(sim.account)
    assert not plans.listing() and not db.rows("SELECT * FROM plan_orders")


def test_only_the_app_can_approve(sim):
    step = begin(sim)["waiting"]["id"]
    c = TestClient(app, base_url="http://127.0.0.1")
    assert c.post(f"/api/plans/steps/{step}/approve").status_code == 400 and not paper.orders(sim.account)
    assert c.get("/api/busy").json()["steps"] == [{"id": step, "symbol": "AAPL"}]
    assert c.get(f"/api/plans/steps/{step}").json()["if_stopped"] < 0
    assert c.post(f"/api/plans/steps/{step}/approve", headers={"Origin": "http://127.0.0.1"}).json()["status"] == "filled"


# ---- Moomoo Paper Trading ----

@pytest.fixture
def moo(w, monkeypatch):  # noqa: F811
    w.trading = True
    monkeypatch.setattr(plans, "_price", lambda s: (w.price, w.trading))
    w.opend.worth = 100_000

    def look(price=None, wait=15):
        if price:
            w.set(price)
        w.now += wait
        broker.tick()
        runs.tick()
        plans.tick_paper()
        return now()
    w.go = look
    return w


def moo_begin(**change):
    return plans.start(Plan(**{**TREND, **change}), "moomoo", str(PAPER), "AAPL")


def test_real_accounts_are_refused(moo):
    with pytest.raises(TraderError, match="real money"):
        plans.start(Plan(**TREND), "moomoo", str(REAL), "AAPL")
    with pytest.raises(TraderError, match="real money"):
        broker.create(str(REAL), "AAPL", "buy", "market", 1, run={"plan_id": 1})
    assert not moo.opend.placed


def test_paper_trading_asks_for_each_step_and_for_the_stop(moo):
    p = moo_begin()
    t = broker.tickets("waiting")[0]
    assert (t["plan_id"], t["qty"], t["watch_stop"], t["stop_loss"]) == (p["id"], p["waiting"]["qty"], 95, None) and not moo.opend.placed
    broker.approve(t["id"])
    p = moo.go()
    assert p["held"] == t["qty"] and p["stop"] == 95 and len(moo.opend.placed) == 1
    moo.go(105)
    t = broker.tickets("waiting")[0]
    assert t["qty"] <= p["held"] and t["watch_stop"] == 99.75
    broker.approve(t["id"])
    p = moo.go()
    assert p["done"] == 2 and p["stop"] == 99.75
    p = moo.go(99)
    t = broker.tickets("waiting")[0]
    assert (t["side"], t["qty"], t["why"]) == ("sell", p["held"], "stop") and len(moo.opend.placed) == 2
    broker.approve(t["id"])
    p = moo.go()
    assert p["held"] == 0 and not p["active"] and "stop loss sold" in p["message"]


def test_paper_ticket_that_no_longer_fits_is_not_sent(moo):
    moo_begin()
    t = broker.tickets("waiting")[0]
    broker.approve(t["id"])
    moo.go()
    moo.go(105)
    t = broker.tickets("waiting")[0]
    plans.stop(now()["id"])
    with pytest.raises(TraderError, match="no longer waiting"):
        broker.approve(t["id"])
    assert len(moo.opend.placed) == 1
    p = moo.go(94)  # its stop loss is still watched
    assert p["waiting"]["why"] == "stop"
    broker.dismiss(p["waiting"]["ticket_id"])
    p = moo.go()
    assert "kept the shares" in p["message"] and moo.go(93)["waiting"] is None


def test_paper_shares_sold_elsewhere(moo):
    moo_begin()
    broker.approve(broker.tickets("waiting")[0]["id"])
    moo.go()
    moo.opend.positions = []
    moo.go(wait=130)
    p = moo.go(wait=130)
    assert p["held"] == 0 and not p["active"]


def test_a_strategy_and_a_plan_do_not_share_a_stock(moo):
    moo_begin()
    with pytest.raises(TraderError, match="step plan already"):
        start_strategy()


# ---- Testing on past prices ----

def flat(*prices):
    return bars([(p, p, p, p) for p in prices])


def test_backtest_follows_a_trend_up():
    e, done = plans.simulate(flat(100, 105, 110.25, 116, 122, 129, 121, 121), Plan(**TREND), FREE, 1)
    first = done[0]
    assert (first["steps"], first["reason"], first["exit_bar"]) == (3, "stop loss", 6) and first["exit_price"] == 121 and first["pnl"] > 0
    assert e[-1] == pytest.approx(3000 + sum(t["pnl"] for t in done))


def test_backtest_counts_the_bad_order_of_events():
    rows = [(100, 100, 100, 100), (100, 106, 99, 106), *[(106,) * 4] * 2]  # 105 reached, and 99 is under the raised stop
    first = plans.simulate(bars(rows), Plan(**TREND), FREE, 1)[1][0]
    assert (first["steps"], first["exit_bar"], round(first["exit_price"], 2)) == (2, 1, 99.75)
    first = plans.simulate(bars([(100, 100, 100, 100), (100, 100, 50, 60), (60,) * 4]), Plan(**DIP), FREE, 1)[1][0]
    assert first["steps"] == 3 and round(first["exit_price"], 2) == 85.74 and -200 <= first["pnl"] < 0


def test_backtest_never_loses_more_than_agreed_without_a_gap():
    rng = np.random.default_rng(3)
    for kind in (TREND, {**DIP, "target_percent": 6}):
        walk = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 3000)))
        rows = [(a, max(a, b), min(a, b), b) for a, b in zip(walk, walk[1:], strict=False)]
        e, done = plans.simulate(bars(rows), Plan(**kind), FEES, 1)
        assert len(done) > 8 and min(t["pnl"] for t in done) >= -kind["max_loss"]
        assert e[-1] == pytest.approx(3000 + sum(t["pnl"] for t in done))


def test_backtest_endpoint(monkeypatch):
    c = TestClient(app, base_url="http://127.0.0.1")
    r = c.post("/api/plans/test", json={"plan": TREND, "symbol": "DEMO:TREND"}).json()
    assert r["summary"]["trades"] == len(r["plans"]) == sum(r["steps"]) and r["worst"] <= 0 and r["equity"][-1]["value"] > 0
    assert "Value error" not in c.post("/api/plans/test", json={"plan": {**DIP, "steps": 5}, "symbol": "DEMO:TREND"}).json()["error"]


def test_an_automation_cannot_join_a_plan(sim, monkeypatch):
    from trader import strategies
    begin(sim)
    s = strategies.save("X", strategies.parse({"entry": {"conditions": [{"left": {"kind": "price", "field": "close"}, "op": "above", "right": {"kind": "number", "value": 1}}]}, "stop": {"type": "percent", "value": 5}}), "you")
    with pytest.raises(TraderError, match="step plan already"):
        automation.start(s["id"], sim.account, "AAPL", "1d")
