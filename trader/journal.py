"""The trading journal: turns filled orders into finished trades, and shows which setups, markets and times make or lose money.

Moomoo's orders come from OpenD or from a file the user exported, and are kept in `journal_orders`. Simulated ones are read from the
simulation accounts. Real money, Moomoo's Paper Trading accounts and simulation are never added together.

A trade runs from the first order that opens a position to the one that closes it, so buying or selling in parts is still one trade.
"""
import bisect
import csv
import io
import logging
import math
import re
import threading
import time
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from . import broker, db, market, measures, options
from .errors import TraderError

log = logging.getLogger("trader.journal")
WHERE = {"real": "Real money", "paper": "Moomoo Paper Trading", "sim": "Simulation"}
HOME = ZoneInfo("Asia/Kuala_Lumpur")
FEW = 10  # below this many trades, a group says more about luck than about the user
DAY = 86400
NO_SETUP = "No setup noted"
SOON = DAY
AFTER_LOSS, BIG, ADDED = "Within a day of a loss", "Much bigger than usual", "Bought more while losing"


# ---- Storing Moomoo's orders ----

def _store(env: str, source: str, found: list[dict]) -> int:
    """Adds orders and returns how many were new. An order that already came the other way, from a file or from Moomoo, is recognised
    by its size, price and time, so using both doesn't count it twice. Moomoo's own version wins."""
    new = 0
    if len(found) > 1 and found[0]["time"] > found[-1]["time"]:  # newest first, which would turn around orders of the same second
        found = found[::-1]
    with db.LOCK, db.connect() as c:
        have = {r["ref"] for r in c.execute("SELECT ref FROM journal_orders WHERE env=? AND source=?", (env, source))}
        others = defaultdict(list)
        for r in c.execute("SELECT * FROM journal_orders WHERE env=? AND source!=?", (env, source)):
            others[r["symbol"], r["side"]].append(dict(r))
        for o in found:
            if o["ref"] in have:
                if source == "moomoo":  # it may have filled further since
                    c.execute("UPDATE journal_orders SET qty=?, price=?, time=? WHERE env=? AND source='moomoo' AND ref=?", (o["qty"], o["price"], o["time"], env, o["ref"]))
                continue
            same = [r for r in others[o["symbol"], o["side"]] if abs(r["qty"] - o["qty"]) < 1e-6 and abs(r["price"] / o["price"] - 1) < 2e-4 and abs(r["time"] - o["time"]) < DAY]
            if same:
                twin = min(same, key=lambda r: abs(r["time"] - o["time"]))
                others[o["symbol"], o["side"]].remove(twin)
                if source == "moomoo":
                    c.execute("UPDATE journal_orders SET source='moomoo', ref=?, account=?, setup=COALESCE(?,setup), stop=COALESCE(?,stop) WHERE id=?", (o["ref"], o["account"], o["setup"], o["stop"], twin["id"]))
                continue
            row = {"env": env, "source": source, **o}
            c.execute(f"INSERT INTO journal_orders({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
            new += 1
    return new


def _side(text: str) -> tuple[str, int] | None:
    """Buy or sell, and whether it opens or closes a short position."""
    t = re.sub(r"[^a-z]", "", text.lower())
    if "short" in t:
        return "sell", 1
    if t in ("buyback", "buytocover", "cover", "buytoclose"):
        return "buy", 1
    return ("buy", 0) if t.startswith("buy") else ("sell", 0) if t.startswith("sell") else None


def _supported(symbol: str, code: str) -> bool:
    """Futures, and options outside the US, have contract sizes this app doesn't know."""
    return bool(options.parse(symbol)) or not re.search(r"\d{6}[CP]\d+$", code)


# ---- Reading them from Moomoo ----

_sync = threading.Lock()
_state = {"running": False, "error": None}
PAUSE = 3.2  # Moomoo answers at most ten of these questions in 30 seconds
SPAN = 85


def _wrote(remark, order_id) -> dict:
    """What this app knows about an order it sent itself."""
    began = db.get_setting("moomoo_tag")
    m = re.fullmatch(rf"trader-{began}-(\d+)(s\d*)?", remark) if began and isinstance(remark, str) else None
    t = db.row("SELECT * FROM tickets WHERE id=?", (int(m[1]),)) if m else db.row("SELECT * FROM tickets WHERE order_id=?", (order_id,))
    if not t:
        return {"setup": None, "stop": None}
    return {"setup": _setup(t["source"]), "stop": (t["stop_loss"] or t["watch_stop"]) if t["side"] == "buy" else None}


def _setup(source: str) -> str | None:
    m = re.match(r"(?:automation|strategy|step plan): (.+)", source)
    return m[1] if m else None


def _read_account(a: dict) -> int:
    env, key = "real" if a["real"] else "paper", f"journal_until_{a['id']}"
    until, today, new, empty = db.get_setting(key), pd.Timestamp(db.now(), unit="s").normalize() + pd.Timedelta(days=1), 0, 0
    # The first time, go back until a year without trades. After that, look again at the last days only, or since the last look.
    stop, end = pd.Timestamp(until or 0, unit="s") - pd.Timedelta(days=7), today
    while end > stop and empty < 5 and end.year > 2010:
        begin = max(end - pd.Timedelta(days=SPAN), stop)
        rows = broker.past_orders(a, f"{begin:%Y-%m-%d}", f"{end:%Y-%m-%d}")
        time.sleep(PAUSE)
        found = []
        for o in rows:
            symbol, side = broker.symbol_for(o["code"]), _side(o["side"])
            if not side or not _supported(symbol, o["code"]) or o["code"].split(".")[0] not in broker.MARKETS:
                continue
            at = o["updated"] if o["full"] and o["updated"] else o["placed"]  # a part-filled order is last changed when its rest is cancelled
            found.append({"ref": o["id"], "account": a["id"], "symbol": symbol, "name": options.label(symbol) if options.parse(symbol) else o["name"], "currency": broker.MARKETS[o["code"].split(".")[0]],
                          "side": side[0], "short": side[1], "qty": o["qty"], "price": o["price"], "time": _stamp(at, o["code"].split(".")[0]), **_wrote(o["remark"], o["id"])})
        new += _store(env, "moomoo", found)
        empty = 0 if rows else empty + 1
        if begin <= stop:
            break
        end = begin
    db.set_setting(key, db.now())
    if a["real"]:
        _read_fees(a)
    return new


def _read_fees(a: dict) -> None:
    """Fees can arrive a little after the order, so orders without one are asked about again for a while."""
    mine = [r["ref"] for r in db.rows("SELECT ref FROM journal_orders WHERE account=? AND source='moomoo' AND fees IS NULL ORDER BY time DESC LIMIT 4000", (a["id"],))]
    for i in range(0, len(mine), 400):
        try:
            fees = broker.order_fees(a, mine[i:i + 400])
        except TraderError as e:
            log.info("No fees from Moomoo: %s", e)
            return
        with db.connect() as c:
            c.executemany("UPDATE journal_orders SET fees=? WHERE env='real' AND source='moomoo' AND ref=?", [(v, k) for k, v in fees.items()])
        time.sleep(PAUSE)


def _stamp(text: str, place: str) -> float:
    return pd.Timestamp(text).tz_localize(broker.HOURS[place][0], ambiguous=True, nonexistent="shift_forward").timestamp()


def sync() -> int:
    with _sync:
        _state.update(running=True, error=None)
        try:
            new = sum(_read_account(a) for a in broker.accounts())
            db.set_setting("journal_synced", db.now())
            return new
        except TraderError as e:
            _state["error"] = str(e)
            raise
        except Exception as e:
            _state["error"] = f"Unexpected problem: {type(e).__name__}"
            raise
        finally:
            _state["running"] = False


def start_sync() -> None:
    """Reads Moomoo's order history in the background, which can take a minute the first time."""
    if not broker.config()["on"]:
        raise TraderError("Switch on Moomoo in Settings first, or import a file.")
    broker.accounts()  # says right away when OpenD isn't there
    db.set_setting("journal_auto", True)
    if not _state["running"]:
        _state.update(running=True, error=None)
        threading.Thread(target=_quietly, daemon=True).start()


def _quietly() -> None:
    try:
        sync()
    except TraderError as e:
        log.info("Couldn't read Moomoo's order history: %s", e)
    except Exception:
        log.exception("Reading Moomoo's order history failed")


def tick() -> None:
    """Keeps the journal up to date by itself once the user has asked for Moomoo's orders, and measures new trades."""
    for where in WHERE:
        measures.fill(finished(where))
    if db.get_setting("journal_auto") and broker.config()["on"] and not _state["running"] and time.time() - _tried[0] > 3600 and db.now() - (db.get_setting("journal_synced") or 0) > 3600:
        _tried[0] = time.time()
        _quietly()


_tried = [0.0]


# ---- Reading them from a file ----

COLUMNS = {"side": ("side", "direction", "buysell", "action"), "symbol": ("symbol", "code", "stockcode", "ticker"), "name": ("name", "stockname", "companyname"),
           "status": ("status", "orderstatus"), "filled": ("filledavgprice", "filledatavgprice"), "order_time": ("ordertime", "time", "date", "tradetime", "createtime", "tradedate"),
           "fill_qty": ("fillqty", "filledqty", "filledquantity", "fillquantity"), "fill_price": ("fillprice", "filledprice", "avgfillprice", "avgprice", "averageprice"),
           "fill_time": ("filltime", "filledtime"), "qty": ("quantity", "qty", "shares"), "price": ("price",), "market": ("markets", "market"), "currency": ("currency",)}
FEE = re.compile(r"fee|commission|tax|duty|levy|gst|sst")
ZONES = {"ET": "America/New_York", "EST": "America/New_York", "EDT": "America/New_York", "HKT": "Asia/Hong_Kong", "MYT": "Asia/Kuala_Lumpur", "SGT": "Asia/Singapore"}
PLACES = {"USD": "US", "HKD": "HK", "MYR": "MY", "SGD": "SG"}


def _plain(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.replace("@", "at").lower()).replace("filledatavg", "filledavg")


def _number(text: str) -> float | None:
    try:
        v = float(re.sub(r"[,\s]|[A-Z]{3}", "", text))
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _table(text: str) -> tuple[dict[str, int], list[int], list[list[str]]]:
    """Finds the row with the column names, which need not be the first."""
    first = text[:5000]
    split = max(",\t;", key=first.count)
    rows = list(csv.reader(io.StringIO(text), delimiter=split))
    for n, row in enumerate(rows[:30]):
        names = [_plain(x) for x in row]
        cols = {k: next(names.index(x) for x in options_ if x in names) for k, options_ in COLUMNS.items() if any(x in names for x in options_)}
        if {"side", "symbol"} <= cols.keys():
            fees = [i for i, x in enumerate(names) if FEE.search(x)]
            parts = [i for i in fees if not names[i].startswith("total")]
            return cols, parts or fees, rows[n + 1:]
    seen = next((", ".join(x.strip()[:30] for x in r[:12] if x.strip()) for r in rows if sum(bool(x.strip()) for x in r) > 1), "nothing")
    raise TraderError(f"This doesn't look like Moomoo's order history. Trader looks for a column called Side and one called Symbol, and found: {seen}.")


def _reader(texts: list[str]):
    """Works out how a file writes its dates. 03/04/2026 is only accepted when other rows settle which number is the month."""
    clean = [re.sub(r"\s*\(?\b(ET|EST|EDT|HKT|MYT|SGT)\b\)?", "", t).strip() for t in texts if t.strip()]
    order = None
    slashed = [m for t in clean if (m := re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-]\d{4}", t))]
    if slashed:
        if any(int(m[1]) > 12 for m in slashed):
            order = True
        elif any(int(m[2]) > 12 for m in slashed):
            order = False
        elif any(m[1] != m[2] for m in slashed):
            raise TraderError("The dates in this file can be read as day/month or month/day. Export it again with a longer range that includes a day after the 12th.")

    def read(text: str, zone: str) -> float:
        m = re.search(r"\b(ET|EST|EDT|HKT|MYT|SGT)\b", text)
        bare = re.sub(r"\s*\(?\b(ET|EST|EDT|HKT|MYT|SGT)\b\)?", "", text).strip()
        t = pd.to_datetime(bare, dayfirst=bool(order))
        if pd.isna(t):
            raise ValueError(text)
        return (t if t.tzinfo else t.tz_localize(ZONES[m[1]] if m else zone, ambiguous=True, nonexistent="shift_forward")).timestamp()
    return read


def import_file(text: str, env: str) -> dict:
    """Reads the order history that Moomoo's desktop app exports. Rows without a side belong to the order above them, which filled in parts."""
    if env not in ("real", "paper"):
        raise TraderError("Say whether these are real or Paper Trading trades.")
    text = text.lstrip("\ufeff").replace("\x00", "")
    cols, fee_cols, rows = _table(text)

    def cell(row, key):
        i = cols.get(key)
        return row[i].strip() if i is not None and i < len(row) else ""
    if not {"filled", "fill_qty", "qty"} & cols.keys() or not {"fill_time", "order_time"} & cols.keys():
        raise TraderError("This file has no column for the filled quantity or for the time. Export the order history again with all columns.")
    read = _reader([cell(r, k) for r in rows for k in ("fill_time", "order_time")])
    groups = []
    for row in rows:
        if cell(row, "side") or cell(row, "symbol"):
            groups.append([row])
        elif groups and (cell(row, "fill_qty") or cell(row, "fill_time")):
            groups[-1].append(row)
    found, unreadable, unsupported, unfilled, seen = [], 0, 0, 0, defaultdict(int)
    for group in groups:
        head = group[0]
        parts = [(q, p) for r in group if (q := _number(cell(r, "fill_qty"))) and (p := _number(cell(r, "fill_price")))]
        if m := re.fullmatch(r"([\d,.]+)\s*@\s*([\d,.]+)", cell(head, "filled")):
            qty, price = _number(m[1]), _number(m[2])
        elif parts:
            qty = sum(q for q, _ in parts)
            price = sum(q * p for q, p in parts) / qty
        elif not {"filled", "fill_qty"} & cols.keys() and cell(head, "status").lower() in ("", "filled"):  # a list of fills instead of orders
            qty, price = _number(cell(head, "qty")), _number(cell(head, "price"))
        else:
            unfilled += 1
            continue
        if not qty or not price:
            unfilled += 1
            continue
        qty, side = abs(qty), _side(cell(head, "side"))
        raw, currency = re.sub(r"\s+", "", cell(head, "symbol")).upper(), cell(head, "currency").upper()
        place = next((p for p, words in (("US", ("US", "UNITED STATES")), ("HK", ("HK", "HONG KONG")), ("MY", ("MY", "MALAYSIA", "BURSA")), ("SG", ("SG", "SINGAPORE")))
                      if any(cell(head, "market").upper().startswith(w) for w in words)), PLACES.get(currency))
        if m := re.fullmatch(r"(US|HK|MY|SG)\.(.+)|(.+)\.(US|HK|MY|KL|SG|SI)", raw):
            place, raw = (m[1], m[2]) if m[1] else ({"KL": "MY", "SI": "SG"}.get(m[4], m[4]), m[3])
        if not place and re.fullmatch(r"[A-Z.]+(\d{6}[CP]\d+)?", raw) and not currency and "market" not in cols:
            place = "US"
        if not side or not raw or price < 0:
            unreadable += 1
            continue
        if not place:
            unsupported += 1
            continue
        code = f"{place}.{raw.zfill(5) if place == 'HK' and raw.isdigit() else raw}"
        symbol = broker.symbol_for(code)
        if not _supported(symbol, code):
            unsupported += 1
            continue
        try:
            at = max(read(t, broker.HOURS[place][0]) for r in group if (t := cell(r, "fill_time") or (cell(head, "order_time") if r is head else "")))
        except ValueError:
            unreadable += 1
            continue
        fees = [abs(v) for r in group for i in fee_cols if i < len(r) and (v := _number(r[i])) is not None]
        ref = f"{symbol}|{side[0]}|{qty:g}|{price:.6g}|{at:.0f}"
        seen[ref] += 1  # two equal orders in the same second are still two orders
        found.append({"ref": f"{ref}|{seen[ref]}", "symbol": symbol, "name": options.label(symbol) if options.parse(symbol) else cell(head, "name") or symbol, "currency": broker.MARKETS[place],
                      "side": side[0], "short": side[1], "qty": qty, "price": price, "time": at, "fees": sum(fees) if fees else None, "setup": None, "stop": None})
    if not found:
        raise TraderError("Trader found no filled orders in this file." + (f" {unreadable} rows couldn't be read." if unreadable else "") + (f" {unsupported} are in markets it doesn't cover." if unsupported else ""))
    new = _store(env, "file", found)
    return {"orders": len(found), "new": new, "known": len(found) - new, "unfilled": unfilled, "unreadable": unreadable, "unsupported": unsupported}


def remove_imported(env: str) -> int:
    """Takes back orders that only came from files."""
    with db.LOCK, db.connect() as c:
        for table in ("journal_notes", "journal_reviews", "journal_measures"):
            c.execute(f"DELETE FROM {table} WHERE key IN (SELECT 'm' || id FROM journal_orders WHERE env=? AND source='file')", (env,))
        return c.execute("DELETE FROM journal_orders WHERE env=? AND source='file'", (env,)).rowcount


# ---- From orders to trades ----

def _orders(where: str) -> list[dict]:
    if where == "sim":
        out = []
        for o in db.rows("SELECT o.*, a.currency, a.name AS account FROM orders o JOIN accounts a ON a.id=o.account_id WHERE o.status='filled' ORDER BY o.filled_at, o.id"):
            sign, away = 1 if o["side"] == "buy" else -1, o["stop_distance"]
            out.append({"key": f"s{o['id']}", "group": o["account_id"], "symbol": o["symbol"], "name": o["symbol"], "currency": o["currency"], "side": o["side"], "short": int(sign < 0), "qty": o["qty"], "price": o["fill_price"],
                        "fees": o["fees"], "time": o["filled_at"], "setup": _setup(o["source"]), "stop": o["stop_loss"] or (o["fill_price"] - sign * away if away else None)})
        return out
    # One login rarely trades the same share in two accounts, and a file doesn't say which account it came from.
    return [{**o, "key": f"m{o['id']}", "group": 0} for o in db.rows("SELECT * FROM journal_orders WHERE env=? ORDER BY time, id", (where,))]


_ended: dict[str, float] = {}


def _worth_at_end(symbol: str) -> float | None:
    """What an option was worth on its last day. Moomoo's order history doesn't mention options that ran out."""
    if symbol not in _ended:
        o = options.parse(symbol)
        try:
            days = market.candles(o["underlying"], "1d")[0]
        except TraderError:
            return None
        last = days[[d.date().isoformat() <= o["expiry"] for d in days.index]]
        if last.empty:
            return None
        gap = float(last["close"].iloc[-1]) - o["strike"]
        _ended[symbol] = max(0.0, gap if o["kind"] == "call" else -gap)
    return _ended[symbol]


def _open(o: dict, sign: int, fees: float, qty: float) -> dict:
    risk = abs(o["price"] - o["stop"]) * qty if o["stop"] and sign * (o["price"] - o["stop"]) > 0 else None
    return {"keys": [o["key"]], "symbol": o["symbol"], "name": o["name"], "currency": o["currency"], "direction": "long" if sign > 0 else "short", "opened": o["time"], "closed": None,
            "setup": o["setup"], "size": options.SIZE if options.parse(o["symbol"]) else 1, "risk": risk, "bought": qty, "in": qty * o["price"], "bought_all": qty, "cost_all": qty * o["price"], "sold": 0.0, "out": 0.0, "fees": fees,
            "held": qty, "first": o["price"], "added_losing": False, "gross": 0.0, "sign": sign, "ended": False}


def _pair(orders: list[dict]) -> tuple[list[dict], dict[str, float]]:
    """Every trade, finished or not, by average cost. Also what was sold without a buy on record, by symbol."""
    trades, now, missing = [], {}, defaultdict(float)
    for o in orders:
        where, sign, left, fee = (o["group"], o["symbol"]), 1 if o["side"] == "buy" else -1, o["qty"], (o["fees"] or 0) / o["qty"]
        t = now.get(where)
        if t and t["sign"] != sign:
            n = min(left, t["held"])
            t["gross"] += n * (o["price"] - t["in"] / t["bought"]) * t["sign"]
            t["sold"], t["out"], t["fees"], t["held"], left = t["sold"] + n, t["out"] + n * o["price"], t["fees"] + n * fee, t["held"] - n, left - n
            t["keys"].append(o["key"])
            if t["held"] < 1e-9:
                t["closed"] = o["time"]
                del now[where]
                t = None
        if left <= 1e-9:
            continue
        if t:
            # Selling a part keeps the average, so the cost of what is gone leaves the sum first.
            cost = t["in"] / t["bought"]
            t["added_losing"] = t["added_losing"] or sign * (o["price"] / cost - 1) < -0.01
            t["in"] = t["held"] * cost + left * o["price"]
            t["bought_all"] += left
            t["cost_all"] += left * o["price"]
            t["held"] += left
            t["bought"] = t["held"]
            t["fees"] += left * fee
            t["setup"] = t["setup"] or o["setup"]
            t["keys"].append(o["key"])
            if t["risk"] is not None:
                t["risk"] = t["risk"] + abs(o["price"] - o["stop"]) * left if o["stop"] else None
        elif sign < 0 and not o["short"] and not options.parse(o["symbol"]):
            missing[o["symbol"]] += left  # shares bought before the history starts, not a bet on a fall
        elif sign > 0 and o["short"]:
            missing[o["symbol"]] += left
        else:
            now[where] = t = _open(o, sign, left * fee, left)
            trades.append(t)
    for t in now.values():
        option = options.parse(t["symbol"])
        if option and options.expired(t["symbol"]) and (worth := _worth_at_end(t["symbol"])) is not None:
            t["gross"] += t["held"] * (worth - t["in"] / t["bought"]) * t["sign"]
            t.update(sold=t["sold"] + t["held"], out=t["out"] + t["held"] * worth, held=0.0, closed=options._ends(option["expiry"]), ended=True)
    return trades, dict(missing)


# ---- What a trade is grouped by ----

def _place(symbol: str) -> str | None:
    if options.parse(symbol):
        return "US"
    try:
        return broker.code_for(symbol).split(".")[0]
    except TraderError:
        return None


def market_name(symbol: str) -> str:
    if options.parse(symbol):
        return "US options"
    place = _place(symbol)
    if place:
        return {"US": "US shares", "HK": "Hong Kong shares", "MY": "Bursa Malaysia", "SG": "Singapore shares"}[place]
    return "Demo prices" if symbol.startswith("DEMO:") else "Crypto" if "-" in symbol else "Forex" if symbol.endswith("=X") else "Commodities" if symbol.endswith("=F") else "Indices" if symbol.startswith("^") else "Other"


WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
SESSIONS = ["Before the market opens", "First hour", "Middle of the day", "Last hour", "After the market closes"]
HELD = ["Within a day", "1 to 7 days", "1 to 4 weeks", "1 to 6 months", "Longer"]
ORDER = {"time": SESSIONS, "weekday": WEEKDAYS, "held": HELD}


def _minutes(clock: str) -> int:
    return int(clock[:2]) * 60 + int(clock[3:])


def groups(t: dict) -> dict[str, str]:
    place = _place(t["symbol"])
    zone, opens, closes = broker.HOURS[place] if place else (HOME, "", "")
    at = datetime.fromtimestamp(t["opened"], ZoneInfo(zone) if place else HOME)
    if place:
        m, a, b = at.hour * 60 + at.minute, _minutes(opens), _minutes(closes)
        session = SESSIONS[0 if m < a else 1 if m < a + 60 else 4 if m >= b else 3 if m >= b - 60 else 2]
    else:  # these trade around the clock, so the hour in Malaysia is what counts
        session = f"Always-open markets, {at.hour // 6 * 6:02d}:00 to {at.hour // 6 * 6 + 6:02d}:00"
    days = ((t["closed"] or db.now()) - t["opened"]) / DAY
    return {"setup": t["setup"] or NO_SETUP, "market": market_name(t["symbol"]), "time": session, "weekday": WEEKDAYS[at.weekday()],
            "held": HELD[0 if days < 1 else 1 if days < 7 else 2 if days < 28 else 3 if days < 182 else 4], "symbol": t["symbol"], "direction": "Bought first" if t["sign"] > 0 else "Sold short"}


def _sum(trades: list[dict]) -> dict:
    results = [t["net"] for t in trades]
    wins, losses = [r for r in results if r > 0], [r for r in results if r < 0]
    n = len(results)
    return {"trades": n, "wins": len(wins), "win_rate": 100 * len(wins) / n if n else None, "total": sum(results), "average": sum(results) / n if n else None, "average_win": sum(wins) / len(wins) if wins else None,
            "average_loss": sum(losses) / len(losses) if losses else None, "profit_factor": sum(wins) / -sum(losses) if losses else None, "best": max(results, default=None), "worst": min(results, default=None),
            "few": n < FEW}


def _apart(group: list[dict], rest: list[dict]) -> bool:
    """Whether a group did better or worse than the other trades by more than luck easily explains (Welch's test). In a good year every
    group makes money, so being above zero says little. The bar is high because many groups are compared at once."""
    if min(len(group), len(rest)) < FEW:
        return False
    a, b = [t["net"] for t in group], [t["net"] for t in rest]
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    error = math.sqrt(sum((x - ma) ** 2 for x in a) / (len(a) - 1) / len(a) + sum((x - mb) ** 2 for x in b) / (len(b) - 1) / len(b))
    return abs(ma - mb) > 2.6 * error


def _against(group: list[dict], every: list[dict]) -> dict:
    inside = {t["key"] for t in group}
    rest = [t for t in every if t["key"] not in inside]
    return {"others": sum(t["net"] for t in rest) / len(rest) if rest else None, "clear": _apart(group, rest)}


def _rates(currencies: set[str]) -> dict[str, pd.Series]:
    """Daily exchange rates to ringgit, so a trade counts at the rate of the day it ended."""
    return {c: market.candles("MYR=X" if c == "USD" else f"{c}MYR=X", "1d")[0]["close"] for c in currencies if c != "MYR"}


def _rate(rates: dict, currency: str, at: float) -> float:
    if currency == "MYR":
        return 1.0
    s = rates[currency]
    # Moomoo's times have milliseconds, and pandas refuses to look those up among Yahoo's days, which count in whole seconds.
    return float(s.iloc[max(0, s.index.searchsorted(pd.Timestamp(int(at), unit="s", tz="UTC"), side="right") - 1)])


def _notes() -> dict[str, dict]:
    return {n["key"]: n for n in db.rows("SELECT * FROM journal_notes")}


def _all(where: str) -> tuple[list[dict], dict[str, float]]:
    trades, missing = _pair(_orders(where))
    notes = _notes()
    for t in trades:
        n = next((notes[k] for k in t["keys"] if k in notes), None)
        # A name the user chose wins, and an emptied one stays empty.
        t.update(key=t["keys"][0], auto=t["setup"], note=(n or {}).get("note") or "")
        if n and n["setup"] is not None:
            t["setup"] = n["setup"] or None
        t["net_own"] = round(t["gross"] * t["size"] - t["fees"], 6)  # so that breaking even is exactly zero
        t["cost"] = t["cost_all"] * t["size"]
        t["own_verdict"] = (n or {}).get("verdict")
        t["qty"], t["entry"], t["exit"] = t["bought_all"], t["cost_all"] / t["bought_all"], t["out"] / t["sold"] if t["sold"] else None
    return trades, missing


def finished(where: str) -> list[dict]:
    return [t for t in _all(where)[0] if t["closed"]]


def _habits(done: list[dict]) -> None:
    """Adds how each trade was entered: on the chart, and in relation to the trades before it."""
    measures.attach(done)
    losses, sizes = [t["closed"] for t in done if t["net_own"] < 0], defaultdict(list)  # done is in order of closing
    for t in sorted(done, key=lambda t: t["opened"]):
        t["entry_names"] = measures.names(t["measured"])
        n = bisect.bisect_right(losses, t["opened"])
        if n and t["opened"] - losses[n - 1] < SOON:
            t["entry_names"].append(AFTER_LOSS)
        before = sizes[t["currency"]]
        if len(before) >= 5 and t["cost"] > 2 * before[len(before) // 2]:
            t["entry_names"].append(BIG)
        bisect.insort(before, t["cost"])
        if t["added_losing"]:
            t["entry_names"].append(ADDED)


def report(where: str | None = None, days: int | None = None, full: bool = False) -> dict:
    """full keeps what the AI review needs about each trade."""
    counts = {**{k: 0 for k in WHERE}, **{r["env"]: r["n"] for r in db.rows("SELECT env, COUNT(*) AS n FROM journal_orders GROUP BY env")},
              "sim": db.row("SELECT COUNT(*) AS n FROM orders WHERE status='filled'")["n"]}
    where = where or next((k for k in WHERE if counts[k]), "real")
    if where not in WHERE:
        raise TraderError("Choose real, paper or sim.")
    trades, missing = _all(where)
    done = sorted((t for t in trades if t["closed"]), key=lambda t: t["closed"])
    _habits(done)
    done = [t for t in done if not days or t["closed"] >= db.now() - days * DAY]
    still = [t for t in trades if not t["closed"]]
    used = {t["currency"] for t in done}
    currency = used.pop() if len(used) == 1 else "MYR"
    rates = _rates({t["currency"] for t in done}) if used else {}
    for t in done:
        t["net"] = t["net_own"] * (_rate(rates, t["currency"], t["closed"]) if used else 1)
    by = defaultdict(lambda: defaultdict(list))
    for t in done:
        t["groups"] = groups(t)
        for k, v in t["groups"].items():
            by[k][v].append(t)
        for v in t["entry_names"]:  # a trade can be in several of these
            by["entry"][v].append(t)
    total, line = 0.0, []
    for t in done:
        total += t["net"]
        line.append({"time": t["closed"], "value": total})
    breakdown = {k: sorted(({"name": name, **_sum(ts), **_against(ts, done)} for name, ts in found.items()),
                           key=(lambda g, order=ORDER.get(k): (order.index(g["name"]) if g["name"] in order else 99, g["name"])) if k in ORDER else (lambda g: -g["total"])) for k, found in by.items()}
    reviews = {x["key"]: x for x in db.rows("SELECT * FROM journal_reviews")}
    for t in done:
        x = reviews.get(t["key"])
        t.update(reviewed=bool(x), verdict=t["own_verdict"] or (x["verdict"] if x else None), why=x["reason"] if x else None)
        t["times_risk"] = t["net_own"] / (t["risk"] * t["size"]) if t["risk"] else None
    show = ("key", "symbol", "name", "currency", "direction", "opened", "closed", "setup", "auto", "note", "qty", "entry", "exit", "fees", "ended", "net", "verdict", "own_verdict", "why", "reviewed", "measured", "entry_names", "times_risk") + (("groups",) if full else ())
    paid = _orders(where) if where == "real" else []
    return {"where": where, "counts": counts, "currency": currency, "converted": bool(used), "summary": _sum(done), "line": line, "breakdown": breakdown,
            "standouts": [{"by": k, **g} for k in ("setup", "entry", "market", "time", "weekday", "held") for g in breakdown.get(k, []) if g["clear"] and g["name"] != NO_SETUP],
            "trades": [{**{k: t[k] for k in show}, "own": t["net_own"], "return_percent": 100 * t["net_own"] / t["cost"] if t["cost"] else None} for t in reversed(done[-2000:])],
            "open": [{"key": t["key"], "symbol": t["symbol"], "held": t["held"], "currency": t["currency"], "taken": t["net_own"] if t["sold"] else None} for t in still],
            "missing": [{"symbol": k, "qty": v} for k, v in missing.items()], "no_fees": sum(1 for o in paid if o["fees"] is None),
            "setups": sorted({t["setup"] for t in trades if t["setup"]} | {n["setup"] for n in _notes().values() if n["setup"]}), "few": FEW,
            "sync": {**_state, "last": db.get_setting("journal_synced"), "on": broker.config()["on"], "auto": bool(db.get_setting("journal_auto"))}}


def annotate(key: str, setup: str, note: str, verdict: str | None = None) -> dict:
    """The user's own words about a trade. An empty setup is kept, so it also clears a name the app filled in."""
    table = {"m": "journal_orders", "s": "orders"}.get(key[:1])
    if not table or not key[1:].isdigit() or not db.row(f"SELECT 1 FROM {table} WHERE id=?", (int(key[1:]),)):
        raise TraderError("That trade isn't in the journal any more.")
    db.run("INSERT INTO journal_notes(key,setup,note,updated,verdict) VALUES(?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET setup=excluded.setup, note=excluded.note, updated=excluded.updated, verdict=excluded.verdict",
           (key, setup.strip(), note.strip(), db.now(), verdict))
    return {"ok": True}


def brief(where: str | None = None, days: int | None = None) -> dict:
    """The journal in few words, for the assistant."""
    r = report(where, days)
    small = ("name", "trades", "win_rate", "total", "average", "few", "clear")
    tidy = lambda d: {k: round(v, 2) if isinstance(v, float) else v for k, v in d.items()}  # noqa: E731
    return {"kind": WHERE[r["where"]], "currency": r["currency"], "summary": tidy(r["summary"]), "by": {k: [tidy({x: g[x] for x in small}) for g in v[:12]] for k, v in r["breakdown"].items()},
            "latest": [tidy({k: t[k] for k in ("symbol", "direction", "setup", "note", "net", "return_percent", "verdict", "why")}) for t in r["trades"][:15]], "sales_without_a_buy_on_record": len(r["missing"]),
            "how_to_read": f"few means under {FEW} trades, too few to judge. clear means the group did better or worse than the user's other trades by more than luck easily explains."}
