"""Step plans: a position built in small steps, each one approved by the user. In simulation and on Moomoo's Paper Trading accounts only.

Two kinds. `trend` buys a little more each time the price has risen, and raises the stop loss with it. `dip` buys at most three times as the
price falls, with one stop loss below them all that never moves. No step is ever larger than the one before it, so losses never make a plan
bet more. The budget and the most it may lose are worked out before every step from what was really paid, fees included.

In simulation the stop loss is an ordinary order in the account. Moomoo's Paper Trading accounts don't take those, so there Trader watches the
price and writes a sell order for the user to approve, as `runs` does. Either way it outlives the plan's buying.
"""
import logging
import math
import threading
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import Field, model_validator

from . import alerts, backtest, broker, db, live, market, options, paper, runs
from .errors import TraderError
from .strategy import Costs, Strict, costs_for, default_costs

log = logging.getLogger("trader.plans")
NAMES = {"trend": "Follow the trend", "dip": "Buy the dip"}
HEADROOM = 1.005  # sizes leave room for the price to move this much before the user approves
GOING = ("sending", "sent")
QUIET = 1800  # seconds before the same step is announced again
_lock = threading.RLock()  # one decision about plans at a time


class Plan(Strict):
    kind: Literal["trend", "dip"]
    steps: int = Field(3, ge=2, le=10)
    budget: float = Field(gt=0, le=1e12, allow_inf_nan=False)
    max_loss: float = Field(gt=0, le=1e12, allow_inf_nan=False)
    step_percent: float = Field(5, ge=0.2, le=50, allow_inf_nan=False)
    stop_percent: float = Field(5, ge=0.2, le=50, allow_inf_nan=False)
    target_percent: float | None = Field(None, ge=0.2, le=1000, allow_inf_nan=False)

    @model_validator(mode="after")
    def check(self):
        if self.kind == "dip" and self.steps > 3:
            raise ValueError("buying the dip stops after 3 steps, so a falling share can't keep taking money")
        if self.max_loss > self.budget:
            raise ValueError("the most you can lose can't be more than the budget")
        return self


# ---- Prices and sizes ----

def next_level(plan: Plan, anchor: float) -> float:
    return anchor * (1 + (1 if plan.kind == "trend" else -1) * plan.step_percent / 100)


def stop_for(plan: Plan, price: float, before: float | None) -> float:
    """The stop loss once a step is bought at this price. It never goes down."""
    if plan.kind == "trend":
        return max(before or 0, price * (1 - plan.stop_percent / 100))
    return before or price * (1 - plan.step_percent / 100) ** (plan.steps - 1) * (1 - plan.stop_percent / 100)


def cost(buys: list[tuple[float, float]], costs: Costs) -> float:
    return sum(q * costs.slip(p, True) + costs.fee(q, costs.slip(p, True)) for q, p in buys)


def loss(buys: list[tuple[float, float]], stop: float, costs: Costs) -> float:
    """What is lost if everything is sold at the stop loss. Below zero when that is a gain."""
    qty, at = sum(q for q, _ in buys), costs.slip(stop, False)
    return cost(buys, costs) - qty * at + costs.fee(qty, at)


class _Even(Costs):
    """The same costs without the lower fee for less than one share, so they grow evenly with the quantity and are never too low."""
    def fee(self, qty: float, price: float) -> float:
        return self.per_order + abs(qty) * price * self.percent / 100 + abs(qty) * self.per_unit


def _most(rules, costs: Costs, price: float, lot: float, least: float) -> float:
    """The largest quantity that keeps every rule. `rules` gives them for some costs: functions of the quantity, and their limits."""
    room = math.inf
    for f, limit in rules(_Even(**costs.model_dump())):
        base = f(0.0)
        room = min(room, (limit - base) / max(f(1.0) - base, 1e-12))
    if lot < 1 and room < 1:  # the lower fee leaves room for a little more
        real, low, high = rules(costs), max(0, math.floor(room / lot + 1e-9)), round(1 / lot)
        while high - low > 1:
            mid = (low + high) // 2
            low, high = (mid, high) if all(f(mid * lot) <= limit for f, limit in real) else (low, mid)
        room = low * lot
    return market.round_down(room, price, lot, least)


def path(plan: Plan, price: float) -> list[tuple[float, float]]:
    """The price and stop loss of each step, if every one is bought exactly at its level."""
    out, stop = [], None
    for _ in range(plan.steps):
        stop = stop_for(plan, price, stop)
        out.append((price, stop))
        price = next_level(plan, price)
    return out


def units(plan: Plan, price: float, lot: float, costs: Costs, least: float = 0.0) -> float:
    """How much each step buys, so that no step can break the budget or the most that may be lost."""
    way = path(plan, price)

    def rules(costs):
        out = []
        for k in range(1, plan.steps + 1):
            def buys(q, k=k):
                return [(q, p * HEADROOM) for p, _ in way[:k]]
            out += [(lambda q, b=buys: cost(b(q), costs), plan.budget), (lambda q, b=buys, s=way[k - 1][1]: loss(b(q), s, costs), plan.max_loss)]
        return out
    return _most(rules, costs, min(p for p, _ in way), lot, least)


