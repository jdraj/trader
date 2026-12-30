"""Runs saved strategies on Moomoo accounts. A strategy only ever writes orders: the user approves each one, buys and sells.

A run keeps its own record of the shares it bought (the `fills` table), so it never sells shares the user bought themselves.
In a real account its stop loss sits at Moomoo. Moomoo's Paper Trading accounts don't take stop orders, so there the app watches the
price and writes a sell order. Either way the stop loss outlives the run: stopping a strategy doesn't leave shares unprotected.
"""
import logging
import math
import time

import pandas as pd

from . import alerts, broker, db, indicators, live, market, options, strategies
from .errors import TraderError
from .strategy import Strategy, costs_for, default_costs, distances, quantity, signals, with_company

log = logging.getLogger("trader.runs")
BARS = {"15m": 900, "30m": 1800, "1h": 3600, "1d": 86400, "1wk": 7 * 86400}  # shorter bars would close before anyone can approve
NAMES = {"15m": "15-minute", "30m": "30-minute", "1h": "hourly", "1d": "daily", "1wk": "weekly"}
GOING = "('sending','sent','unclear')"
DAY = 86400


# ---- Prices ----

def _bars(symbol: str, interval: str) -> tuple[pd.DataFrame, market.Instrument, str]:
    """What signals are worked out from: Moomoo's own prices where the account includes them, otherwise Yahoo's."""
    frame = broker.history(symbol, interval)
    if frame is None:
        frame, info = market.candles(symbol, interval)
        return frame, info, "Yahoo Finance"
    return frame, market.Instrument(symbol, symbol, broker.MARKETS[broker.code_for(symbol).split(".")[0]], str(frame.index.tz), "stock", "Moomoo", ""), "Moomoo"


# ---- Starting and stopping ----

def start(strategy_id: int, account_id: str, symbol: str, interval: str, budget: float) -> dict:
    name, spec = strategies.runnable(strategy_id)
    if spec.direction != "long":
        raise TraderError("Strategies on Moomoo can only buy first. This one sells short.")
    if interval not in BARS:
        raise TraderError("Choose bars of 15 minutes or longer. You approve every order, and shorter bars leave no time for that.")
    if not (math.isfinite(budget) and budget > 0):
        raise TraderError("Say how much money the strategy may use.")
    code, a = broker.code_for(symbol), broker.account(account_id)
    if options.parse(broker.symbol_for(code)) or not a["shares"]:
        raise TraderError("Strategies trade shares, not options. Choose a share, and an account for shares.")
    symbol, place = broker.symbol_for(code), code.split(".")[0]
    env, currency = "real" if a["real"] else "paper", broker.MARKETS[place]
    if place not in a["markets"]:
        raise TraderError(f"{a['label']} can't trade {symbol}." + ("" if a["real"] else " Moomoo's Paper Trading accounts cover US and Hong Kong shares."))
    if why := broker.by_hand(symbol, a["real"]):
        raise TraderError(why)
    if limit_hit(env):
        raise TraderError("Today's loss limit was reached. Strategies can start again tomorrow, or after you raise the limit in Settings.")
    if a["real"]:
        if not broker.config()["real"]:
            raise TraderError("Real-money orders are switched off. You can allow them in Settings, under Moomoo.")
        most = broker.config()["largest"]
        if broker.in_ringgit(budget, currency) > most:
            raise TraderError(f"That is more than your limit of RM{most:,.0f} per buy. Use less money, or change the limit in Settings.")
    from . import plans
    plans.using(env, a["id"], symbol)
    frame, info, source = _bars(symbol, interval)
    closed = market.closed_bars(frame, interval, db.now())
    if closed.empty:
        raise TraderError("There isn't enough price history to start.")
    signals(spec, with_company(spec, closed, symbol, interval))  # surface code errors now rather than overnight
    with db.LOCK:
        if db.row("SELECT 1 FROM runs WHERE active=1 AND account=? AND symbol=?", (a["id"], symbol)):
            raise TraderError(f"Another strategy already trades {symbol} in this account. Stop it first.")
        # The strategy is copied, so later edits don't change what's running. It waits for the next bar.
        new = db.run("INSERT INTO runs(account,env,label,strategy_id,name,spec,symbol,currency,interval,budget,last_bar,message,created,prices) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (a["id"], env, a["label"], strategy_id, name, spec.model_dump_json(), info.symbol, currency, interval, budget,
                      closed.index[-1].timestamp(), "Waiting for the next bar to close", db.now(), source))
    return _row(new)


