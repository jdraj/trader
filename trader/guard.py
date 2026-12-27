"""Limits that keep one trade, or one bad week, from hurting a real Moomoo account much. Paper Trading and simulation aren't limited.

They apply when an order is written and again when it is approved, and only to buys: selling what you hold is never held back. When Moomoo
can't supply what a limit needs, the order is refused, or the user is told and has to type that they accept it. It never just goes through.
"""
import logging
import threading
import time
from collections import defaultdict
from datetime import UTC, date, datetime

from . import broker, company, db, journal, market, options, runs
from .errors import TraderError

log = logging.getLogger("trader.guard")
DEFAULTS = {"risk_trade": 1.0, "risk_share": 20.0, "risk_open": 5.0, "real_day_loss": 3.0, "real_week_loss": 6.0, "loss_streak": 3}  # percent of the account, except the last
ACCEPT = "I accept the risk"
DAY = 86400
BACK = 85  # days of orders to look at. Moomoo answers for at most 90 at a time
FRESH = 60
MOVED = 0.01
PENDING = "('sending','sent','unclear')"


class Refused(TraderError):
    """A limit was reached, as opposed to something that may work a moment later."""


def problem(c: dict) -> str | None:
    """What is wrong with these settings, if anything."""
    for k in DEFAULTS:
        if k != "loss_streak" and not 0 < c[k] <= 100:
            return "Limits for real money are a percentage of the account, above 0 and up to 100."
    if c["real_week_loss"] < c["real_day_loss"]:
        return "The weekly loss limit can't be smaller than the daily one."
    if not 1 <= c["loss_streak"] <= 50:
        return "The number of losses in a row must be between 1 and 50."
    return None


def _group(symbol: str) -> str:
    """An option counts towards the share it is on."""
    o = options.parse(symbol)
    return o["underlying"] if o else symbol


# ---- What the account holds ----

def _planned_stops(account_id: str) -> list[dict]:
    """Stop losses this app is about to place at Moomoo."""
    return [{"code": t["code"], "qty": t["filled"], "trigger": t["stop_loss"]} for t in
            db.rows("SELECT * FROM tickets WHERE account=? AND status='filled' AND stop_loss IS NOT NULL AND stop_state IN ('waiting','sending','released')", (account_id,))]


def _is_stop(o: dict) -> bool:
    return o["open"] and o["side"] == "sell" and "stop" in o["type"] and bool(o["trigger"])


def book(d: dict) -> dict:
    """An account in ringgit: its value, what each share takes up, and what is lost if every stop loss is hit. `d` comes from `broker.account`."""
    if not d["total"] or d["total"] <= 0:
        raise TraderError("Moomoo didn't say what this account is worth, so Trader can't check your limits for real money. Nothing was sent. Try again in a moment.")
    held, risk, loose = defaultdict(float), 0.0, 0.0
    stops = [{"code": o["code"], "qty": o["qty"] - o["filled"], "trigger": o["trigger"]} for o in d["orders"] if _is_stop(o)] + _planned_stops(d["id"])
    for p in d["positions"]:
        value = p["value"] if p["value"] is not None else p["qty"] * p["last"] * broker.size(p["symbol"]) if p["last"] else None
        if value is None:
            raise TraderError(f"Moomoo didn't say what your {p['name']} is worth, so Trader can't check your limits for real money. Nothing was sent. Try again in a moment.")
        value = broker.in_ringgit(abs(value), p["currency"])
        held[_group(p["symbol"])] += value
        if p["side"] == "SHORT":
            loose += value
        elif options.parse(p["symbol"]):
            risk += value  # all of it can be lost
        else:
            each, left = value / abs(p["qty"]), abs(p["qty"])
            last = p["last"] or 0
            for s in stops:
                if s["code"] == p["code"] and left > 0 and last:
                    n = min(left, s["qty"])
                    risk += n * each * max(0.0, 1 - s["trigger"] / last)
                    left -= n
            loose += left * each
    written = {t["order_id"]: t for t in db.rows(f"SELECT * FROM tickets WHERE account=? AND side='buy' AND status IN {PENDING}", (d["id"],))}
    for o in d["orders"]:  # buys on their way
        if not o["open"] or o["side"] != "buy" or o["short"]:
            continue
        t = written.get(o["id"])
        price = o["price"] or o["trigger"] or (t or {}).get("price") or broker.quote(o["symbol"])["price"]
        value = broker.in_ringgit((o["qty"] - o["filled"]) * price * broker.size(o["symbol"]), broker.MARKETS[o["code"].split(".")[0]])
        held[_group(o["symbol"])] += value
        if options.parse(o["symbol"]):
            risk += value
        elif t and t["stop_loss"]:
            risk += value * max(0.0, 1 - t["stop_loss"] / price)
        else:
            loose += value
    return {"total": broker.in_ringgit(d["total"], d["currency"]), "held": held, "risk": risk, "loose": loose}