def fits(plan: Plan, bought: list[tuple[float, float]], price: float, stop: float, lot: float, costs: Costs, least: float = 0.0) -> float:
    """How much a next step can buy, given what the earlier ones really cost."""
    def rules(costs):
        return [(lambda q: cost([*bought, (q, price)], costs), plan.budget), (lambda q: loss([*bought, (q, price)], stop, costs), plan.max_loss)]
    return _most(rules, costs, price, lot, least)


def _average(buys: list[tuple[float, float]]) -> float:
    return sum(q * p for q, p in buys) / sum(q for q, _ in buys)


def schedule(plan: Plan, price: float, lot: float, costs: Costs, currency: str, least: float = 0.0) -> list[dict]:
    """The whole plan in figures, or an error that says what doesn't fit."""
    way, qty = path(plan, price), units(plan, price, lot, costs, least)
    if qty <= 0:
        smallest = min(1.0, math.ceil(least / min(p for p, _ in way) / lot) * lot) if least else lot
        one = [(smallest, p * HEADROOM) for p, _ in way]
        budget, risk = cost(one, costs), max(loss(one[:k + 1], way[k][1], costs) for k in range(plan.steps))
        need = [f"a budget of {currency} {math.ceil(budget):,}"] if budget > plan.budget else []
        need += [f"{currency} {math.ceil(risk):,} as the most you can lose"] if risk > plan.max_loss else []
        raise TraderError(f"Even {f'one lot of {lot:g}' if lot > 1 else f'{smallest:.10g}'} in each step is too much. This plan needs at least {' and '.join(need)}. Fewer steps or a closer stop loss need less.")
    rows, buys = [], []
    for n, (p, stop) in enumerate(way, 1):
        buys.append((qty, p))
        rows.append({"step": n, "price": p, "qty": qty, "spent": cost(buys, costs), "stop": stop, "if_stopped": -loss(buys, stop, costs),
                     "target": _average(buys) * (1 + plan.target_percent / 100) if plan.target_percent else None})
    if plan.kind == "trend" and plan.target_percent:
        early = next((r["step"] for r, after in zip(rows, rows[1:], strict=False) if r["target"] <= after["price"]), None)
        if early:
            raise TraderError(f"The take profit would sell before step {early + 1} is reached. Raise it, leave it out, or put the steps closer together.")
    return rows


# ---- Where a plan trades ----

def _venue(where: str, account_id: str, symbol: str) -> dict:
    """The account, the share, and what trading costs there."""
    if where == "sim":
        info = market.candles(symbol, "1m")[1]
        a = paper.account(int(account_id))
        if info.currency != a["currency"]:
            raise TraderError(f"{info.symbol} trades in {info.currency}, but this account holds {a['currency']}. Use or create a {info.currency} simulation account.")
        return {"account": str(a["id"]), "env": "sim", "label": a["name"], "symbol": info.symbol, "name": info.name, "currency": info.currency, "lot": info.sizes()[0], "least": info.sizes()[1],
                "costs": costs_for(info.symbol, Costs.model_validate(a["costs"])), "power": a["buying_power"], "detail": a}
    if options.parse(symbol):
        raise TraderError("Step plans trade shares, not options.")
    code, a = broker.code_for(symbol), broker.account(account_id)
    _not_real(a)
    symbol, place = broker.symbol_for(code), code.split(".")[0]
    if not a["shares"] or place not in a["markets"]:
        raise TraderError(f"{a['label']} can't trade {symbol}. Moomoo's Paper Trading accounts cover US and Hong Kong shares.")
    info, currency = market.candles(symbol, "1d")[1], broker.MARKETS[place]
    return {"account": a["id"], "env": "paper", "label": a["label"], "symbol": symbol, "name": info.name, "currency": currency, "lot": broker.lot_size(symbol, info), "least": 0.0,
            "costs": costs_for(symbol, default_costs(currency)), "power": a["power"] if a["power"] is not None else a["cash"], "detail": a}


def _not_real(a: dict) -> None:
    if a["real"]:
        raise TraderError("Step plans work in simulation and on Moomoo's Paper Trading accounts only. They can't use real money.")


def _price(symbol: str) -> tuple[float, bool]:
    """The newest price, and whether the market is trading now."""
    t = live.tick(symbol)
    if t and not t.late and t.time and not symbol.startswith("DEMO:"):
        return t.price, db.now() - t.time < 900
    frame = market.candles(symbol, "1m")[0]
    return float(frame["close"].iloc[-1]), db.now() - frame.index[-1].timestamp() < 1800  # free prices of some exchanges come 15 minutes late


def _round(p: dict, price: float) -> float:
    if p["env"] == "paper" or p["symbol"].endswith((".KL", ".HK", ".SI")):
        return runs.round_price(price, p["currency"])
    return float(f"{price:.6g}")


def preview(plan: Plan, where: str, account_id: str, symbol: str) -> dict:
    v = _venue(where, account_id, symbol)
    price, trading = _price(v["symbol"])
    return {"symbol": v["symbol"], "currency": v["currency"], "price": price, "open": trading, "lot": v["lot"], "rows": schedule(plan, price, v["lot"], v["costs"], v["currency"], v["least"])}


# ---- Starting and stopping ----

LEFT = "SELECT plan_id FROM plan_orders GROUP BY plan_id HAVING SUM(CASE side WHEN 'buy' THEN filled ELSE -filled END)>1e-9"