def _row(run_id: int) -> dict:
    return db.row("SELECT * FROM runs WHERE id=?", (run_id,))


def stop(run_id: int | None = None, env: str | None = None, message: str = "Stopped") -> int:
    """Stops one run, or all of them. Their waiting orders are withdrawn. Shares they hold stay, with their stop loss."""
    found = db.rows("SELECT id FROM runs WHERE active=1 AND (? IS NULL OR id=?) AND (? IS NULL OR env=?)", (run_id, run_id, env, env))
    for r in found:
        db.run("UPDATE runs SET active=0, message=? WHERE id=?", (message, r["id"]))
        _withdraw(r["id"], "The strategy was stopped", "why!='stop'")
    return len(found)


def stop_everything() -> dict:
    """For real money only: stops every strategy, withdraws every order waiting for approval, and cancels buys that Moomoo hasn't filled yet,
    also those placed in Moomoo's own app. Shares and stop losses stay as they are, and so do Paper Trading and simulation."""
    out = {"strategies": stop(env="real"), "withdrawn": 0, "cancelled": 0, "problems": []}
    with db.connect() as c:
        out["withdrawn"] = c.execute("UPDATE tickets SET status='dismissed', message='You stopped everything' WHERE env='real' AND status='waiting' AND COALESCE(why,'')!='stop'").rowcount
    done = set()
    if broker.config()["on"]:
        try:
            for a in [a for a in broker.accounts() if a["real"]]:
                for o in broker.open_buys(a):
                    done |= {o["id"], o["remark"]}
                    try:
                        broker.cancel(a["id"], o["id"])
                        out["cancelled"] += 1
                    except TraderError as e:
                        out["problems"].append(f"Buy {o['qty']:g} {o['symbol']}: {e}")
        except TraderError as e:
            out["problems"].append(f"Trader couldn't look for buys that are still open. {e}")
    for t in db.rows(f"SELECT * FROM tickets WHERE env='real' AND side='buy' AND status IN {GOING}"):
        if t["order_id"] in done or broker.tag(t["id"]) in done:
            continue
        try:
            if broker.cancel_ticket(t):
                out["cancelled"] += 1
        except TraderError as e:
            out["problems"].append(f"Buy {t['qty']:g} {t['symbol']}: {e}")
    return out


def _withdraw(run_id: int, message: str, which: str = "1=1", status: str = "dismissed") -> None:
    db.run(f"UPDATE tickets SET status=?, message=? WHERE run_id=? AND status='waiting' AND {which}", (status, message, run_id))


# ---- What a run holds ----

def _fills(run_id: int) -> list[dict]:
    return db.rows("SELECT * FROM fills WHERE run_id=? ORDER BY id", (run_id,))


def _sum(fills: list[dict]) -> float:
    return round(sum(f["qty"] if f["side"] == "buy" else -f["qty"] for f in fills), 8)


def held(run_id: int) -> float:
    return max(0.0, _sum(_fills(run_id)))


def record(t: dict, leg: str, side: str, filled: float, price: float | None) -> None:
    """Notes what is new since the last look at an order, which can fill in parts."""
    with db.LOCK:
        before = db.row("SELECT COALESCE(SUM(qty),0) AS qty, COALESCE(SUM(qty*price),0) AS value FROM fills WHERE ticket_id=? AND leg=?", (t["id"], leg))
        new = filled - before["qty"]
        if new <= 1e-9:
            return
        price = price or t["price"]
        at = (price * filled - before["value"]) / new
        db.run("INSERT INTO fills(run_id,ticket_id,leg,side,qty,price,time) VALUES(?,?,?,?,?,?,?)", (t["run_id"], t["id"], leg, side, new, at if at > 0 else price, db.now()))


def newest_price(symbol: str) -> float:
    t = live.tick(symbol)
    if t and not t.late:
        return t.price
    return float(market.candles(symbol, "1m")[0]["close"].iloc[-1])


def _value(r: dict, fills: list[dict]) -> float:
    have = _sum(fills)
    return sum(f["qty"] * f["price"] * (1 if f["side"] == "sell" else -1) for f in fills) + (have * newest_price(r["symbol"]) if have > 0 else 0)