def fits(b: dict, symbol: str, price: float, stop_loss: float | None) -> float:
    """How many shares or contracts the three size limits leave room for."""
    c, total = broker.config(), b["total"]
    each = broker.in_ringgit(price * broker.size(symbol), broker.MARKETS[broker.code_for(symbol).split(".")[0]])
    room = [(c["risk_share"] / 100 * total - b["held"].get(_group(symbol), 0)) / each]
    lost = each if options.parse(symbol) else each * (1 - stop_loss / price) if stop_loss else None
    if lost is None and b["risk"] > c["risk_open"] / 100 * total:
        room.append(0)
    if lost:
        room += [c["risk_trade"] / 100 * total / lost, (c["risk_open"] / 100 * total - b["risk"]) / lost]
    return max(0.0, min(room))


# ---- Losses ----

_past: dict[str, tuple[float, float, list[dict]]] = {}
_lock = threading.Lock()


def _filled(a: dict, today: list[dict]) -> list[dict]:
    """Every order of the last months that filled, also those placed in Moomoo's own app, oldest first."""
    with _lock:
        hit = _past.get(a["id"])
        if not hit or time.time() - hit[0] > FRESH or not 0 <= db.now() - hit[1] < FRESH:
            days = [time.strftime("%Y-%m-%d", time.gmtime(db.now() + n * DAY)) for n in (-BACK, 1)]
            hit = _past[a["id"]] = (time.time(), db.now(), broker.past_orders(a, *days))
    out = {}
    for o in hit[2]:
        side = journal._side(o["side"])
        if side:
            out[o["id"]] = {**o, "symbol": broker.symbol_for(o["code"]), "side": side[0], "short": side[1], "time": o["updated"] if o["full"] and o["updated"] else o["placed"]}
    for o in today:  # newer than the list above, which is kept for a minute
        if o["filled"] and o["fill_price"] and o["state"] != "FILL_CANCELLED":
            out[o["id"]] = {"id": o["id"], "code": o["code"], "symbol": o["symbol"], "side": o["side"], "short": int(o["short"]), "qty": o["filled"], "price": o["fill_price"],
                            "time": o["updated"] if o["state"] == "FILLED_ALL" and o["updated"] else o["time"]}
    for o in out.values():
        place = o["code"].split(".")[0]
        if place not in broker.MARKETS or not journal._supported(o["symbol"], o["code"]):
            raise TraderError(f"Trader doesn't know the contract size or currency of {o['code']}.")
        o["time"] = journal._stamp(o["time"], place)
    return sorted(out.values(), key=lambda o: (o["time"], o["id"]))


def begins() -> dict[str, float]:
    """Days start at 8 am in Malaysia, as in `runs`, and weeks on Monday."""
    today = runs.today()
    return {"day": today * DAY, "week": (today - (today + 3) % 7) * DAY}


def _result(d: dict, filled: list[dict], since: float) -> float:
    """What the whole account made or lost since then in ringgit, before fees, counting what it still holds. Money paid in or out doesn't count."""
    now, net, cash = {}, defaultdict(float), defaultdict(float)
    for p in d["positions"]:
        if p["code"].split(".")[0] not in broker.MARKETS or not journal._supported(p["symbol"], p["code"]):
            raise TraderError(f"Trader doesn't know the contract size or currency of {p['name']}.")
        if not p["last"]:
            raise TraderError(f"Moomoo gave no price for {p['name']}.")
        qty, before = abs(p["qty"]) * (-1 if p["side"] == "SHORT" else 1), now.get(p["symbol"], (0, 0))[0]
        now[p["symbol"]] = (before + qty, p["last"])
    for o in filled:
        if o["time"] >= since:
            sign = 1 if o["side"] == "buy" else -1
            net[o["symbol"]] += sign * o["qty"]
            cash[o["symbol"]] -= sign * o["qty"] * o["price"]
    total = 0.0
    for symbol in {*now, *net}:
        qty, last = now.get(symbol, (0.0, 0.0))
        had = qty - net[symbol]
        result = cash[symbol] + qty * last - (had * market.close_before(symbol, since) if abs(had) > 1e-9 else 0)
        total += broker.in_ringgit(result * broker.size(symbol), broker.MARKETS[broker.code_for(symbol).split(".")[0]])
    return total