def using(env: str, account_id, symbol: str) -> None:
    """Refuses when a plan already looks after this share, because two programs would trade each other's shares."""
    if db.row(f"SELECT 1 FROM plans WHERE env=? AND account=? AND symbol=? AND (active=1 OR (watching=1 AND id IN ({LEFT})))", (env, str(account_id), symbol)):
        raise TraderError(f"A step plan already trades {symbol} in this account. Stop it and sell its shares first, or use a different account.")


def start(plan: Plan, where: str, account_id: str, symbol: str) -> dict:
    v = _venue(where, account_id, symbol)
    symbol, a = v["symbol"], v["detail"]
    if v["power"] is not None and plan.budget > v["power"]:
        raise TraderError(f"This account can only spend {v['currency']} {v['power']:,.2f}. Use a smaller budget.")
    schedule(plan, _price(symbol)[0], v["lot"], v["costs"], v["currency"], v["least"])
    with _lock, db.LOCK:
        using(v["env"], v["account"], symbol)
        if v["env"] == "sim":
            if db.row("SELECT 1 FROM automations WHERE active=1 AND account_id=? AND symbol=?", (a["id"], symbol)):
                raise TraderError(f"A strategy already trades {symbol} in this account. Stop it first, or use a different account.")
            if any(p["symbol"] == symbol for p in a["positions"]) or db.row("SELECT 1 FROM orders WHERE account_id=? AND symbol=? AND status='open'", (a["id"], symbol)):
                raise TraderError(f"This account already holds {symbol} or has an open order for it, and a simulation account has one stop loss for each symbol. Close those first, or use a different account.")
        elif db.row("SELECT 1 FROM runs WHERE active=1 AND account=? AND symbol=?", (v["account"], symbol)):
            raise TraderError(f"A strategy already trades {symbol} in this account. Stop it first.")
        new = db.run("INSERT INTO plans(account,env,label,symbol,name,currency,kind,spec,lot,least,costs,message,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (v["account"], v["env"], v["label"], symbol, v["name"], v["currency"], plan.kind, plan.model_dump_json(), v["lot"], v["least"], v["costs"].model_dump_json(), "Starting", db.now()))
    _advance(new)
    return get(new)


def _row(plan_id: int) -> dict:
    p = db.row("SELECT * FROM plans WHERE id=?", (plan_id,))
    if not p:
        raise TraderError("That step plan doesn't exist.")
    return p


def _set(plan_id: int, **change) -> None:
    db.run(f"UPDATE plans SET {','.join(f'{k}=?' for k in change)} WHERE id=?", (*change.values(), plan_id))


def stop(plan_id: int) -> dict:
    """No more steps. What the plan bought stays, with its stop loss."""
    with _lock:
        p = _row(plan_id)
        _sync(p)
        _withdraw(p, "The plan was stopped", "buy")
        have = _held(_orders(plan_id))
        _set(plan_id, active=0, message=f"Stopped. Still holding {have:.10g}, with the stop loss" if have else "Stopped")
    return get(plan_id)


def forget(account_id: int) -> None:
    """When a simulation account is reset or deleted, its plans go with its orders."""
    with _lock, db.connect() as c:
        c.execute("DELETE FROM plan_orders WHERE plan_id IN (SELECT id FROM plans WHERE env='sim' AND account=?)", (str(account_id),))
        c.execute("DELETE FROM plans WHERE env='sim' AND account=?", (str(account_id),))


# ---- What a plan did ----

def _orders(plan_id: int) -> list[dict]:
    return db.rows("SELECT * FROM plan_orders WHERE plan_id=? ORDER BY id", (plan_id,))


def _held(orders: list[dict]) -> float:
    return max(0.0, round(sum(o["filled"] * (1 if o["side"] == "buy" else -1) for o in orders), 8))


def _bought(orders: list[dict]) -> list[tuple[float, float]]:
    return [(o["filled"], o["fill_price"]) for o in orders if o["side"] == "buy" and o["filled"]]


def _money(orders: list[dict]) -> float:
    return sum(o["filled"] * (o["fill_price"] or 0) * (1 if o["side"] == "sell" else -1) for o in orders)


def _view(p: dict) -> dict:
    orders, spec = _orders(p["id"]), Plan.model_validate_json(p["spec"])
    have, bought = _held(orders), _bought(orders)
    try:
        price = _price(p["symbol"])[0] if have or p["active"] else None
    except TraderError:
        price = None
    buying = p["active"] and bought and len(bought) < spec.steps and not any(o["side"] == "sell" for o in orders) and p["anchor"]
    return {**{k: p[k] for k in ("id", "account", "env", "label", "symbol", "name", "currency", "kind", "message", "created", "stop")}, "active": bool(p["active"]), "plan": spec.model_dump(),
            "held": have, "done": len(bought), "price": price, "average": _average(bought) if bought else None, "spent": sum(q * x for q, x in bought),
            "target": next((o["target"] for o in reversed(orders) if o["side"] == "buy" and o["filled"]), None),
            "next": next_level(spec, p["anchor"]) if buying else None,
            "result": _money(orders) + (have * price if have else 0) if bought and (price or not have) else None,
            "waiting": next((o for o in reversed(orders) if o["status"] == "waiting"), None),
            "orders": [o for o in orders if o["status"] != "withdrawn"]}


def get(plan_id: int) -> dict:
    return _view(_row(plan_id))


def listing() -> list[dict]:
    return [_view(p) for p in db.rows("SELECT * FROM plans ORDER BY active DESC, id DESC LIMIT 50")]


def order(order_id: int) -> dict:
    """One step for the approval dialog, with the plan it belongs to."""
    o = db.row("SELECT * FROM plan_orders WHERE id=?", (order_id,))
    if not o:
        raise TraderError("That step doesn't exist any more.")
    p = _row(o["plan_id"])
    bought = _bought(_orders(p["id"]))
    return {**o, "plan": _view(p), "if_stopped": -loss([*bought, (o["qty"], o["price"])], o["stop"], Costs.model_validate_json(p["costs"])) if o["stop"] and o["status"] == "waiting" else None}


def waiting() -> list[dict]:
    """Simulated steps that need an answer. Those at Moomoo are counted with its other orders."""
    return db.rows("SELECT o.id,p.symbol FROM plan_orders o JOIN plans p ON p.id=o.plan_id WHERE o.status='waiting' AND p.env='sim' ORDER BY o.id")


# ---- Keeping up with the orders ----

TICKET = {"waiting": "waiting", "sending": "sent", "sent": "sent", "unclear": "sent", "filled": "filled", "cancelled": "cancelled", "failed": "failed", "dismissed": "skipped", "expired": "withdrawn"}


def _source(p: dict) -> str:
    return f"step plan: {NAMES[p['kind']]}"


def _seen(p: dict, o: dict) -> dict | None:
    """What became of an order: its new status and what filled."""
    if p["env"] == "paper":
        t = db.row("SELECT * FROM tickets WHERE id=?", (o["ticket_id"],))
        return {"status": TICKET[t["status"]], "filled": t["filled"], "fill_price": t["fill_price"] or t["price"], "message": t["message"]} if t else None
    if o["status"] == "sending" and not o["order_id"]:  # the app closed in the middle of approving
        x = db.row("SELECT * FROM orders WHERE account_id=? AND symbol=? AND source=? AND role='entry' AND created>=? ORDER BY id DESC", (int(p["account"]), p["symbol"], _source(p), o["time"]))
        if not x:
            return {"status": "failed", "filled": 0, "fill_price": None, "message": "The app closed before this was placed"} if db.now() - o["time"] > 60 else None
        db.run("UPDATE plan_orders SET order_id=? WHERE id=?", (x["id"], o["id"]))
    elif o["order_id"]:
        x = db.row("SELECT * FROM orders WHERE id=?", (o["order_id"],))
    else:
        return None  # waiting for the user
    if x["status"] == "open" and db.now() - x["created"] > 3600:  # approved just before the market closed. A price from tomorrow could break the plan's limits
        try:
            x = paper.cancel(x["id"])
        except TraderError:  # filled a moment ago
            x = db.row("SELECT * FROM orders WHERE id=?", (x["id"],))
    filled = x["status"] == "filled"
    return {"status": {"open": "sent", "rejected": "failed"}.get(x["status"], x["status"]), "filled": x["qty"] if filled else 0, "fill_price": x["fill_price"], "message": x["reason"]}


def _sync(p: dict) -> None:
    for o in _orders(p["id"]):
        if o["status"] not in ("waiting", *GOING):
            continue
        now = _seen(p, o)
        if not now or (now["status"], now["filled"]) == (o["status"], o["filled"]):
            continue
        db.run("UPDATE plan_orders SET status=?, filled=?, fill_price=?, message=?, time=? WHERE id=?", (now["status"], now["filled"], now["fill_price"], now["message"], db.now(), o["id"]))
        if o["side"] == "sell":
            if now["status"] == "skipped" and o["why"] == "stop":
                _set(p["id"], active=0, watching=0, message="You kept the shares after the stop loss was reached, so Trader no longer watches them")
        elif now["filled"]:
            _set(p["id"], anchor=now["fill_price"], stop=max(p["stop"] or 0, o["stop"]))
        elif now["status"] == "skipped":
            _skipped(p, o)
    p.update(_row(p["id"]))


def _skipped(p: dict, o: dict) -> None:
    if any(x["filled"] for x in _orders(p["id"])):
        _set(p["id"], anchor=o["price"])  # asks again after another whole step
    else:
        _set(p["id"], active=0, message="You said no to the first step, so the plan ended")


def _withdraw(p: dict, message: str, side: str) -> None:
    for o in _orders(p["id"]):
        if o["status"] == "waiting" and o["side"] == side:
            if o["ticket_id"]:
                db.run("UPDATE tickets SET status='expired', message=? WHERE id=? AND status='waiting'", (message, o["ticket_id"]))
                if db.row("SELECT status FROM tickets WHERE id=?", (o["ticket_id"],))["status"] != "expired":
                    continue  # the user approved it just now
            db.run("UPDATE plan_orders SET status='withdrawn', message=?, time=? WHERE id=? AND status='waiting'", (message, db.now(), o["id"]))


def _sold(p: dict, qty: float, price: float, why: str, order_id: int | None = None) -> None:
    db.run("INSERT INTO plan_orders(plan_id,side,why,qty,price,status,created,time,order_id,filled,fill_price) VALUES(?,'sell',?,?,?,'filled',?,?,?,?,?)",
           (p["id"], why, qty, price, db.now(), db.now(), order_id, qty, price))


def _reconcile(p: dict) -> None:
    """Notes sales the plan didn't write itself: the stop loss in simulation, and what the user sold."""
    orders = _orders(p["id"])
    have = _held(orders)
    if not have or any(o["status"] in GOING for o in orders):
        return
    if p["env"] == "sim":
        there = (db.row("SELECT qty FROM positions WHERE account_id=? AND symbol=?", (int(p["account"]), p["symbol"])) or {"qty": 0})["qty"]
        gone, known = have - max(0.0, there), {o["order_id"] for o in orders}
        if gone <= 1e-9:
            return
        first = min(o["order_id"] for o in orders if o["side"] == "buy" and o["order_id"])
        for x in db.rows("SELECT * FROM orders WHERE account_id=? AND symbol=? AND side='sell' AND status='filled' AND id>? ORDER BY filled_at DESC, id DESC", (int(p["account"]), p["symbol"], first)):
            if x["id"] in known or gone <= 1e-9:
                continue
            n = min(gone, x["qty"])
            _sold(p, n, x["fill_price"], {"stop": "stop", "target": "target"}.get(x["role"], "you"), x["id"])
            gone -= n
        if gone > 1e-9:
            _sold(p, gone, _price(p["symbol"])[0], "you")
        return
    last = max(o["time"] or 0 for o in orders if o["filled"])
    if db.now() - last < 120:
        return
    there = sum(x["qty"] for x in broker.positions(broker._account(p["account"])) if x["symbol"] == p["symbol"] and x["side"] != "SHORT")
    if there >= have:
        if p["missing"]:
            _set(p["id"], missing=None)
    elif not p["missing"]:
        _set(p["id"], missing=db.now())
    elif db.now() - p["missing"] > 120:  # not just a slow answer
        _withdraw(p, "These shares were sold outside the plan", "sell")
        _sold(p, have - there, _price(p["symbol"])[0], "you")
        _set(p["id"], missing=None)


# ---- Deciding ----

def _advance(plan_id: int) -> None:
    """One look at a plan. Problems are shown with it and tried again later."""
    with _lock:
        p = _row(plan_id)
        try:
            _sync(p)
            _reconcile(p)
            message = _decide(p)
        except TraderError as e:
            message = f"Problem, will retry: {e}"[:300]
        except Exception as e:
            log.exception("Step plan %s failed", plan_id)
            message = f"Problem, will retry: {type(e).__name__}"
        if message:
            _set(plan_id, message=message)


def _decide(p: dict) -> str | None:
    orders, plan = _orders(p["id"]), Plan.model_validate_json(p["spec"])
    have, bought = _held(orders), _bought(orders)
    if any(o["status"] in GOING for o in orders):
        return "An order is on its way"
    sells = [o for o in orders if o["side"] == "sell" and o["filled"]]
    if bought and not have:
        return _finish(p, orders, sells[-1]["why"] if sells else "you")
    price, trading = _price(p["symbol"])
    if have and p["env"] == "paper" and (said := _exits(p, orders, have, price)):
        return said
    if not p["active"]:
        return None
    if sells:
        _withdraw(p, "Some of the shares were sold", "buy")
        _set(p["id"], active=0)
        return f"Some of its shares were sold, so it buys no more. Still holding {have:.10g}, with the stop loss"
    if have and p["env"] == "sim" and (said := _loose(p)):
        _withdraw(p, "The stop loss was changed", "buy")
        return said
    return _step(p, plan, orders, bought, price, trading)


def _finish(p: dict, orders: list[dict], why: str) -> str:
    result = _money(orders)
    said = {"stop": "The stop loss sold everything", "target": "The take profit sold everything"}.get(why, "Everything was sold")
    _withdraw(p, "The plan ended", "buy")
    _set(p["id"], active=0, watching=0)
    alerts.tell(f"Step plan for {p['symbol']} ended", f"{said}. Result before fees: {p['currency']} {result:+,.2f}. {p['label']}.", "plan", p["symbol"])
    return f"{said}. The plan ended"


def _loose(p: dict) -> str | None:
    """In simulation the user can move the stop loss on the chart. A higher one is kept, and without one the plan stops buying."""
    x = db.row("SELECT price FROM orders WHERE account_id=? AND symbol=? AND role='stop' AND status='open'", (int(p["account"]), p["symbol"]))
    if not x or x["price"] < p["stop"] * (1 - 1e-6):
        return f"The stop loss was {'lowered' if x else 'removed'}, so the plan is paused. Set it to {p['stop']:,.6g} or higher to go on"
    if x["price"] > p["stop"]:
        _set(p["id"], stop=x["price"])
        p["stop"] = x["price"]
    return None


def _exits(p: dict, orders: list[dict], have: float, price: float) -> str | None:
    """The stop loss and take profit on a Paper Trading account. The user approves the sale."""
    pending = next((o for o in orders if o["side"] == "sell" and o["status"] == "waiting"), None)
    if pending:
        return f"{'Stop loss' if pending['why'] == 'stop' else 'Take profit'} reached: waiting for your approval to sell"
    if not p["watching"]:
        return None
    last = next(o for o in reversed(orders) if o["side"] == "buy" and o["filled"])
    sells = [o for o in orders if o["side"] == "sell" and o["id"] > last["id"]]
    why = "stop" if price <= p["stop"] else "target" if last["target"] and price >= last["target"] and not any(o["why"] == "target" and o["status"] == "skipped" for o in sells) else None
    if not why:
        return None
    _withdraw(p, "The stop loss or take profit was reached", "buy")
    if any(o["status"] == "failed" and db.now() - o["time"] < 1800 for o in sells):
        return "Moomoo didn't accept the sale. Trader tries again within half an hour"
    level, name = (p["stop"], "stop loss") if why == "stop" else (last["target"], "take profit")
    _write(p, "sell", why, have, price, None, None, f"The price reached the {name} of {level:,.6g} set by your step plan.", f"Sell {have:.10g} {p['symbol']}?")
    return f"{name.capitalize()} reached: waiting for your approval to sell"


def _reached(p: dict, plan: Plan, price: float, slack: float = 0.0) -> bool:
    level = next_level(plan, p["anchor"])
    return price >= level * (1 - slack) if plan.kind == "trend" else price <= level * (1 + slack)


def _outdated(p: dict, plan: Plan, o: dict, bought: list, price: float, trading: bool) -> str | None:
    """Why a step that waits for approval can't be bought as it was written."""
    if not trading:
        return "The market closed before you approved this"
    slack = min(plan.step_percent, plan.stop_percent) / 400
    if abs(price / o["price"] - 1) > max(slack, HEADROOM - 1) or (bought and not _reached(p, plan, price, slack)):
        return "The price moved away before you approved this"
    if fits(plan, bought, price, o["stop"], p["lot"], Costs.model_validate_json(p["costs"]), p["least"]) < o["qty"] - 1e-9:
        return "The price moved, so this step no longer fits your limits"
    return None


def _step(p: dict, plan: Plan, orders: list[dict], bought: list, price: float, trading: bool) -> str:
    n = len(bought) + 1
    old = next((o for o in orders if o["status"] == "waiting" and o["side"] == "buy"), None)
    if old:
        why = _outdated(p, plan, old, bought, price, trading)
        if not why:
            return f"Step {n} of {plan.steps}: waiting for your approval"
        _withdraw(p, why, "buy")
        if any(o["id"] == old["id"] and o["status"] == "waiting" for o in _orders(p["id"])):
            return "An order is on its way"
    holding = f"Holding {_held(orders):.10g}. " if bought else ""
    if not trading:
        return f"{holding}Waiting for the market to open"
    if bought and not _reached(p, plan, price):
        if n > plan.steps:
            return f"All {plan.steps} steps are bought. " + (f"The stop loss rises again at {next_level(plan, p['anchor']):,.6g}" if plan.kind == "trend" else "The stop loss stays where it is")
        level = next_level(plan, p["anchor"])
        if plan.kind == "dip" and level <= p["stop"]:
            return f"{holding}The next step would be below the stop loss, so it buys no more"
        return f"{holding}Step {n} comes at {level:,.6g}"
    failed = next((o for o in reversed(orders) if o["side"] == "buy" and o["status"] in ("failed", "cancelled")), None)
    if failed and db.now() - failed["time"] < 1800:
        return f"Step {n} wasn't bought: {failed['message'] or 'the order was cancelled'}. Trader asks again within half an hour"
    costs, stop = Costs.model_validate_json(p["costs"]), _round(p, stop_for(plan, price, p["stop"]))
    stop = max(stop, p["stop"] or 0)
    if stop >= price:
        return f"{holding}The price is at the stop loss"
    if not bought:
        schedule(plan, price, p["lot"], costs, p["currency"], p["least"])  # says what is missing if the price rose too far
        qty = units(plan, price, p["lot"], costs, p["least"])
    elif n <= plan.steps:
        qty = min(bought[-1][0], fits(plan, bought, price * HEADROOM, stop, p["lot"], costs, p["least"]))
        qty = market.round_down(qty, price, p["lot"], p["least"])
    else:
        qty = 0
    if qty <= 0:  # nothing left to buy, but a rising stop loss keeps following the price
        if plan.kind == "dip":
            return f"{holding}The next step doesn't fit your budget or the most you can lose, so it buys no more"
        _raise(p, price, stop)
        return f"{holding}The stop loss was raised to {stop:,.6g}"
    target = _round(p, _average([*bought, (qty, price)]) * (1 + plan.target_percent / 100)) if plan.target_percent else None
    if target and target <= price:
        return f"{holding}The price is at the take profit"
    why = "The first step of your plan." if not bought else f"The price {'rose' if plan.kind == 'trend' else 'fell'} {abs(price / p['anchor'] - 1) * 100:.1f}% since the last step."
    _write(p, "buy", "step", qty, price, stop, target, f"{NAMES[plan.kind]}, step {n} of {plan.steps}. {why}", f"Step {n} of {plan.steps}: buy {qty:.10g} {p['symbol']}?", n)
    return f"Step {n} of {plan.steps}: waiting for your approval"


def _raise(p: dict, price: float, stop: float) -> None:
    if p["env"] == "sim" and stop > p["stop"]:
        target = db.row("SELECT price FROM orders WHERE account_id=? AND symbol=? AND role='target' AND status='open'", (int(p["account"]), p["symbol"]))
        paper.protect(int(p["account"]), p["symbol"], stop, target["price"] if target else None, _source(p))
    _set(p["id"], anchor=price, stop=stop)


def _write(p: dict, side: str, why: str, qty: float, price: float, stop: float | None, target: float | None, reason: str, title: str, step: int | None = None) -> None:
    ticket_id = None
    if p["env"] == "paper":
        t = broker.create(p["account"], p["symbol"], side, "market", qty, reason=reason, source=_source(p),
                          run={"plan_id": p["id"], "watch_stop": stop, "target": target, "why": why, "expires": db.now() + 86400})
        ticket_id, price = t["id"], t["price"]
    told = db.row("SELECT 1 FROM plan_orders WHERE plan_id=? AND why=? AND COALESCE(step,0)=? AND created>?", (p["id"], why, step or 0, db.now() - QUIET))
    db.run("INSERT INTO plan_orders(plan_id,step,side,why,qty,price,stop,target,reason,created,time,ticket_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
           (p["id"], step, side, why, qty, price, stop, target, reason, db.now(), db.now(), ticket_id))
    if not told:  # a step whose figures were only brought up to date isn't news
        about = f"About {p['currency']} {qty * price:,.2f} at {price:,.6g}" + (f", stop loss {stop:,.6g}" if stop else "")
        alerts.tell(title, f"{reason} {about}. {p['label']}.", "order" if ticket_id else "plan", p["symbol"], ticket_id=ticket_id)


# ---- The user's answer ----

def check_ticket(t: dict, a: dict) -> None:
    """The last look before a step is sent to Moomoo. `t` has the price of this moment."""
    _not_real(a)
    if t["side"] != "buy":
        return
    p = _row(t["plan_id"])
    orders, plan = _orders(p["id"]), Plan.model_validate_json(p["spec"])
    o = next((o for o in orders if o["ticket_id"] == t["id"]), None)
    why = "The plan was stopped" if not p["active"] or not o else _outdated(p, plan, o, _bought(orders), t["price"], True)
    if why:
        raise TraderError(f"{why}. Trader writes it again with new figures if the step still applies.")


def approve(order_id: int) -> dict:
    """Buys one simulated step. Only the user calls this, with the approval dialog."""
    with _lock:
        o = order(order_id)
        p = _row(o["plan_id"])
        if p["env"] != "sim":
            raise TraderError("Approve this one with Moomoo's other orders.")
        if o["status"] != "waiting":
            raise TraderError("This step is no longer waiting for approval. Trader may have written it again with new figures.")
        price, trading = _price(p["symbol"])
        why = _outdated(p, Plan.model_validate_json(p["spec"]), o, _bought(_orders(p["id"])), price, trading)
        if why:
            _withdraw(p, why, "buy")
            raise TraderError(f"{why}. Trader writes it again with new figures if the step still applies.")
        db.run("UPDATE plan_orders SET status='sending', time=? WHERE id=?", (db.now(), order_id))
        try:
            made = paper.place(int(p["account"]), p["symbol"], "buy", "market", o["qty"], stop_loss=o["stop"], take_profit=o["target"], source=_source(p))
        except TraderError as e:
            db.run("UPDATE plan_orders SET status='failed', message=?, time=? WHERE id=?", (str(e), db.now(), order_id))
            raise
        db.run("UPDATE plan_orders SET status='sent', order_id=? WHERE id=?", (made["id"], order_id))
        _advance(p["id"])
    return order(order_id)


def skip(order_id: int) -> dict:
    with _lock:
        o = order(order_id)
        p = _row(o["plan_id"])
        if p["env"] == "sim" and o["status"] == "waiting":
            db.run("UPDATE plan_orders SET status='skipped', time=? WHERE id=?", (db.now(), order_id))
            _skipped(p, o)
            _advance(p["id"])
    return order(order_id)


# ---- Watching ----

def _due(env: str) -> list[dict]:
    return db.rows(f"SELECT * FROM plans WHERE env=? AND (active=1 OR (watching=1 AND id IN ({LEFT})) OR id IN (SELECT plan_id FROM plan_orders WHERE status IN ('waiting','sending','sent')))", (env,))


def tick_sim() -> None:
    due = _due("sim")
    live.want({p["symbol"] for p in due})
    for p in due:
        _advance(p["id"])


def tick_paper() -> None:
    due = _due("paper") if broker.config()["on"] else []
    if not due:
        return
    live.want({p["symbol"] for p in due})
    try:
        broker.accounts()
    except TraderError as e:
        for p in due:
            _set(p["id"], message=f"Waiting for Moomoo: {e}"[:300])
        return
    for p in due:
        _advance(p["id"])


# ---- Testing on past prices ----

def simulate(df: pd.DataFrame, plan: Plan, costs: Costs, lot: float, least: float = 0.0) -> tuple[np.ndarray, list[dict]]:
    """One plan after another, each starting at the open after the last one ended. Inside a bar the order of events isn't known, so the bad ones
    count first: the old stop loss before a new step, and a raised stop loss as soon as the bar's low is under it."""
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    equity, done, cash, pos = np.empty(len(df)), [], plan.budget, None

    def buy(i, price, stop):
        nonlocal cash
        q = pos["qty"] if not pos["buys"] else min(pos["buys"][-1][0], fits(pos["plan"], pos["buys"], price, stop, lot, costs, least))
        q = market.round_down(q, price, lot, least)
        if q > 0:
            cash -= cost([(q, price)], costs)
            pos["fees"] += costs.fee(q, costs.slip(price, True))
            pos["buys"].append((q, price))
            pos["bars"].append(i)
        return q > 0

    def sell(i, price, reason, slip=True):
        nonlocal cash, pos
        qty, at = sum(q for q, _ in pos["buys"]), costs.slip(price, False) if slip else price
        paid = cost(pos["buys"], costs)
        cash += qty * at - costs.fee(qty, at)
        pnl = qty * at - costs.fee(qty, at) - paid
        done.append({"entry_bar": pos["bars"][0], "exit_bar": i, "direction": "long", "qty": qty, "steps": len(pos["buys"]), "entry_price": _average(pos["buys"]), "exit_price": at,
                     "fees": pos["fees"] + costs.fee(qty, at), "pnl": pnl, "return_percent": 100 * pnl / paid, "reason": reason})
        pos = None

    for i in range(len(df)):
        fresh = pos is None
        if fresh:
            money = plan.model_copy(update={"budget": min(plan.budget, cash), "max_loss": min(plan.max_loss, cash)})
            qty = units(money, o[i], lot, costs, least) if cash > 0 else 0
            if qty > 0:
                pos = {"plan": money, "qty": qty, "buys": [], "bars": [], "fees": 0.0, "anchor": o[i], "stop": stop_for(plan, o[i], None)}
                buy(i, o[i], pos["stop"])
        if pos and plan.kind == "dip":  # going down, the steps come before the stop loss
            while len(pos["buys"]) < plan.steps:
                level = next_level(plan, pos["anchor"])
                price = min(o[i], level)
                if l[i] > level or price <= pos["stop"] or not buy(i, price, pos["stop"]):
                    break
                pos["anchor"] = price
        if pos and l[i] <= pos["stop"]:
            sell(i, min(o[i], pos["stop"]), "stop loss")
        while pos and plan.kind == "trend":
            level = next_level(plan, pos["anchor"])
            goal = _average(pos["buys"]) * (1 + plan.target_percent / 100) if plan.target_percent else math.inf
            if h[i] < level or level >= goal:
                break
            price, stop = max(o[i], level), None
            stop = stop_for(plan, price, pos["stop"])
            if len(pos["buys"]) < plan.steps:
                buy(i, price, stop)
            pos["anchor"], pos["stop"] = price, stop
            if l[i] <= stop:
                sell(i, stop, "stop loss")
        if pos and plan.target_percent:
            goal = _average(pos["buys"]) * (1 + plan.target_percent / 100)
            if h[i] >= goal and not (plan.kind == "dip" and i in pos["bars"]):  # the high may have come before that day's step
                sell(i, max(o[i], goal), "take profit", slip=False)
        if pos and i == len(df) - 1:
            sell(i, c[i], "end of test")
        equity[i] = cash + (sum(q for q, _ in pos["buys"]) * c[i] if pos else 0)
    return equity, done


def test(plan: Plan, symbol: str, interval: str = "1d", start: str | None = None, end: str | None = None) -> dict:
    frame, info = market.candles(symbol, interval)
    costs = costs_for(info.symbol, default_costs(info.currency))
    df = market.slice_period(market.closed_bars(frame, interval), start, end)
    if len(df) < backtest.MIN_BARS:
        raise TraderError(f"Only {len(df)} bars in that period. Choose a longer period or a smaller bar size.")
    equity, done = simulate(df, plan, costs, *info.sizes())
    if not done:
        raise TraderError("No plan could start in this period, because the budget or the most you can lose is too small for the smallest order in each step.")
    hold, times = df["close"].to_numpy() / df["open"].iloc[0] * plan.budget, market.chart_times(df.index).tolist()
    for t in done:
        t["entry_time"], t["exit_time"] = times[t["entry_bar"]], times[t["exit_bar"]]
    summary = backtest.metrics(equity, df.index, done, plan.budget)
    warnings = []
    if len(done) < 30:
        warnings.append(f"Only {len(done)} {'plan' if len(done) == 1 else 'plans'} in this test. That's too few to tell skill from luck.")
    if summary["win_rate"] and summary["win_rate"] > 60 and summary["total_return"] < 0:
        warnings.append("Most plans won, but the losing ones cost more than the others made.")
    keep = sorted({*range(0, len(df), max(1, math.ceil(len(df) / 1500))), len(df) - 1})
    return {"symbol": info.symbol, "interval": interval, "instrument": info.as_dict(), "start_time": times[0], "end_time": times[-1], "bars": len(df), "budget": plan.budget,
            "summary": {**summary, "buy_hold_return": 100 * (hold[-1] / plan.budget - 1), "buy_hold_drawdown": 100 * float((1 - hold / np.maximum.accumulate(hold)).max())},
            "worst": min(t["pnl"] for t in done), "steps": [sum(1 for t in done if t["steps"] == n) for n in range(1, plan.steps + 1)],
            "equity": [{"time": times[i], "value": round(float(equity[i]), 2)} for i in keep], "buy_hold": [{"time": times[i], "value": round(float(hold[i]), 2)} for i in keep],
            "plans": done, "warnings": warnings}