def listing() -> list[dict]:
    out = []
    for r in db.rows("SELECT * FROM runs ORDER BY active DESC, id DESC LIMIT 100"):
        fills = _fills(r["id"])
        try:
            result = _value(r, fills) if fills else None
        except TraderError:
            result = None
        have, waiting = max(0.0, _sum(fills)), db.row("SELECT id FROM tickets WHERE run_id=? AND status='waiting' ORDER BY id DESC", (r["id"],))
        if not waiting and "waiting for your approval" in r["message"].lower():  # it was answered since
            r["message"] = f"Holding {have:g} shares" if have else "Waiting for the next bar to close"
        out.append({**{k: v for k, v in r.items() if k not in ("spec", "missing")}, "active": bool(r["active"]), "held": have, "result": result, "waiting": waiting})
    return out


# ---- The daily loss limit ----

def today() -> int:
    """Days start at midnight UTC, 8 am in Malaysia. No market this app trades is in its regular session then."""
    return int(db.now() // DAY)


def limit_hit(env: str) -> bool:
    return db.get_setting(f"loss_hit_{env}") == today()


def clear_limit() -> None:
    for env in ("paper", "real"):
        db.set_setting(f"loss_hit_{env}", None)


def day_result(env: str) -> float:
    """What strategies in these accounts made or lost today in ringgit, before fees, counting shares they still hold."""
    begins, total = today() * DAY, 0.0
    for r in db.rows("SELECT * FROM runs WHERE env=? AND (active=1 OR id IN (SELECT run_id FROM fills WHERE time>=?))", (env, begins)):
        fills = _fills(r["id"])
        new, had = [f for f in fills if f["time"] >= begins], _sum([f for f in fills if f["time"] < begins])
        if not fills or (not new and had <= 0):
            continue
        result = _value(r, new) if had <= 0 else sum(f["qty"] * f["price"] * (1 if f["side"] == "sell" else -1) for f in new) + _sum(fills) * newest_price(r["symbol"])
        if had > 0:
            result -= had * market.close_before(r["symbol"], begins)
        total += broker.in_ringgit(result, r["currency"])
    return total


def day() -> dict:
    out = {"limit": broker.config()["day_loss"]}
    for env in ("paper", "real"):
        try:
            out[env] = {"result": day_result(env), "hit": limit_hit(env)}
        except TraderError:
            out[env] = {"result": None, "hit": limit_hit(env)}
    return out


def _check_limit() -> None:
    limit = broker.config()["day_loss"]
    for env in ("paper", "real"):
        if limit_hit(env) or not db.row("SELECT 1 FROM runs WHERE env=? AND active=1", (env,)):
            continue
        lost = -day_result(env)
        if lost >= limit:
            db.set_setting(f"loss_hit_{env}", today())
            n = stop(env=env, message="Stopped by the daily loss limit")
            db.run("UPDATE tickets SET status='dismissed', message='Daily loss limit reached' WHERE env=? AND side='buy' AND status='waiting'", (env,))
            alerts.tell("Daily loss limit reached", f"Strategies in your {'real-money' if env == 'real' else 'Paper Trading'} account lost about RM{lost:,.0f} today, so Trader stopped {'it' if n == 1 else f'all {n}'}. "
                        "It won't buy there again until tomorrow. Shares they hold stay, with their stop loss.", "order")


# ---- Writing orders ----

def _tick_size(price: float, currency: str) -> float:
    """A price step the exchange accepts. Where the steps changed lately, one that is valid before and after."""
    steps = {"USD": [(1, .0001), (math.inf, .01)], "MYR": [(1, .005), (10, .01), (100, .02), (math.inf, .1)], "SGD": [(.2, .001), (1, .005), (math.inf, .01)],
             "HKD": [(.25, .001), (.5, .005), (10, .01), (20, .02), (50, .1), (100, .05), (200, .1), (500, .2), (1000, .5), (2000, 1), (5000, 2), (math.inf, 5)]}[currency]
    return next(step for below, step in steps if price < below)


def round_price(price: float, currency: str) -> float:
    step = _tick_size(price, currency)
    return round(math.floor(price / step + 1e-6) * step, 6)


def _write(r: dict, side: str, qty: float, why: str, said: str, bar: float | None = None, watch_stop: float | None = None, target: float | None = None) -> dict | None:
    real = r["env"] == "real"
    until = db.now() + (min(max(BARS[r["interval"]], broker.VALID_FOR), DAY) if side == "buy" else DAY)
    t = broker.create(r["account"], r["symbol"], side, "market", qty, stop_loss=watch_stop if real else None, reason=said, source=f"strategy: {r['name']}",
                      run={"run_id": r["id"], "bar": bar, "watch_stop": None if real else watch_stop, "target": target, "why": why, "expires": until})
    if side == "buy" and not _row(r["id"])["active"]:  # stopped while this was being written
        _withdraw(r["id"], "The strategy was stopped")
        return None
    about = f"About {r['currency']} {t['qty'] * t['price']:,.0f} at {t['price']:,.6g}" + (f", stop loss {watch_stop:,.6g}" if watch_stop else "")
    alerts.tell(f"Real money: {side} {qty:g} {r['symbol']}?" if real else f"{side.capitalize()} {qty:g} {r['symbol']}?",
                f"{said} {about}. {r['label']}.", "order", r["symbol"], ticket_id=t["id"])
    return t


def _bar_name(r: dict, bar: pd.Timestamp) -> str:
    return f"{NAMES[r['interval']]} bar of {bar:%d %b}" + ("" if BARS[r["interval"]] >= DAY else f", {bar:%H:%M}")


def step(r: dict) -> None:
    """One decision per closed bar."""
    frame, info, source = _bars(r["symbol"], r["interval"])
    if source != r["prices"]:
        db.run("UPDATE runs SET prices=? WHERE id=?", (source, r["id"]))
    closed = market.closed_bars(frame, r["interval"], db.now())
    if closed.empty or closed.index[-1].timestamp() <= r["last_bar"]:
        return
    spec, bar = Strategy.model_validate_json(r["spec"]), closed.index[-1]
    entries, exits, _ = signals(spec, with_company(spec, closed, r["symbol"], r["interval"]))
    entry, exit_, have = bool(entries.iloc[-1]), bool(exits.iloc[-1]), held(r["id"])
    _withdraw(r["id"], "A newer bar closed before you approved this", "side='buy'", "expired")
    last = db.row("SELECT * FROM tickets WHERE run_id=? ORDER BY id DESC", (r["id"],))
    message = "No signal on the last bar"
    if last and last["status"] in ("sending", "sent", "unclear"):
        message = "An order is at Moomoo"
    elif have and exit_:
        message = "Exit signal: waiting for your approval to sell"
        if last["status"] != "waiting":
            _write(r, "sell", have, "signal", f"{r['name']} gave its exit signal on the {_bar_name(r, bar)}.", bar.timestamp())
    elif have:
        message = "Waiting for your approval to sell" if last["status"] == "waiting" else f"Holding {have:g} shares"
    elif entry and not exit_:
        if last and last["side"] == "buy" and last["status"] == "dismissed" and last["bar"] and bool(entries[[x.timestamp() >= last["bar"] for x in entries.index]].all()):
            message = "You dismissed this signal. Waiting for a new one"
        else:
            message = _enter(r, spec, closed, info, bar)
    db.run("UPDATE runs SET last_bar=?, message=? WHERE id=? AND active=1", (bar.timestamp(), message, r["id"]))


def _refused(r: dict, why: str) -> str:
    alerts.tell(f"Skipped a buy signal for {r['symbol']}", f"{r['name']}: {why} {r['label']}.", "order", r["symbol"])
    return f"Buy signal, but skipped. {why}"


def _enter(r: dict, spec: Strategy, closed: pd.DataFrame, info, bar: pd.Timestamp) -> str:
    price, lot = broker.quote(r["symbol"])["price"], broker.lot_size(r["symbol"], info)
    stop_d, target_d = distances(spec, price, float(indicators.atr(closed)["value"].iloc[-1]))
    qty = quantity(spec, r["budget"], price, stop_d, lot, costs_for(r["symbol"], default_costs(r["currency"])))
    if qty <= 0:
        return f"Buy signal, but {r['currency']} {r['budget']:,.0f} isn't enough for {f'one lot of {lot:g}' if lot > 1 else 'one share'}"
    from . import guard
    stop_at = round_price(price - stop_d, r["currency"]) if stop_d and stop_d < price else None
    if stop_d and not stop_at:
        return "Buy signal, but its stop loss would be below zero"
    goal = round_price(price + target_d, r["currency"]) if target_d else None
    try:
        made = _write(r, "buy", qty, "entry", f"{r['name']} gave its buy signal on the {_bar_name(r, bar)}.", bar.timestamp(), stop_at, goal)
    except guard.Refused as e:  # trying again before the next bar wouldn't change much
        return _refused(r, str(e))
    return "Buy signal: waiting for your approval" if made else "Stopped"


def watch(r: dict) -> None:
    """Stop losses that Moomoo can't hold, and take profits. Stop losses are watched even after the run is stopped."""
    have = held(r["id"])
    if not have:
        return
    live.want([r["symbol"]])
    tickets = db.rows("SELECT * FROM tickets WHERE run_id=? ORDER BY id DESC LIMIT 200", (r["id"],))
    bought = next((t for t in tickets if t["side"] == "buy" and t["filled"]), None)
    if not bought:
        return
    since = [t for t in tickets if t["id"] > bought["id"] and t["side"] == "sell"]
    price = newest_price(r["symbol"])
    why = "stop" if bought["watch_stop"] and price <= bought["watch_stop"] else "target" if bought["target"] and r["active"] and price >= bought["target"] else None
    if not why or bought["status"] != "filled" or any(t["status"] in ("waiting", "sending", "sent", "unclear") or (t["why"] == why and t["status"] == "dismissed") for t in since):
        return  # a sell is on its way, or the user said no to this one
    if any(t["status"] == "failed" and db.now() - t["created"] < 1800 for t in since):
        return  # Moomoo refused it a moment ago
    level = bought["watch_stop"] if why == "stop" else bought["target"]
    if _write(r, "sell", have, why, f"The price reached the {'stop loss' if why == 'stop' else 'take profit'} of {level:,.6g} set by {r['name']}."):
        db.run("UPDATE runs SET message=? WHERE id=? AND active=1", ("Stop loss reached: waiting for your approval to sell" if why == "stop" else "Take profit reached: waiting for your approval to sell", r["id"]))


# ---- Keeping up with Moomoo ----

def release(t: dict, a: dict) -> None:
    """Before a run sells, its stop loss at Moomoo has to go, because both would sell the same shares."""
    for b in db.rows("SELECT * FROM tickets WHERE run_id=? AND side='buy' AND stop_state IN ('placed','waiting')", (t["run_id"],)):
        if b["stop_state"] == "waiting":
            broker.claim(b["id"], "stop_state", "waiting", "released")
            continue
        if not broker.claim(b["id"], "stop_state", "placed", "releasing"):
            continue
        try:
            broker.cancel(a["id"], b["stop_order_id"])
        except TraderError as e:
            log.info("Cancelling the stop loss of ticket %s: %s", b["id"], e)  # it may just have been filled, which the look below shows
        for _ in range(12):
            o = broker.find_stop(b, a)
            if o and not o["open"]:
                break
            time.sleep(0.5)
        else:
            db.run("UPDATE tickets SET stop_state='placed' WHERE id=? AND stop_state='releasing'", (b["id"],))
            raise TraderError("Moomoo hasn't cancelled the stop loss for these shares yet, so nothing was sent. Try again in a moment.")
        _stop_ended(b, o, expected=True)


def _stop_ended(b: dict, o: dict, expected: bool = False) -> None:
    record(b, f"stop{b['stop_n']}", "sell", o["filled"], o["fill_price"])
    left = held(b["run_id"])
    if expected or (o["filled"] and left):  # what is left gets a new stop loss, unless a sale is under way
        state = "released" if left else "filled"
    else:
        state = "filled" if o["filled"] else "gone"
    db.run("UPDATE tickets SET stop_state=?, stop_n=stop_n+1, stop_order_id=NULL, stop_message=? WHERE id=?",
           (state, "It was cancelled at Moomoo, so these shares have no stop loss." if state == "gone" else None, b["id"]))
    if o["filled"]:
        _withdraw(b["run_id"], "The stop loss sold these shares", "side='sell'")
        alerts.tell(f"Stop loss sold {o['filled']:g} {b['symbol']}", f"At {o['fill_price'] or b['stop_loss']:,.6g}, bought at {b['fill_price'] or b['price']:,.6g}. {b['label']}.", "order", b["symbol"])
    elif state == "gone":
        alerts.tell(f"No stop loss for {b['symbol']}", f"It was cancelled at Moomoo, so {left:g} shares have no protection. {b['label']}.", "order", b["symbol"])


def sent(t: dict) -> None:
    """Called whenever an order of a run was looked up at Moomoo."""
    record(t, "order", t["side"], t["filled"], t["fill_price"])
    if t["side"] == "sell" and not held(t["run_id"]):
        db.run("UPDATE tickets SET stop_state=NULL WHERE run_id=? AND stop_state IN ('released','failed','gone')", (t["run_id"],))


def follow_stop(b: dict, a: dict) -> None:
    """Brings the stop loss of a run's buy up to date. Called while no approval is under way."""
    if b["stop_state"] in ("placed", "releasing"):
        o = broker.find_stop(b, a)
        if o and not o["open"]:
            _stop_ended(b, o, expected=b["stop_state"] == "releasing")
        elif o and b["stop_state"] == "releasing":  # the app closed before Moomoo took the cancellation
            db.run("UPDATE tickets SET stop_state='placed' WHERE id=?", (b["id"],))
        b = broker.ticket(b["id"])
    if b["stop_state"] == "released" and not db.row(f"SELECT 1 FROM tickets WHERE run_id=? AND side='sell' AND status IN {GOING}", (b["run_id"],)):
        db.run("UPDATE tickets SET stop_state=? WHERE id=?", ("waiting" if held(b["run_id"]) else None, b["id"]))


def _sold_elsewhere(r: dict, a: dict) -> None:
    """Shares the user sold in the Moomoo app are no longer the run's to sell."""
    have, last = held(r["id"]), db.row("SELECT MAX(time) AS time FROM fills WHERE run_id=?", (r["id"],))["time"] or 0
    if not have or db.now() - last < 120 or db.row(f"SELECT 1 FROM tickets WHERE run_id=? AND (status IN {GOING} OR stop_state IN ('sending','unclear','releasing'))", (r["id"],)):
        return
    there = sum(p["qty"] for p in broker.positions(a) if p["symbol"] == r["symbol"] and p["side"] != "SHORT")
    if there >= have:
        if r["missing"]:
            db.run("UPDATE runs SET missing=NULL WHERE id=?", (r["id"],))
    elif not r["missing"]:
        db.run("UPDATE runs SET missing=? WHERE id=?", (db.now(), r["id"]))
    elif db.now() - r["missing"] > 120:  # not just a slow answer
        bought = db.row("SELECT ticket_id FROM fills WHERE run_id=? AND side='buy' ORDER BY id DESC", (r["id"],))["ticket_id"]
        db.run("INSERT INTO fills(run_id,ticket_id,leg,side,qty,price,time) VALUES(?,?,?,?,?,?,?)", (r["id"], bought, "elsewhere", "sell", have - there, newest_price(r["symbol"]), db.now()))
        db.run("UPDATE runs SET missing=NULL, message=? WHERE id=?", (f"{have - there:g} shares were sold outside this strategy", r["id"]))
        _withdraw(r["id"], "These shares were sold outside this strategy", "side='sell'")


def tick() -> None:
    if not broker.config()["on"]:
        return
    for r in db.rows("SELECT * FROM runs WHERE active=1 AND env='real'"):  # started before Trader knew that Moomoo doesn't take these
        if why := broker.by_hand(r["symbol"], True):
            stop(r["id"], message=f"Stopped. {why}")
            alerts.tell(f"Stopped {r['name']} on {r['symbol']}", f"{why} {r['label']}.", "order", r["symbol"])
    due = db.rows("SELECT * FROM runs WHERE active=1 OR id IN (SELECT run_id FROM fills GROUP BY run_id HAVING SUM(CASE side WHEN 'buy' THEN qty ELSE -qty END)>0)")
    if not due:
        return
    try:
        accounts = {a["id"]: a for a in broker.accounts()}
    except TraderError as e:
        db.run("UPDATE runs SET message=? WHERE active=1", (f"Waiting for Moomoo: {e}"[:300],))
        return
    live.want({r["symbol"] for r in due if r["active"]})
    try:
        _check_limit()
    except TraderError as e:
        log.warning("Couldn't work out today's result: %s", e)
    with broker.one_look():
        for r in due:
            try:
                if r["account"] in accounts:
                    _sold_elsewhere(r, accounts[r["account"]])
                elif r["active"]:
                    raise TraderError(f"{r['label']} isn't in the login OpenD uses now.")
                watch(r)
                if r["active"] and _row(r["id"])["active"]:
                    step(r)
                if r["message"].startswith(("Problem", "Waiting for Moomoo")):  # over now, unless the step above said something new
                    db.run("UPDATE runs SET message=? WHERE id=? AND message=?", (f"Holding {held(r['id']):g} shares" if held(r["id"]) else "Waiting for the next bar to close", r["id"], r["message"]))
            except Exception as e:
                if not isinstance(e, TraderError):
                    log.exception("Run %s failed", r["id"])
                db.run("UPDATE runs SET message=? WHERE id=? AND active=1", (f"Problem, will retry: {e}"[:300], r["id"]))
