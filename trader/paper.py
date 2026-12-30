"""Simulation accounts: orders, fills and positions with pretend money and real prices.

Orders fill against one-minute bars that started after the order was placed, so an order can never
use a price from before it existed. If the app was closed, it catches up from recent bars.
"""
import json
import logging
import math

from . import db, live, market
from .errors import TraderError
from .strategy import Costs, costs_for, default_costs

log = logging.getLogger("trader.paper")
FRESH = 150  # a one-minute bar this recent (seconds) means the market is trading now


def create_account(name: str, currency: str, cash: float, costs: Costs | None = None) -> dict:
    name, currency = name.strip(), currency.strip().upper()
    if not name or len(name) > 60:
        raise TraderError("Give the account a name of up to 60 characters.")
    if len(currency) != 3 or not currency.isalpha():
        raise TraderError("Currency must be a three-letter code such as USD or MYR.")
    if not (math.isfinite(cash) and 0 < cash <= 1e12):
        raise TraderError("Starting cash must be more than zero.")
    costs = costs or default_costs(currency)
    new = db.run("INSERT INTO accounts(name,currency,starting_cash,cash,costs,created) VALUES(?,?,?,?,?,?)",
                 (name, currency, cash, cash, costs.model_dump_json(), db.now()))
    _snapshot(new, cash)
    return account(new)


