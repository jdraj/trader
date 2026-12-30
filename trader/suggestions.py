"""Trades the assistant suggests in the chat, which the user can place from there.

The assistant only writes a suggestion. An order comes from `place`, which the buttons on the chat's card call. In a simulation account that
places it. For Moomoo it writes a ticket, which still needs the approval dialog like every other Moomoo order.
"""
import math
import threading

from . import broker, db, guard, live, market, options, paper
from .errors import TraderError
from .strategy import Costs, costs_for

MOVED = 0.01  # a market order needs a second look when the price moved this much since the user saw it
_placing = threading.Lock()  # two clicks can't place two orders


def _now(symbol: str) -> float:
    return live.fresh(symbol) or float(market.candles(symbol, "1m")[0]["close"].iloc[-1])


def _wrong(s: dict, now: float, entry: float) -> str | None:
    """Why the levels don't fit the price, if they don't."""
    sign = 1 if s["side"] == "buy" else -1
    for at, words in ((now, f"The price is now {now:g}"), (entry, f"The entry price is {entry:g}")):
        if s["stop_loss"] is not None and sign * (at - s["stop_loss"]) <= 0:
            return f"{words}, {'at or below' if sign > 0 else 'at or above'} the stop loss of {s['stop_loss']:g}."
        if s["take_profit"] is not None and sign * (s["take_profit"] - at) <= 0:
            return f"{words}, {'at or above' if sign > 0 else 'at or below'} the target of {s['take_profit']:g}."
    if s["type"] == "stop" and sign * (s["price"] - now) <= 0:
        return f"The price is now {now:g}, already past the trigger of {s['price']:g}."
    return None