def _streak(a: dict, filled: list[dict]) -> tuple[int, float | None]:
    """How many of the newest finished trades lost money in a row, and when the last one ended."""
    known = {o["ref"]: {"id": o["ref"], **{k: o[k] for k in ("symbol", "side", "short", "qty", "price", "time", "fees")}}
             for o in db.rows("SELECT * FROM journal_orders WHERE env='real' AND source='moomoo' AND account=?", (a["id"],))}
    orders = sorted({**known, **{o["id"]: {**o, "fees": (known.get(o["id"]) or {}).get("fees")} for o in filled}}.values(), key=lambda o: (o["time"], o["id"]))
    trades = journal._pair([{**o, "key": o["id"], "group": 0, "name": o["symbol"], "currency": "", "setup": None, "stop": None} for o in orders])[0]
    n, ended = 0, None
    for t in sorted((t for t in trades if t["closed"]), key=lambda t: -t["closed"]):
        if t["gross"] * t["size"] - t["fees"] >= -1e-9:
            break
        n, ended = n + 1, ended or t["closed"]
    return n, ended


def losses(d: dict, b: dict) -> dict:
    """Today's and this week's result against the limits, and the losses in a row. A limit that was reached stays so until its day or week ends."""
    c, starts = broker.config(), begins()
    filled = _filled(d, d["orders"])
    mine, out = set(), {}
    for k, limit in (("day", c["real_day_loss"]), ("week", c["real_week_loss"])):
        result = _result(d, filled, starts[k])
        percent = 100 * max(0.0, -result) / (b["total"] + max(0.0, -result))
        if percent >= limit:
            mine.add(k)
        out[k] = {"result": result, "percent": percent, "limit": limit}
    with db.LOCK:
        now = {**_reached(d["id"]), **{k: starts[k] for k in mine}}
        if mine:
            db.set_setting("guard_reached", {**db.get_setting("guard_reached", {}), d["id"]: now})
    for k in ("day", "week"):
        out[k]["hit"] = k in now
    n, ended = _streak(d, filled)
    out["streak"] = {"count": n, "limit": c["loss_streak"], "hit": n >= c["loss_streak"] and ended >= starts["day"]}
    return out


def _reached(account_id: str) -> dict:
    """The loss limits this account reached in the day or week that is still going on."""
    starts = begins()
    return {k: v for k, v in db.get_setting("guard_reached", {}).get(account_id, {}).items() if v == starts[k]}


def forget() -> None:
    """After a loss limit is raised, it counts afresh."""
    for key in ("guard_reached", "guard_told"):
        db.set_setting(key, {})


def _paused(x: dict) -> str | None:
    if x["week"]["hit"]:
        return f"This account reached this week's loss limit of {x['week']['limit']:g}%, so Trader won't buy with real money until Monday, 8 am Malaysian time."
    if x["day"]["hit"]:
        return f"This account reached today's loss limit of {x['day']['limit']:g}%, so Trader won't buy with real money until 8 am Malaysian time."
    if x["streak"]["hit"]:
        n = x["streak"]["count"]
        return f"Your last {'trade' if n == 1 else f'{n} trades'} with real money lost, so Trader pauses buying until 8 am Malaysian time. A break helps against trying to win it back."
    return None


# ---- Checking an order ----

def _covers_short(t: dict, d: dict) -> bool:
    return t["qty"] <= sum(abs(p["qty"]) for p in d["positions"] if p["code"] == t["code"] and p["side"] == "SHORT")


