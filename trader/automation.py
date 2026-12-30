"""Runs saved strategies on simulation accounts, one decision per closed bar."""
import logging
import threading

from . import db, indicators, market, paper, strategies
from .errors import TraderError
from .strategy import Costs, Strategy, costs_for, distances, quantity, signals, with_company

log = logging.getLogger("trader.automation")
EVERY = 15


def start(strategy_id: int, account_id: int, symbol: str, interval: str) -> dict:
    name, spec = strategies.runnable(strategy_id)
    acct = paper.account(account_id)
    frame, info = market.candles(symbol, interval)
    if info.currency != acct["currency"]:
        raise TraderError(f"{info.symbol} trades in {info.currency}, but this account holds {acct['currency']}.")
    from . import plans
    plans.using("sim", account_id, info.symbol)
    closed = market.closed_bars(frame, interval)
    if closed.empty:
        raise TraderError("There isn't enough price history to start.")
    signals(spec, with_company(spec, closed, info.symbol, interval))  # surface code errors now rather than overnight
    with db.LOCK:
        if db.row("SELECT 1 FROM automations WHERE active=1 AND account_id=? AND symbol=?", (account_id, info.symbol)):
            raise TraderError(f"Another automation already trades {info.symbol} in this account. Stop it first, "
                              "or use a different account.")
        # The strategy is copied, so later edits don't change what's running. It waits for the next bar.
        new = db.run("INSERT INTO automations(account_id,strategy_id,name,spec,symbol,interval,last_bar,message,created) "
                     "VALUES(?,?,?,?,?,?,?,?,?)",
                     (account_id, strategy_id, name, spec.model_dump_json(), info.symbol, interval,
                      closed.index[-1].timestamp(), "Waiting for the next bar to close", db.now()))
    return db.row("SELECT * FROM automations WHERE id=?", (new,))


def stop(automation_id: int | None = None) -> int:
    """Stops one automation, or all of them. Open positions and their stops stay in place."""
    with db.LOCK, db.connect() as c:
        where, args = (" AND id=?", (automation_id,)) if automation_id is not None else ("", ())
        return c.execute(f"UPDATE automations SET active=0, message='Stopped' WHERE active=1{where}", args).rowcount


def listing() -> list[dict]:
    return db.rows("SELECT id,account_id,strategy_id,name,symbol,interval,active,last_bar,message,created "
                   "FROM automations ORDER BY active DESC, id DESC LIMIT 100")


def step(a: dict) -> None:
    frame, info = market.candles(a["symbol"], a["interval"])
    closed = market.closed_bars(frame, a["interval"])
    if closed.empty or closed.index[-1].timestamp() <= a["last_bar"]:
        return
    spec = Strategy.model_validate_json(a["spec"])
    entry, exit_, _ = signals(spec, with_company(spec, closed, a["symbol"], a["interval"]))
    entry, exit_ = bool(entry.iloc[-1]), bool(exit_.iloc[-1])
    with db.LOCK:
        if not db.row("SELECT 1 FROM automations WHERE id=? AND active=1", (a["id"],)):
            return  # stopped while signals were being worked out
        acct = paper.account(a["account_id"])
        held = next((p for p in acct["positions"] if p["symbol"] == a["symbol"]), None)
        source, message = f"automation: {a['name']}", "No signal on the last bar"
        # Entries still waiting from an earlier bar are out of date.
        for o in db.rows("SELECT id FROM orders WHERE account_id=? AND symbol=? AND status='open' AND role='entry' AND source=?",
                         (a["account_id"], a["symbol"], source)):
            paper.cancel(o["id"])
        side = 1 if spec.direction == "long" else -1
        if held and exit_ and held["qty"] * side > 0:
            paper.close_position(a["account_id"], a["symbol"], source)
            message = "Exit signal: closing order sent"
        elif held:
            message = "Holding a position"
        elif entry and not exit_:
            price = float(closed["close"].iloc[-1])
            atr = float(indicators.atr(closed)["value"].iloc[-1])
            stop_d, target_d = distances(spec, price, atr)
            costs = costs_for(a["symbol"], Costs.model_validate(acct["costs"]))
            # Leave room for the price to move a little before the order fills.
            lot, least = info.sizes(side > 0)
            qty = quantity(spec, acct["equity"], price, stop_d, lot, costs, least)
            room = quantity(Strategy.model_validate({**spec.model_dump(), "sizing": {"type": "equity_percent", "value": 100}}),
                            acct["buying_power"] * 0.99, price, None, lot, costs, least)
            qty = min(qty, room)
            if qty > 0:
                paper.place(a["account_id"], a["symbol"], "buy" if side > 0 else "sell", "market", qty,
                            source=source, stop_distance=stop_d, target_distance=target_d)
                message = f"Entry signal: order for {qty:.10g} sent"
            else:
                message = "Entry signal, but not enough buying power for one order"
        db.run("UPDATE automations SET last_bar=?, message=? WHERE id=?",
               (closed.index[-1].timestamp(), message, a["id"]))


def tick() -> None:
    for a in db.rows("SELECT * FROM automations WHERE active=1"):
        try:
            step(a)
        except Exception as e:
            if not isinstance(e, TraderError):
                log.exception("Automation %s failed", a["id"])
            db.run("UPDATE automations SET message=? WHERE id=?", (f"Problem, will retry: {e}"[:300], a["id"]))


class Worker:
    """Background thread that repeats a few jobs, such as filling simulated orders and running automations."""

    def __init__(self, *jobs, every: float = EVERY):
        self._jobs, self._every = jobs, every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="trader-worker", daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            for job in self._jobs:
                try:
                    job()
                except Exception:
                    log.exception("Background job failed")
            self._stop.wait(self._every)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=5)