def save(symbol: str, side: str, type: str, reason: str, price: float | None = None, stop_loss: float | None = None, take_profit: float | None = None,
         risk_percent: float = 1, qty: float | None = None, simulation_account_id: int | None = None, moomoo_account_id: str | None = None) -> dict:
    symbol = market.clean_symbol(symbol)
    if options.parse(symbol):
        raise TraderError("Use propose_option_order for options.")
    if type == "market":
        price = None
    elif price is None:
        raise TraderError(f"A {type} order needs a price.")
    if any(v is not None and not (math.isfinite(v) and v > 0) for v in (price, stop_loss, take_profit, qty)):
        raise TraderError("Prices and quantities must be more than zero.")
    if side == "buy" and stop_loss is None:
        raise TraderError("Give a stop loss with every buy.")
    if simulation_account_id is not None and moomoo_account_id is not None:
        raise TraderError("Name one account at most.")
    if simulation_account_id is not None:
        paper.account(simulation_account_id)
    info, now = market.candles(symbol, "1m")[1], _now(symbol)
    row = {"symbol": symbol, "name": info.name, "currency": info.currency, "side": side, "type": type, "price": price, "seen": now, "stop_loss": stop_loss,
           "take_profit": take_profit, "risk_percent": risk_percent, "qty": qty, "reason": reason, "created": db.now(),
           "account": f"m{moomoo_account_id}" if moomoo_account_id is not None else str(simulation_account_id) if simulation_account_id is not None else None}
    if problem := _wrong(row, now, price or now):
        raise TraderError(problem)
    return _row(db.run(f"INSERT INTO suggestions({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values())))


def _row(suggestion_id: int) -> dict:
    s = db.row("SELECT * FROM suggestions WHERE id=?", (suggestion_id,))
    if not s:
        raise TraderError("That suggestion doesn't exist.")
    return s


def _outcome(s: dict) -> dict:
    """What became of it. It can be placed again when nothing was bought or sold."""
    if s["ticket_id"]:
        t = broker.ticket(s["ticket_id"])
        return {"order": None, "ticket": t, "can_place": t["status"] in ("dismissed", "expired", "cancelled", "failed")}
    o = db.row("SELECT o.*, a.name AS account_name FROM orders o JOIN accounts a ON a.id=o.account_id WHERE o.id=?", (s["order_id"],)) if s["order_id"] else None
    return {"order": o, "ticket": None, "can_place": not o or o["status"] in ("cancelled", "rejected")}


def _accounts(s: dict) -> list[dict]:
    """Where this can be placed."""
    found = [{"key": str(a["id"]), "label": f"Simulation: {a['name']}", "real": False} for a in paper.accounts() if a["currency"] == s["currency"]]
    if s["type"] == "stop" or not broker.config()["on"]:
        return found
    try:
        place = broker.code_for(s["symbol"]).split(".")[0]
        found += [{"key": f"m{a['id']}", "label": a["label"], "real": a["real"]} for a in broker.accounts() if a["shares"] and place in a["markets"]]
    except TraderError:
        pass
    return found


def get(suggestion_id: int, account: str | None = None, prefer: str | None = None) -> dict:
    """`account` is the one the user picked on the card, and `prefer` the one selected elsewhere in the app."""
    s = _row(suggestion_id)
    out = {**s, **_outcome(s), "accounts": [], "plan": None}
    if out["can_place"]:
        out["accounts"] = _accounts(s)
        keys = [a["key"] for a in out["accounts"]]
        pretend = [a["key"] for a in out["accounts"] if not a["real"]]  # real money is only used when the user names it or picks it on the card
        key = next((k for k in (account, s["account"]) if k in keys), None) or (prefer if prefer in pretend else next(iter(pretend), None))
        if key:
            try:
                out["plan"] = _plan(s, key)
            except TraderError as e:
                out["plan"] = {"account": key, "price": s["seen"], "entry": s["price"] or s["seen"], "qty": None, "holding": 0, "equity": None, "problem": str(e), "notes": []}
            if s["account"] and not account and s["account"] not in keys:
                out["plan"]["notes"].insert(0, "The account the assistant named isn't available, so another one is selected.")
    return out


def _plan(s: dict, key: str) -> dict:
    """The size and the figures for one account, at the price right now."""
    sign, notes, problem, room, least = 1 if s["side"] == "buy" else -1, [], None, math.inf, 0.0
    moomoo = key.startswith("m")
    info = market.candles(s["symbol"], "1m")[1]
    now = broker.quote(s["symbol"])["price"] if moomoo else _now(s["symbol"])
    entry = s["price"] or now
    if moomoo:
        a, lot = broker.account(key[1:]), broker.lot_size(s["symbol"], info)
        rate = broker.in_ringgit(1, a["currency"]) / broker.in_ringgit(1, s["currency"]) if a["currency"] != s["currency"] else 1
        equity = (a["total"] or 0) * rate
        spend = min(v for v in (a["cash"], a["power"], a["total"] or 0) if v is not None) * rate * 0.99  # leaves room for fees
        if a["real"]:
            spend = min(spend, broker.config()["largest"] / broker.in_ringgit(1, s["currency"]))
        most = spend / entry
        if a["real"] and sign > 0:
            room = 0.98 * guard.fits(guard.book(a), s["symbol"], entry, s["stop_loss"])  # the price moves a little until the order is approved
        held = sum(p["qty"] * (-1 if p["side"] == "SHORT" else 1) for p in a["positions"] if p["symbol"] == s["symbol"])
        if why := broker.by_hand(s["symbol"], a["real"]):
            problem = why
        elif a["real"] and not broker.config()["real"]:
            problem = "Real-money orders are switched off. You can allow them in Settings, under Moomoo."
        elif sign < 0 and held <= 0:
            problem = f"You hold no {s['symbol']} in this account, and Trader can't sell short at Moomoo."
        if sign > 0 and not a["real"]:
            notes.append("Moomoo's Paper Trading accounts don't take stop orders, so the stop loss and target aren't part of the order.")
        elif sign > 0 and s["take_profit"]:
            notes.append("Moomoo can't link a target to a stop loss, so only the stop loss is part of the order.")
    else:
        a, (lot, least) = paper.account(int(key)), info.sizes(sign > 0)
        costs, equity = costs_for(s["symbol"], Costs(**a["costs"])), a["equity"]
        most = costs.affordable(a["buying_power"], costs.slip(entry, True))
        held = next((p["qty"] for p in a["positions"] if p["symbol"] == s["symbol"]), 0)
    holding = abs(held) if held * sign < 0 else 0  # then this order closes it, in part or in full
    if holding:
        qty = min(s["qty"] or holding, holding)
        notes = ["This closes shares you hold, so it has no stop loss or target."] if info.kind not in ("crypto", "forex") else ["This closes what you hold, so it has no stop loss or target."]
    else:
        problem = problem or _wrong(s, now, entry)
        if problem is None and s["stop_loss"] is None:
            problem = f"You hold no {s['symbol']} in this account, so there is nothing to sell."
        wanted = s["qty"] or (equity * s["risk_percent"] / 100 / abs(entry - s["stop_loss"]) if s["stop_loss"] and entry != s["stop_loss"] else 0)
        if room < 0.97 * min(wanted, most):
            notes.append("The quantity is smaller, to stay within your limits for real money.")
        qty = market.round_down(min(wanted, most, room), entry, lot, least)
        if not qty and not problem:
            smallest = f"One lot of {lot:g}" if lot >= 1 else f"The smallest order, {s['currency']} {least:g}," if least else None
            notes.insert(0, f"{smallest} is more than this account can buy or than {s['risk_percent']:g}% risk allows." if smallest else "This account has no buying power left.")
    if s["type"] == "market" and abs(now / s["seen"] - 1) > MOVED:
        notes.insert(0, f"The price moved from {s['seen']:g} to {now:g} since this was suggested.")
    return {"account": key, "price": now, "entry": entry, "qty": qty or None, "holding": holding, "equity": equity, "problem": problem, "notes": notes}


def place(suggestion_id: int, account: str, qty: float, seen: float) -> dict:
    """Called when the user confirms on the card. `seen` is the price that the card showed."""
    if not (math.isfinite(qty) and qty > 0):
        raise TraderError("Quantity must be more than zero.")
    with _placing:
        s = _row(suggestion_id)
        if not _outcome(s)["can_place"]:
            raise TraderError("This trade was already placed.")
        if account not in [a["key"] for a in _accounts(s)]:
            raise TraderError("This trade can't be placed in that account.")
        p = _plan(s, account)
        if p["problem"]:
            raise TraderError(p["problem"])
        if s["type"] == "market" and abs(p["price"] / seen - 1) > MOVED:
            raise TraderError(f"The price moved from {seen:g} to {p['price']:g}. Check the new figures, then confirm again.")
        if p["holding"] and qty > p["holding"]:
            raise TraderError(f"You hold {p['holding']:.10g}, so this order can't be larger.")
        opens = not p["holding"]
        if account.startswith("m"):
            real = next(a["real"] for a in broker.accounts() if a["id"] == account[1:])
            t = broker.create(account[1:], s["symbol"], s["side"], s["type"], qty, s["price"], s["stop_loss"] if real and opens else None, s["reason"], "ai", seen=s["seen"])
            db.run("UPDATE suggestions SET ticket_id=?, order_id=NULL WHERE id=?", (t["id"], suggestion_id))
        else:
            o = paper.place(int(account), s["symbol"], s["side"], s["type"], qty, s["price"], s["stop_loss"] if opens else None, s["take_profit"] if opens else None, source="ai")
            db.run("UPDATE suggestions SET order_id=?, ticket_id=NULL WHERE id=?", (o["id"], suggestion_id))
    return get(suggestion_id, account)