def _account_row(account_id: int) -> dict:
    a = db.row("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not a:
        raise TraderError("That simulation account doesn't exist.")
    return a


def account(account_id: int) -> dict:
    a = _account_row(account_id)
    a["costs"] = json.loads(a["costs"])
    a["positions"] = db.rows("SELECT symbol,qty,avg_price,last_price FROM positions WHERE account_id=? ORDER BY symbol",
                             (account_id,))
    for p in a["positions"]:
        p["value"] = p["qty"] * p["last_price"]
        p["unrealized"] = p["qty"] * (p["last_price"] - p["avg_price"])
    a["equity"] = a["cash"] + sum(p["value"] for p in a["positions"])
    a["buying_power"] = max(0.0, a["equity"] - sum(abs(p["value"]) for p in a["positions"]))
    done = db.row("SELECT COUNT(*) n, COALESCE(SUM(realized),0) realized, COALESCE(SUM(fees),0) fees, "
                  "COALESCE(SUM(realized>0),0) wins, COUNT(realized) closed FROM orders "
                  "WHERE account_id=? AND status='filled'", (account_id,))
    a["stats"] = done
    return a


def accounts() -> list[dict]:
    return [account(r["id"]) for r in db.rows("SELECT id FROM accounts ORDER BY id")]


def _snapshot(account_id: int, equity: float) -> None:
    db.run("INSERT OR REPLACE INTO equity_history VALUES(?,?,?)", (account_id, db.now(), equity))


def record_equity() -> None:
    """Save a point on each account's equity line, at most every five minutes and only when it moved."""
    for a in accounts():
        last = db.row("SELECT time,equity FROM equity_history WHERE account_id=? ORDER BY time DESC LIMIT 1", (a["id"],))
        if not last or (db.now() - last["time"] >= 300 and abs(a["equity"] - last["equity"]) >= 0.005):
            _snapshot(a["id"], a["equity"])


def history(account_id: int) -> list[dict]:
    _account_row(account_id)
    points = db.rows("SELECT time,equity value FROM equity_history WHERE account_id=? ORDER BY time", (account_id,))
    step = max(1, len(points) // 1500)
    return points[::step] + (points[-1:] if points and (len(points) - 1) % step else [])


def orders(account_id: int, limit: int = 200) -> list[dict]:
    _account_row(account_id)
    return db.rows("SELECT * FROM orders WHERE account_id=? ORDER BY status='open' DESC, COALESCE(filled_at,created) DESC, "
                   "id DESC LIMIT ?", (account_id, limit))


def _forget_notes(c, account_id: int) -> None:
    """Order numbers can be used again after a reset, so what the journal knows about the old ones has to go, and suggested trades let go of them."""
    c.execute("UPDATE suggestions SET order_id=NULL WHERE order_id IN (SELECT id FROM orders WHERE account_id=?)", (account_id,))
    for table in ("journal_notes", "journal_reviews", "journal_measures"):
        c.execute(f"DELETE FROM {table} WHERE key IN (SELECT 's' || id FROM orders WHERE account_id=?)", (account_id,))


def reset_account(account_id: int) -> dict:
    with db.LOCK, db.connect() as c:
        _forget_notes(c, account_id)
        c.execute("DELETE FROM orders WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM positions WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM equity_history WHERE account_id=?", (account_id,))
        c.execute("UPDATE automations SET active=0, message='Stopped: the account was reset' WHERE account_id=?", (account_id,))
        c.execute("UPDATE accounts SET cash=starting_cash WHERE id=?", (account_id,))
    from . import plans
    plans.forget(account_id)
    fresh = account(account_id)
    _snapshot(account_id, fresh["equity"])
    return fresh


def delete_account(account_id: int) -> None:
    with db.LOCK:
        _account_row(account_id)
        with db.connect() as c:
            _forget_notes(c, account_id)
            c.execute("DELETE FROM accounts WHERE id=?", (account_id,))
    from . import plans
    plans.forget(account_id)


def _live_price(symbol, frame) -> float | None:
    """Latest price if the market is trading right now."""
    return live.fresh(symbol) or _bar_price(frame)


def _bar_price(frame) -> float | None:
    return float(frame["close"].iloc[-1]) if db.now() - frame.index[-1].timestamp() < FRESH else None


def place(account_id: int, symbol: str, side: str, type_: str, qty: float, price: float | None = None,
          stop_loss: float | None = None, take_profit: float | None = None, source: str = "you",
          stop_distance: float | None = None, target_distance: float | None = None) -> dict:
    symbol = market.clean_symbol(symbol)
    if side not in ("buy", "sell") or type_ not in ("market", "limit", "stop"):
        raise TraderError("An order is buy or sell, and market, limit or stop.")
    for label, value in (("Quantity", qty), ("Price", price), ("Stop loss", stop_loss), ("Take profit", take_profit)):
        if value is not None and not (math.isfinite(value) and value > 0):
            raise TraderError(f"{label} must be more than zero.")
    if type_ != "market" and price is None:
        raise TraderError(f"A {type_} order needs a price.")
    frame, info = market.candles(symbol, "1m")
    lot = info.sizes()[0]
    if abs(round(qty / lot) * lot - qty) > 1e-9 + qty * 1e-12:
        raise TraderError(f"{symbol} trades in multiples of {lot:g}.")
    last = live.fresh(symbol) or float(frame["close"].iloc[-1])
    ref = last if type_ == "market" else price
    sign = 1 if side == "buy" else -1
    if stop_loss is not None and sign * (ref - stop_loss) <= 0:
        raise TraderError(f"The stop loss must be {'below' if sign > 0 else 'above'} the entry price ({ref:g}).")
    if take_profit is not None and sign * (take_profit - ref) <= 0:
        raise TraderError(f"The take profit must be {'above' if sign > 0 else 'below'} the entry price ({ref:g}).")
    if type_ == "stop" and sign * (price - last) <= 0:
        raise TraderError(f"A {side} stop order must be {'above' if sign > 0 else 'below'} the current price ({last:g}).")
    with db.LOCK:
        acct = _account_row(account_id)
        if info.currency != acct["currency"]:
            raise TraderError(f"{symbol} trades in {info.currency}, but this account holds {acct['currency']}. "
                              f"Use or create a {info.currency} simulation account.")
        if info.fractional and not market.whole(qty):
            held = (db.row("SELECT qty FROM positions WHERE account_id=? AND symbol=?", (account_id, symbol)) or {"qty": 0.0})["qty"]
            if problem := _part_short(info, held + sign * qty):
                raise TraderError(problem)
            if held * sign >= 0 and qty * ref < market.LEAST - 1e-6:
                raise TraderError(f"An order for part of a share must be worth at least {info.currency} {market.LEAST:g}. This one is worth {qty * ref:,.2f}.")
        if type_ == "market":
            with db.connect() as c:
                problem = _cannot_afford(c, acct, symbol, sign * qty, last)
            if problem:
                raise TraderError(problem)
        t = db.now()
        order_id = db.run(
            "INSERT INTO orders(account_id,symbol,side,type,qty,price,stop_loss,take_profit,stop_distance,"
            "target_distance,source,created,checked_until) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (account_id, symbol, side, type_, qty, price, stop_loss, take_profit, stop_distance, target_distance,
             source, t, t))
        trading = _live_price(symbol, frame)
        if type_ == "market" and trading:
            with db.connect() as c:
                _fill(c, dict(c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()), trading, t, info)
        return db.row("SELECT * FROM orders WHERE id=?", (order_id,))


def cancel(order_id: int) -> dict:
    with db.LOCK, db.connect() as c:
        done = c.execute("UPDATE orders SET status='cancelled', reason='Cancelled' WHERE id=? AND status='open'", (order_id,))
        if not done.rowcount:
            raise TraderError("That order is no longer open.")
    return db.row("SELECT * FROM orders WHERE id=?", (order_id,))


def close_position(account_id: int, symbol: str, source: str = "you") -> dict:
    symbol = market.clean_symbol(symbol)
    with db.LOCK:
        p = db.row("SELECT * FROM positions WHERE account_id=? AND symbol=?", (account_id, symbol))
        if not p:
            raise TraderError(f"There's no open {symbol} position in this account.")
        if db.row("SELECT 1 FROM orders WHERE account_id=? AND symbol=? AND role='close' AND status='open'",
                  (account_id, symbol)):
            raise TraderError(f"A closing order for {symbol} is already waiting for the market to open.")
        frame, info = market.candles(symbol, "1m")
        t = db.now()
        with db.connect() as c:
            order_id = c.execute(
                "INSERT INTO orders(account_id,symbol,side,type,qty,role,source,created,checked_until) "
                "VALUES(?,?,?,'market',?,'close',?,?,?)",
                (account_id, symbol, "sell" if p["qty"] > 0 else "buy", abs(p["qty"]), source, t, t)).lastrowid
            trading = _live_price(symbol, frame)
            if trading:
                _fill(c, dict(c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()), trading, t, info)
    return db.row("SELECT * FROM orders WHERE id=?", (order_id,))


def protect(account_id: int, symbol: str, stop_loss: float | None, take_profit: float | None, source: str = "you") -> list[dict]:
    """Replace the stop loss and take profit on an open position. None removes one."""
    symbol = market.clean_symbol(symbol)
    with db.LOCK, db.connect() as c:
        p = c.execute("SELECT * FROM positions WHERE account_id=? AND symbol=?", (account_id, symbol)).fetchone()
        if not p:
            raise TraderError(f"There's no open {symbol} position in this account.")
        sign = 1 if p["qty"] > 0 else -1
        for value, side, label in ((stop_loss, 1, "stop loss"), (take_profit, -1, "take profit")):
            if value is None:
                continue
            if not (math.isfinite(value) and value > 0):
                raise TraderError(f"The {label} must be more than zero.")
            if sign * side * (p["last_price"] - value) <= 0:
                where = "below" if sign * side > 0 else "above"
                raise TraderError(f"The {label} must be {where} the current price ({p['last_price']:g}).")
        _cancel_protection(c, account_id, symbol, "Replaced")
        _add_protection(c, account_id, symbol, p["qty"], stop_loss, take_profit, None, source, db.now())
    return db.rows("SELECT * FROM orders WHERE account_id=? AND symbol=? AND status='open' AND role IN ('stop','target')",
                   (account_id, symbol))


def _cancel_protection(c, account_id, symbol, reason):
    c.execute("UPDATE orders SET status='cancelled', reason=? WHERE account_id=? AND symbol=? AND status='open' "
              "AND role IN ('stop','target','close')", (reason, account_id, symbol))


def _add_protection(c, account_id, symbol, held, stop, target, parent, source, t):
    side = "sell" if held > 0 else "buy"
    for price, role, type_ in ((stop, "stop", "stop"), (target, "target", "limit")):
        if price and price > 0:
            c.execute("INSERT INTO orders(account_id,symbol,side,type,qty,price,role,parent_id,source,created,checked_until) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (account_id, symbol, side, type_, abs(held), price, role, parent, source, t, t))


def _cannot_afford(c, acct, symbol, change, price) -> str | None:
    """No borrowing: total position size, long or short, can't exceed equity."""
    costs = costs_for(symbol, Costs.model_validate_json(acct["costs"]))
    held = {r["symbol"]: (r["qty"], r["last_price"])
            for r in c.execute("SELECT * FROM positions WHERE account_id=?", (acct["id"],))}
    old = held.get(symbol, (0.0, price))[0]
    if abs(old + change) <= abs(old) and old * (old + change) >= 0:
        return None  # only reduces the position
    price = costs.slip(price, change > 0)
    equity = acct["cash"] + sum(q * p for q, p in held.values()) - costs.fee(change, price)
    held[symbol] = (old + change, price)
    gross = sum(abs(q) * p for q, p in held.values())
    if gross > equity + 0.01:
        return (f"Not enough buying power. This needs {gross:,.2f} {acct['currency']} of total positions, "
                f"and the account has {max(equity, 0):,.2f} after fees.")
    return None


def _part_short(info: market.Instrument, after: float) -> str | None:
    """As at real brokers, only whole shares can be sold short."""
    if info.fractional and after < -1e-9 and not market.whole(after):
        return f"Only whole {info.symbol} shares can be sold short. This order would leave you short {-after:.10g}."
    return None


def _fill(c, order: dict, price: float, t: float, info: market.Instrument) -> None:
    acct = dict(c.execute("SELECT * FROM accounts WHERE id=?", (order["account_id"],)).fetchone())
    costs = costs_for(order["symbol"], Costs.model_validate_json(acct["costs"]))
    buying = order["side"] == "buy"
    sign = 1 if buying else -1
    current = c.execute("SELECT * FROM positions WHERE account_id=? AND symbol=?",
                        (order["account_id"], order["symbol"])).fetchone()
    held, avg = (current["qty"], current["avg_price"]) if current else (0.0, 0.0)
    qty = order["qty"]
    if order["role"] != "entry":  # exits only ever reduce what is actually held
        qty = min(qty, abs(held)) if held * sign < 0 else 0
        if qty <= 0:
            c.execute("UPDATE orders SET status='cancelled', reason='No position left to close' WHERE id=?", (order["id"],))
            return
    elif problem := _part_short(info, held + sign * qty) or _cannot_afford(c, acct, order["symbol"], sign * qty, price):
        c.execute("UPDATE orders SET status='rejected', reason=? WHERE id=?", (problem, order["id"]))
        return
    if order["type"] != "limit":
        price = costs.slip(price, buying)
    fee = costs.fee(qty, price)
    closing = min(qty, abs(held)) if held * sign < 0 else 0.0
    realized = closing * (price - avg) * (1 if held > 0 else -1) - fee if closing else None
    after = round(held + sign * qty, 8)
    if abs(after) < 1e-9:
        after = 0.0
    if held * sign >= 0:
        avg = (abs(held) * avg + qty * price) / (abs(held) + qty)
    elif after * held < 0:
        avg = price  # flipped from long to short or back
    c.execute("UPDATE accounts SET cash=cash-? WHERE id=?", (sign * qty * price + fee, order["account_id"]))
    if after:
        c.execute("INSERT INTO positions VALUES(?,?,?,?,?) ON CONFLICT(account_id,symbol) DO UPDATE SET "
                  "qty=excluded.qty, avg_price=excluded.avg_price, last_price=excluded.last_price",
                  (order["account_id"], order["symbol"], after, avg, price))
    else:
        c.execute("DELETE FROM positions WHERE account_id=? AND symbol=?", (order["account_id"], order["symbol"]))
    c.execute("UPDATE orders SET status='filled', qty=?, filled_at=?, fill_price=?, fees=?, realized=? WHERE id=?",
              (qty, t, price, fee, realized, order["id"]))
    if after == 0 or after * held < 0:
        _cancel_protection(c, order["account_id"], order["symbol"], "Position closed")
    if after and order["role"] == "entry" and after * sign > 0:
        stop = order["stop_loss"] or (price - sign * order["stop_distance"] if order["stop_distance"] else None)
        target = order["take_profit"] or (price + sign * order["target_distance"] if order["target_distance"] else None)
        if stop or target:
            _cancel_protection(c, order["account_id"], order["symbol"], "Replaced by a newer order")
            _add_protection(c, order["account_id"], order["symbol"], after, stop, target, order["id"], order["source"], t)
        else:
            c.execute("UPDATE orders SET qty=? WHERE account_id=? AND symbol=? AND status='open' AND role IN ('stop','target')",
                      (abs(after), order["account_id"], order["symbol"]))
    elif after:
        c.execute("UPDATE orders SET qty=MIN(qty,?) WHERE account_id=? AND symbol=? AND status='open' "
                  "AND role IN ('stop','target')", (abs(after), order["account_id"], order["symbol"]))


def _trigger(order: dict, o: float, h: float, l: float) -> float | None:
    """The price an order fills at within one bar, or None."""
    if order["type"] == "market":
        return o
    p, buying = order["price"], order["side"] == "buy"
    if order["type"] == "limit":
        return (min(o, p) if l <= p else None) if buying else (max(o, p) if h >= p else None)
    return (max(o, p) if h >= p else None) if buying else (min(o, p) if l <= p else None)


# Within one bar the order of events is unknown, so assume the unfavourable one first.
PRIORITY = {"close": 0, "stop": 1, "target": 2, "entry": 3}


def process(symbol: str) -> None:
    """Match open orders for one symbol against new one-minute bars, then update last prices."""
    frame, info = market.candles(symbol, "1m")
    now = db.now()
    starts = [ts.timestamp() for ts in frame.index]
    bars = list(zip(starts, frame["open"], frame["high"], frame["low"], strict=True))
    with db.LOCK, db.connect() as c:
        pending = [r[0] for r in c.execute("SELECT checked_until FROM orders WHERE symbol=? AND status='open'", (symbol,))]
        if pending:
            for start, o, h, l in (b for b in bars if b[0] >= min(pending)):
                due = [dict(r) for r in c.execute("SELECT * FROM orders WHERE symbol=? AND status='open' AND checked_until<=?",
                                                  (symbol, start))]
                due.sort(key=lambda r: (PRIORITY[r["role"]], r["id"]))
                for order in due:
                    # An earlier fill in this bar may have cancelled or resized this order.
                    fresh = c.execute("SELECT * FROM orders WHERE id=? AND status='open'", (order["id"],)).fetchone()
                    price = fresh and _trigger(dict(fresh), float(o), float(h), float(l))
                    if price:
                        _fill(c, dict(fresh), price, start + 60 if start + 60 <= now else now, info)
                if start + 60 <= now:  # the forming bar is looked at again next time
                    c.execute("UPDATE orders SET checked_until=? WHERE symbol=? AND status='open' AND checked_until<=?",
                              (start + 60, symbol, start))
        c.execute("UPDATE positions SET last_price=? WHERE symbol=?", (live.fresh(symbol) or float(frame["close"].iloc[-1]), symbol))


def tick() -> None:
    symbols = {r["symbol"] for r in db.rows("SELECT symbol FROM orders WHERE status='open' UNION SELECT symbol FROM positions")}
    for symbol in sorted(symbols):
        try:
            process(symbol)
        except TraderError as e:
            log.warning("Couldn't update %s: %s", symbol, e)
    record_equity()