def assess(t: dict) -> dict:
    """How a real buy measures up. `refused` says which limits stop it, and `accept` what the user has to agree to by typing."""
    d = broker.account(t["account"])
    out = {"rows": [], "refused": [], "accept": [], "notes": [], "detail": d}
    if _covers_short(t, d):
        return out
    c, b, option = broker.config(), book(d), options.parse(t["symbol"])
    value = broker.in_ringgit(t["qty"] * t["price"] * t["multiplier"], t["currency"])
    risk = value if option else value * (1 - t["stop_loss"] / t["price"]) if t["stop_loss"] else None
    share, unit = _group(t["symbol"]), "contracts" if option else "shares"
    taken = b["held"].get(share, 0)
    rows = [("risk_trade", "Risk of this trade", risk, f"This order could lose {{p}}% of the account{'' if option else ' at its stop loss'}, about RM{risk or 0:,.0f}. Your limit is {{l}}% per trade."),
            ("risk_share", f"Share of the account in {share}", taken + value, f"This order would put {{p}}% of the account in {share}, counting what you hold and buys on their way. Your limit is {{l}}% in one share."),
            ("risk_open", "Open risk", b["risk"] + (risk or 0), "If every stop loss were hit at once, you would lose {p}% of the account with this order. Your limit is {l}%.")]
    size_problem = False
    for key, name, amount, text in rows:
        if amount is None:
            continue
        percent = 100 * amount / b["total"]
        over = percent > c[key] + 1e-9
        out["rows"].append({"name": name, "percent": percent, "limit": c[key], "over": over})
        if over:
            size_problem = True
            out["refused"].append(text.format(p=_percent(percent, c[key]), l=f"{c[key]:g}"))
    if size_problem:
        most = int(fits(b, t["symbol"], t["price"], t["stop_loss"]) + 1e-9)
        out["refused"].append((f"Up to {most:,} {unit if most != 1 else unit[:-1]} would fit." if most else f"Not even one {unit[:-1]} fits.") + " You can change the limits in Settings, under Moomoo.")
    if risk is None:
        out["accept"].append(f"This buy has no stop loss, so all of it, about RM{value:,.0f}, is at risk.")
    if b["loose"] > 0:
        out["notes"].append(f"About RM{b['loose']:,.0f} in this account has no stop loss at Moomoo. Open risk doesn't count it.")
    try:
        x = losses(d, b)
        for k, name in (("day", "Lost today"), ("week", "Lost this week")):
            out["rows"].append({"name": name, "percent": x[k]["percent"], "limit": x[k]["limit"], "over": x[k]["hit"]})
        if stop := _paused(x):
            out["refused"].append(stop)
    except TraderError as e:
        log.info("Couldn't work out the losses of an account: %s", e)
        if _reached(d["id"]):
            out["refused"].append("This account reached its loss limit, so Trader won't buy with real money for now.")
        else:
            out["accept"].append(f"Trader couldn't check your loss limits and losses in a row: {e}")
    return out


def _percent(p: float, limit: float) -> str:
    """More decimals when it would otherwise look like the limit it is above."""
    return f"{p:.1f}" if float(f"{p:.1f}") > limit else f"{p:.3f}".rstrip("0")


def warnings(t: dict, d: dict) -> list[str]:
    """What is worth a second look before buying."""
    out, share = [], _group(t["symbol"])
    coming = company.next_report(share)
    if coming:
        days = (date.fromisoformat(coming["day"]) - datetime.fromtimestamp(db.now(), UTC).date()).days
        if days <= 2:
            when = "today" if days <= 0 else "tomorrow" if days == 1 else "in 2 days"
            out.append(f"{share} reports results {when}{', according to an estimate' if coming['estimate'] else ''}. The price can jump past a stop loss.")
    if t["seen"]:
        now = broker.quote(t["symbol"])["price"]
        if abs(now / t["seen"] - 1) > MOVED:
            out.append(f"The price moved from {t['seen']:,.6g} to {now:,.6g} since this order was suggested.")
    since = db.now() - DAY
    ours = db.rows("SELECT * FROM tickets WHERE account=? AND symbol=? AND side='buy' AND id!=? AND created>=? AND status IN ('waiting','sending','sent','unclear','filled') ORDER BY id DESC",
                   (t["account"], t["symbol"], t["id"], since))
    written = {x["order_id"] for x in db.rows("SELECT order_id FROM tickets WHERE account=?", (t["account"],))}
    others = [o for o in d["orders"] if o["code"] == t["code"] and o["side"] == "buy" and not o["short"] and (o["open"] or o["filled"]) and o["id"] not in written]
    if ours:
        state = {"waiting": "is waiting for your approval", "filled": "was filled in the last day"}.get(ours[0]["status"], "was sent to Moomoo in the last day")
        out.append(f"This may be a duplicate. Another order to buy {options.described(t['symbol'], ours[0]['qty'])} {state}.")
    elif others:
        out.append(f"This may be a duplicate. Moomoo already has an order to buy {options.described(t['symbol'], others[0]['qty'])}.")
    return out


def check(t: dict, typed: str | None = None, seen: bool = False, sending: bool = False) -> None:
    """Stops a real buy that breaks a limit. When it is about to be sent, the user must also have accepted what can't be checked or protected,
    and have seen the warnings, which the approval dialog shows and the notification's button doesn't."""
    r = assess(t)
    if r["refused"]:
        raise Refused(" ".join(r["refused"]))
    if not sending:
        return
    if r["accept"] and " ".join((typed or "").split()).casefold() != ACCEPT.casefold():
        raise TraderError(f"{' '.join(r['accept'])} To buy anyway, open the order in Trader and type \"{ACCEPT}\".")
    if not seen and (found := warnings(t, r["detail"])):
        raise TraderError(f"{found[0]} Open the order in Trader to look at it first.")


def review(ticket_id: int) -> dict:
    """The last checks, for the approval dialog."""
    t = broker.ticket(ticket_id)
    if t["env"] != "real" or t["side"] != "buy" or t["status"] != "waiting":
        return {"rows": [], "refused": [], "accept": [], "notes": [], "warnings": [], "phrase": ACCEPT}
    r = assess(t)
    d = r.pop("detail")
    return {**r, "warnings": warnings(t, d), "phrase": ACCEPT}


# ---- Watching ----

def overview(account_id: str) -> dict:
    """Where a real account stands, for the Accounts page. Parts that can't be worked out say why."""
    d = broker.account(account_id)
    if not d["real"]:
        raise TraderError("These limits are for real accounts.")
    b = book(d)
    out = {"open": {"percent": 100 * b["risk"] / b["total"], "limit": broker.config()["risk_open"], "loose": b["loose"]}, "losses": None, "problem": None, "paused": None}
    try:
        out["losses"] = losses(d, b)
        out["paused"] = _paused(out["losses"])
    except TraderError as e:
        out["problem"] = str(e)
    return out


_next = 0.0


def tick() -> None:
    """Notices a loss limit when it is reached, not only when the next order is written."""
    global _next
    c = broker.config()
    if not (c["on"] and c["real"]) or time.time() < _next:
        return
    _next = time.time() + FRESH
    try:
        found = [a for a in broker.accounts() if a["real"]]
    except TraderError:
        return  # not connected right now
    for a in found:
        try:
            d = broker.account(a["id"])
            x = losses(d, book(d))
        except TraderError as e:
            log.info("Couldn't work out the losses of %s: %s", a["label"], e)
            continue
        told, starts = db.get_setting("guard_told", {}), begins()
        new = [k for k in ("week", "day") if x[k]["hit"] and told.get(a["id"], {}).get(k) != starts[k]]
        if new:
            db.set_setting("guard_told", {**told, a["id"]: {**told.get(a["id"], {}), **{k: starts[k] for k in new}}})
            _stop_buying(a, x[new[0]], new[0])


def _stop_buying(a: dict, x: dict, which: str) -> None:
    from . import alerts
    n = sum(runs.stop(r["id"], message="Stopped by the loss limit for real money") for r in db.rows("SELECT id FROM runs WHERE account=? AND active=1", (a["id"],)))
    db.run("UPDATE tickets SET status='dismissed', message='Loss limit reached' WHERE account=? AND side='buy' AND status='waiting'", (a["id"],))
    until = "8 am" if which == "day" else "Monday, 8 am"
    stopped = f" It stopped {n} {'strategy' if n == 1 else 'strategies'}." if n else ""
    lost = f"It lost about RM{-x['result']:,.0f} ({x['percent']:.1f}%) {'today' if which == 'day' else 'this week'}. " if x["result"] < 0 else ""
    alerts.tell(f"{'Daily' if which == 'day' else 'Weekly'} loss limit reached", f"{a['label']}: {lost}Trader won't buy there until {until} Malaysian time.{stopped} "
                "What you hold stays, with its stop losses. Buys already at Moomoo can still fill.", "order")
