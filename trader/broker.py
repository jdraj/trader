"""Moomoo: accounts, positions, and orders that only go out after the user approves each one.

Moomoo's own program, OpenD, runs on the user's computer and holds their login. This app talks to it on this computer
only, and never asks for or stores the trading password: the user unlocks trading in OpenD's window.

An order starts as a ticket. The assistant and the interface can create tickets, but only `approve`, which is called by
the approval dialog, sends one. A ticket is sent at most once: when the outcome is unclear it is looked up, never resent.
"""
import logging
import math
import re
import socket
import threading
import time
from contextlib import contextmanager

import pandas as pd

from . import db, market, options
from .errors import TraderError

log = logging.getLogger("trader.broker")
HOST = "127.0.0.1"
VALID_FOR = 30 * 60
MARKETS = {"US": "USD", "HK": "HKD", "MY": "MYR", "SG": "SGD"}
SUFFIX = {".HK": "HK", ".KL": "MY", ".SI": "SG"}
HOME = {"FUTUMY": "MYR", "FUTUSG": "SGD", "FUTUSECURITIES": "HKD", "FUTUAU": "AUD", "FUTUCA": "CAD", "FUTUJP": "JPY"}
OPEN = {"UNSUBMITTED", "WAITING_SUBMIT", "SUBMITTING", "SUBMITTED", "FILLED_PART", "CANCELLING_PART", "CANCELLING_ALL", "TIMEOUT"}
WORDS = {"UNSUBMITTED": "Waiting", "WAITING_SUBMIT": "Waiting", "SUBMITTING": "Sending", "SUBMITTED": "Open", "FILLED_PART": "Partly filled",
         "FILLED_ALL": "Filled", "CANCELLING_PART": "Cancelling", "CANCELLING_ALL": "Cancelling", "CANCELLED_PART": "Partly filled, rest cancelled",
         "CANCELLED_ALL": "Cancelled", "SUBMIT_FAILED": "Rejected", "FAILED": "Rejected", "FILL_CANCELLED": "Fill reversed", "DISABLED": "Off", "DELETED": "Deleted", "TIMEOUT": "Unclear"}


# ---- Settings ----

def config() -> dict:
    from . import guard
    return {"on": False, "port": 11111, "real": False, "real_options": False, "largest": 2000.0, "day_loss": 1000.0, **guard.DEFAULTS, **(db.get_setting("moomoo") or {})}


def configure(**change) -> dict:
    c = {**config(), **{k: v for k, v in change.items() if v is not None}}
    if not 1 <= c["port"] <= 65535:
        raise TraderError("The port must be between 1 and 65535.")
    if not (math.isfinite(c["largest"]) and c["largest"] > 0):
        raise TraderError("The largest order must be more than zero.")
    if not (math.isfinite(c["day_loss"]) and c["day_loss"] > 0):
        raise TraderError("The daily loss limit must be more than zero.")
    from . import guard
    if wrong := guard.problem(c):
        raise TraderError(wrong)
    old = config()
    if any(c[k] > old[k] for k in ("real_day_loss", "real_week_loss")):
        guard.forget()
    if c["day_loss"] > old["day_loss"]:
        from . import runs
        runs.clear_limit()
    db.set_setting("moomoo", c)
    _refused.clear()  # the account may include more now
    _history.clear()
    if not c["on"] or "port" in change:
        _link.close()
    return c


# ---- Symbols ----

def code_for(symbol: str) -> str:
    """AAPL -> US.AAPL, 0700.HK -> HK.00700, 1155.KL -> MY.1155"""
    symbol = market.clean_symbol(symbol)
    if options.parse(symbol):
        return options.code_for(symbol)
    for suffix, place in SUFFIX.items():
        if symbol.endswith(suffix):
            base = symbol.removesuffix(suffix)
            return f"{place}.{base.zfill(5) if place == 'HK' else base}"
    if not re.fullmatch(r"[A-Z]{1,5}(-[A-Z]{1,2})?", symbol):
        raise TraderError(f"{symbol} can't be traded through Moomoo here. US, Hong Kong, Malaysian and Singapore shares and funds can.")
    return f"US.{symbol.replace('-', '.')}"


def symbol_for(code: str) -> str:
    place, _, base = code.partition(".")
    if place == "US":
        return options.symbol_for(base) or base.replace(".", "-")
    if place == "HK" and base.isdigit():
        return f"{int(base):04d}.HK"
    return base + {v: k for k, v in SUFFIX.items()}.get(place, "")


# ---- Connection ----

class Link:
    """One connection for trading and one for quotes, opened when first needed."""

    def __init__(self):
        self._lock, self._open = threading.RLock(), {}

    def close(self):
        with self._lock:
            for ctx in self._open.values():
                threading.Thread(target=ctx.close, daemon=True).start()
            self._open = {}

    def get(self, kind: str):
        c = config()
        if not c["on"]:
            raise TraderError("Moomoo is switched off in Settings.")
        with self._lock:
            ctx = self._open.get(kind)
            if ctx is not None and str(ctx.status) == "READY":
                return ctx
            try:
                socket.create_connection((HOST, c["port"]), 1).close()
            except OSError as e:
                self.close()
                raise TraderError("Moomoo OpenD isn't running. Open it and log in, then try again.") from e
            if ctx is not None:
                self._open.pop(kind)
                threading.Thread(target=ctx.close, daemon=True).start()
            self._open[kind] = self._connect(kind, c["port"])
            return self._open[kind]

    @staticmethod
    def _connect(kind, port):
        # Moomoo's library retries forever inside its constructor, so it gets its own thread and a deadline.
        made, gave_up, guard = [], threading.Event(), threading.Lock()

        def build():
            try:
                import moomoo as mm
                logging.getLogger("FTConsoleLog").setLevel(logging.CRITICAL)
                mm.SysConfig.set_all_thread_daemon(True)
                ctx = mm.OpenQuoteContext(HOST, port) if kind == "quote" else \
                    mm.OpenSecTradeContext(filter_trdmarket=mm.TrdMarket.NONE, host=HOST, port=port, security_firm=mm.SecurityFirm.NONE)
                ctx.set_sync_query_connect_timeout(5)
            except (Exception, SystemExit) as e:  # the library exits the program when a part of it is missing
                log.warning("Couldn't start Moomoo's library: %s", e)
                return
            with guard:
                if not gave_up.is_set():
                    made.append(ctx)
                    return
            ctx.close()
        t = threading.Thread(target=build, daemon=True)
        t.start()
        t.join(12)
        with guard:
            if not made:
                gave_up.set()
                raise TraderError("Moomoo OpenD didn't answer. Check that you're logged in there, then try again.")
        return made[0]


_link = Link()


class Unclear(TraderError):
    """The request may or may not have reached Moomoo."""


def _ask(kind: str, method: str, *args, **kwargs):
    ret, data, *_ = getattr(_link.get(kind), method)(*args, **kwargs)
    if ret == 0:
        return data.to_dict("records") if hasattr(data, "to_dict") else data
    text = re.sub(r"\s+", " ", str(data)).strip()[:300]
    if "unlock" in text.lower():
        raise TraderError("Trading is locked. Click the unlock button in the OpenD window, enter your trading password there, then try again.")
    if re.search(r"time ?out|disconnect|connection|PacketErr", text, re.I):
        raise Unclear(f"Moomoo didn't confirm: {text}")
    raise TraderError(f"Moomoo: {text}")


def size(symbol: str) -> int:
    """How many shares one of these stands for."""
    return options.SIZE if options.parse(symbol) else 1


def number(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None  # Moomoo sends "N/A"
    return v if math.isfinite(v) else None


# ---- Reading ----

def accounts() -> list[dict]:
    out = []
    for a in _ask("trade", "get_acc_list"):
        places = [m for m in a["trdmarket_auth"] if m in MARKETS]
        if not places or a["acc_status"] not in ("ACTIVE", "N/A") or a["acc_role"] == "IPO":
            continue
        kind = str(a.get("sim_acc_type", ""))  # Moomoo has separate Paper Trading accounts for shares and for options
        if a["trd_env"] != "REAL" and kind == "OPTION" and "US" not in places:
            continue
        real, number = a["trd_env"] == "REAL", next((str(a[k]) for k in ("uni_card_num", "card_num") if str(a[k]) not in ("", "N/A")), str(a["acc_id"]))
        out.append({"id": str(int(a["acc_id"])), "real": real, "markets": places,
                    "shares": real or kind != "OPTION", "options": "US" in places and (real or kind in ("OPTION", "STOCK_AND_OPTION")),
                    "label": f"Real account ending {number[-4:]}" if real else f"Moomoo Paper Trading{' options' if kind == 'OPTION' else ''}, {'/'.join(places)}",
                    "currency": HOME.get(a["security_firm"], "USD") if real else MARKETS[places[0]]})
    return sorted(out, key=lambda a: a["real"])


def _account(account_id: str) -> dict:
    found = next((a for a in accounts() if a["id"] == account_id), None)
    if not found:
        raise TraderError("That Moomoo account isn't available. Check which login OpenD is using.")
    return found


def _where(a: dict) -> dict:
    return {"trd_env": "REAL" if a["real"] else "SIMULATE", "acc_id": int(a["id"])}


def positions(a: dict) -> list[dict]:
    return [{"symbol": symbol_for(p["code"]), "code": p["code"], "name": p["stock_name"], "qty": number(p["qty"]) or 0, "can_sell": number(p["can_sell_qty"]) or 0,
             "cost": number(p["average_cost"]) or number(p["cost_price"]), "last": number(p["nominal_price"]), "value": number(p["market_val"]),
             "gain": number(p["unrealized_pl"]) if number(p["unrealized_pl"]) is not None else number(p["pl_val"]), "currency": p["currency"], "side": p["position_side"]}
            for p in _ask("trade", "position_list_query", **_where(a)) if number(p["qty"])]


_looks = threading.local()


@contextmanager
def one_look():
    """Within this, a list of orders is read from Moomoo once, not once per ticket. Moomoo limits how often apps may ask."""
    _looks.orders = {}
    try:
        yield
    finally:
        _looks.orders = None


def _orders(a: dict, history: bool = False) -> list[dict]:
    seen, key = getattr(_looks, "orders", None), (a["id"], history)
    if seen is None:
        return _read_orders(a, history)
    if key not in seen:
        seen[key] = _read_orders(a, history)
    return seen[key]


def _change(a: dict, method: str, *args, **kwargs):
    """Places or cancels an order, after which lists read before are out of date."""
    try:
        return _ask("trade", method, *args, **kwargs, **_where(a))
    finally:
        if getattr(_looks, "orders", None) is not None:
            _looks.orders = {}


def _read_orders(a: dict, history: bool) -> list[dict]:
    method = "history_order_list_query" if history else "order_list_query"
    return [{"id": str(o["order_id"]), "symbol": symbol_for(o["code"]), "code": o["code"], "name": o["stock_name"],
             "side": "buy" if str(o["trd_side"]).startswith("BUY") else "sell", "short": str(o["trd_side"]) in ("SELL_SHORT", "BUY_BACK"), "type": str(o["order_type"]).replace("_", " ").lower().replace("normal", "limit"),
             "qty": number(o["qty"]) or 0, "price": number(o["price"]), "trigger": number(o["aux_price"]), "filled": number(o["dealt_qty"]) or 0,
             "fill_price": number(o["dealt_avg_price"]), "state": o["order_status"], "status": WORDS.get(o["order_status"], "Unknown"),
             "open": o["order_status"] in OPEN, "time": o["create_time"], "updated": o["updated_time"], "currency": o["currency"], "remark": o["remark"],
             "message": o["last_err_msg"] if o["last_err_msg"] not in ("", "N/A") else None}
            for o in _ask("trade", method, **_where(a))]


def past_orders(a: dict, start: str, end: str) -> list[dict]:
    """Every order between two days that filled, at least in part. Moomoo answers for at most 90 days at a time."""
    rows = _ask("trade", "history_order_list_query", start=start, end=end, **_where(a))
    return [{"id": str(o["order_id"]), "code": o["code"], "name": o["stock_name"], "side": str(o["trd_side"]), "qty": number(o["dealt_qty"]), "price": number(o["dealt_avg_price"]),
             "currency": o["currency"], "remark": o["remark"], "placed": o["create_time"], "updated": o["updated_time"], "full": o["order_status"] == "FILLED_ALL"}
            for o in rows if number(o["dealt_qty"]) and number(o["dealt_avg_price"]) and o["order_status"] != "FILL_CANCELLED"]


def order_fees(a: dict, order_ids: list[str]) -> dict[str, float]:
    """What Moomoo charged for each order, for up to 400 orders. Paper Trading accounts have no fees."""
    return {str(r["order_id"]): number(r["fee_amount"]) for r in _ask("trade", "order_fee_query", order_id_list=order_ids, **_where(a)) if number(r["fee_amount"]) is not None}


def account(account_id: str) -> dict:
    a = _account(account_id)
    funds = _ask("trade", "accinfo_query", currency=a["currency"], **_where(a))[0]
    return {**a, "total": number(funds["total_assets"]), "cash": number(funds["cash"]), "invested": number(funds["market_val"]), "power": number(funds["power"]),
            "positions": positions(a), "orders": _orders(a)}


def status() -> dict:
    c = config()
    out = {**c, "connected": False, "message": None, "accounts": [], "waiting": len(tickets("waiting"))}
    if c["on"]:
        try:
            out.update(accounts=accounts(), connected=True)
        except TraderError as e:
            out["message"] = str(e)
    return out


def connect_quotes() -> None:
    _link.get("quote")


def snapshot(codes: list[str]) -> list[dict]:
    return _ask("quote", "get_market_snapshot", codes)


def lot_size(symbol: str, info) -> float:
    """Lots differ by company in Hong Kong, and only Moomoo knows them."""
    if not symbol.endswith(".HK"):
        return max(1, info.lot)
    lot = number(snapshot([code_for(symbol)])[0]["lot_size"])
    if not lot:
        raise TraderError(f"Moomoo didn't say how many {symbol} shares are in a lot.")
    return lot


# ---- Price history ----

HOURS = {"US": ("America/New_York", "09:30", "16:00"), "HK": ("Asia/Hong_Kong", "09:30", "16:00"), "MY": ("Asia/Kuala_Lumpur", "09:00", "17:00"), "SG": ("Asia/Singapore", "09:00", "17:00")}
BARS = {"15m": ("K_15M", 60), "30m": ("K_30M", 100), "1h": ("K_60M", 240), "1d": ("K_DAY", 2200), "1wk": ("K_WEEK", 3600)}  # and how many days back
_history: dict[tuple, tuple[float, pd.DataFrame]] = {}
_refused: dict[str, float] = {}


def history(symbol: str, interval: str) -> pd.DataFrame | None:
    """Moomoo's own bars, in the same form as `market.candles`. Nothing when the user's account doesn't include them, so another source can be used.
    A lost connection is an error instead, because a strategy shouldn't change its source for a moment."""
    if interval not in BARS or time.time() < _refused.get(symbol, 0):
        return None
    hit = _history.get((symbol, interval))
    if hit and time.time() - hit[0] < (45 if market.INTERVALS[interval] < 86400 else 120):
        return hit[1]
    code, (kind, back) = code_for(symbol), BARS[interval]
    today = pd.Timestamp(db.now(), unit="s", tz="UTC").tz_convert(HOURS[code.split(".")[0]][0])
    try:
        rows = _ask("quote", "request_history_kline", code, start=f"{today - pd.Timedelta(days=back):%Y-%m-%d}", end=f"{today:%Y-%m-%d}", ktype=kind, autype="qfq", max_count=None)
    except Unclear:
        raise
    except TraderError as e:
        if not str(e).startswith("Moomoo: ") or re.search(r"frequen|too many", str(e), re.I):
            raise
        log.info("No price history from Moomoo for %s: %s", symbol, e)
        _refused[symbol] = time.time() + 3600
        return None
    frame = _frame(rows, interval, code.split(".")[0])
    if frame.empty:
        _refused[symbol] = time.time() + 3600
        return None
    if len(_history) > 100:
        _history.clear()
    _history[symbol, interval] = (time.time(), frame)
    return frame


def _frame(rows: list[dict], interval: str, place: str) -> pd.DataFrame:
    zone, opens, closes = HOURS[place]
    frame = pd.DataFrame(rows, columns=["time_key", *market.COLUMNS])
    index = pd.DatetimeIndex(pd.to_datetime(frame.pop("time_key")))
    if interval == "1wk":
        index = index.normalize() - pd.to_timedelta(index.day_of_week, unit="D")  # Yahoo names a week by its Monday
    elif interval == "1d":
        index = index.normalize()
    elif len(index):
        clock = index.strftime("%H:%M")
        if not ((clock == opens).any() and not (clock >= closes).any()):  # bars carry the time they end, and ours the time they start
            starts = index - pd.Timedelta(seconds=market.INTERVALS[interval])
            before = index.to_series().shift().to_numpy()
            index = pd.DatetimeIndex([max(s, b) if pd.notna(b) and b.date() == s.date() else s for s, b in zip(starts, pd.DatetimeIndex(before))])  # the last bar of a day can be short
    frame.index = index.tz_localize(zone)
    frame = frame.apply(pd.to_numeric, errors="coerce").dropna(subset=["open", "high", "low", "close"]).astype(float)
    frame = frame[(frame["close"] > 0) & ~frame.index.duplicated(keep="last")]
    return frame.sort_index()


def quote(symbol: str) -> dict:
    """Moomoo's live price if the user's plan includes it for programs, otherwise the free one."""
    if options.parse(symbol):
        return options.quote(symbol)
    try:
        snap = snapshot([code_for(symbol)])[0]
        if number(snap["last_price"]):
            return {"price": number(snap["last_price"]), "source": "Moomoo, live"}
    except TraderError:
        pass
    frame, info = market.candles(symbol, "1m" if not symbol.startswith("DEMO:") else "1d")
    return {"price": float(frame["close"].iloc[-1]), "source": f"{info.source}, may be delayed"}


def live_prices() -> list[dict]:
    """Which markets the user's Moomoo login gets live prices for."""
    out = []
    for name, code in (("US shares", "US.AAPL"), ("Hong Kong shares", "HK.00700"), ("Bursa Malaysia", "MY.1155"), ("Singapore shares", "SG.D05")):
        try:
            out.append({"market": name, "live": bool(number(snapshot([code])[0]["last_price"]))})
        except TraderError:
            out.append({"market": name, "live": False})
    return out


# ---- Tickets ----

def by_hand(symbol: str, real: bool) -> str | None:
    """Why Trader can't send this order, if so. Moomoo takes no real orders for Malaysian shares from other programs (its support, December 2026)."""
    if real and symbol.endswith(".KL"):
        return f"Moomoo doesn't take real orders for Malaysian shares from Trader. Buy or sell {symbol} in the Moomoo app instead."
    return None


def in_ringgit(value: float, currency: str) -> float:
    if currency == "MYR":
        return value
    pair = "MYR=X" if currency == "USD" else f"{currency}MYR=X"
    return value * float(market.candles(pair, "1d")[0]["close"].iloc[-1])


def _check(t: dict, a: dict, typed: str | None = None, seen: bool = False, sending: bool = False) -> None:
    """Rules an order must pass both when it is written and again when it is approved."""
    c, place = config(), t["code"].split(".")[0]
    if a["real"] and t.get("plan_id"):
        raise TraderError("Step plans can't use real money.")
    option = options.parse(t["symbol"])
    if option and not a["options"]:
        raise TraderError(f"{a['label']} can't trade options. " + ("Choose an account that can trade in the US." if a["real"] else "Moomoo has a separate Paper Trading account for options."))
    if not option and not a["shares"]:
        raise TraderError(f"{a['label']} is for options only. Choose another account for shares.")
    if option and options.expired(t["symbol"]):
        raise TraderError(f"{options.label(t['symbol'])} has expired.")
    if place not in a["markets"]:
        raise TraderError(f"{a['label']} can't trade {t['symbol']}." + ("" if a["real"] else " Moomoo's Paper Trading accounts cover US and Hong Kong shares."))
    if a["real"] and not c["real"]:
        raise TraderError("Real-money orders are switched off. You can allow them in Settings, under Moomoo.")
    if a["real"] and option and t["side"] == "buy" and not c["real_options"]:
        raise TraderError("Buying options with real money is switched off. You can allow it in Settings, under Moomoo.")
    if t["side"] == "sell":
        _covered(t, a)
        return
    from . import runs
    if runs.limit_hit(t["env"]):
        raise TraderError("Your strategies reached today's loss limit, so Trader won't buy in this kind of account until tomorrow. You can raise the limit in Settings.")
    if a["real"]:
        cost = in_ringgit(t["qty"] * t["price"] * t["multiplier"], t["currency"])
        if cost > c["largest"]:
            raise TraderError(f"This order is about RM{cost:,.0f}, above your limit of RM{c['largest']:,.0f} per order. You can change the limit in Settings.")
        from . import guard
        guard.check(t, typed, seen, sending)


def _covered(t: dict, a: dict) -> None:
    """You can only sell shares you hold that no other open order is already selling."""
    held = sum(p["qty"] for p in positions(a) if p["code"] == t["code"] and p["side"] != "SHORT")
    promised = sum(o["qty"] - o["filled"] for o in _orders(a) if o["open"] and o["side"] == "sell" and o["code"] == t["code"])
    if t["qty"] > held:
        raise TraderError(f"You hold {options.described(t['symbol'], held)} in this account, so you can't sell {t['qty']:g}.")
    if t["qty"] + promised > held:  # otherwise a leftover stop loss could sell shares you no longer have
        raise TraderError(f"Open sell orders already cover {promised:g} of your {options.described(t['symbol'], held)}. Cancel them first.")


def create(account_id: str, symbol: str, side: str, type: str, qty: float, price: float | None = None, stop_loss: float | None = None,
           reason: str | None = None, source: str = "you", run: dict | None = None, seen: float | None = None) -> dict:
    """Writes an order for the user to approve. Nothing is sent to Moomoo. `run` holds the extra columns of an order that a strategy or step plan writes,
    and `seen` is the price when a trade was suggested, if that was earlier."""
    code, a = code_for(symbol), _account(account_id)
    symbol = symbol_for(code)
    if why := by_hand(symbol, a["real"]):
        raise TraderError(why)
    if side not in ("buy", "sell") or type not in ("market", "limit"):
        raise TraderError("Moomoo orders here are market or limit, to buy or sell.")
    if not math.isfinite(qty) or qty <= 0 or qty != int(qty):
        raise TraderError(f"The quantity must be a whole number of {'contracts' if options.parse(symbol) else 'shares'}.")
    if any(v is not None and not (math.isfinite(v) and v > 0) for v in (price, stop_loss)):
        raise TraderError("Prices must be more than zero.")
    if type == "limit" and price is None:
        raise TraderError("A limit order needs a price.")
    option = options.parse(symbol)
    if option:
        if type != "limit":
            raise TraderError("Options here take limit orders only, because the gap between buying and selling prices can be wide.")
        if stop_loss is not None:
            raise TraderError("Options here don't take a stop loss. The most you can lose is what you pay.")
        if round(price, 2) != price:
            raise TraderError("Option prices have at most two decimals.")
        name = options.label(symbol)
    else:
        info = market.candles(symbol, "1d")[1]
        name = info.name
        if qty % info.lot:
            raise TraderError(f"{symbol} trades in lots of {info.lot:g}.")
    q = quote(symbol)
    at = price if type == "limit" else q["price"]
    if stop_loss is not None:
        if side == "sell":
            raise TraderError("A stop loss goes with a buy. To protect shares you already hold, set it in the Moomoo app.")
        if not a["real"]:
            raise TraderError("Moomoo's Paper Trading accounts don't take stop orders. Leave the stop loss empty.")
        if stop_loss >= at:
            raise TraderError(f"The stop loss must be below the buying price of {at:g}.")
    t = {"account": a["id"], "env": "real" if a["real"] else "paper", "label": a["label"], "symbol": symbol, "code": code, "name": name, "multiplier": size(symbol), "seen": seen or q["price"],
         "currency": MARKETS[code.split(".")[0]], "side": side, "type": type, "qty": float(qty), "price": at,
         "price_source": "Your limit" if type == "limit" else q["source"], "stop_loss": stop_loss, "reason": reason, "source": source,
         "created": db.now(), "stop_state": "waiting" if stop_loss else None, **(run or {})}
    if not (run and side == "sell"):  # a run's own stop loss covers its shares until the sale is approved
        _check(t, a)
    return ticket(db.run(f"INSERT INTO tickets({','.join(t)}) VALUES({','.join('?' * len(t))})", tuple(t.values())))


def _expire() -> None:
    db.run("UPDATE tickets SET status='expired', message='Not approved in time' WHERE status='waiting' AND COALESCE(expires, created+?)<?", (VALID_FOR, db.now()))


def ticket(ticket_id: int) -> dict:
    _expire()
    t = db.row("SELECT * FROM tickets WHERE id=?", (ticket_id,))
    if not t:
        raise TraderError("That order doesn't exist.")
    return t


def tickets(status: str | None = None) -> list[dict]:
    _expire()
    where, args = ("WHERE status=?", (status,)) if status else ("", ())
    return db.rows(f"SELECT * FROM tickets {where} ORDER BY id DESC LIMIT 100", args)


def stops_to_place() -> int:
    """Stop losses that this app still has to send to Moomoo, which it can only do while it is open."""
    return db.row("SELECT COUNT(*) AS n FROM tickets WHERE stop_loss IS NOT NULL AND (status IN ('sending','sent','unclear') "
                  "OR (status='filled' AND stop_state IN ('waiting','sending','releasing','released')))")["n"]


def dismiss(ticket_id: int) -> dict:
    db.run("UPDATE tickets SET status='dismissed' WHERE id=? AND status='waiting'", (ticket_id,))
    return ticket(ticket_id)


def claim(ticket_id: int, column: str, old: str, new: str) -> bool:
    """Moves a ticket on only if nobody else has, so two clicks can't send two orders."""
    with db.connect() as c:
        return c.execute(f"UPDATE tickets SET {column}=? WHERE id=? AND {column}=?", (new, ticket_id, old)).rowcount == 1


def tag(ticket_id: int, kind: str = "") -> str:
    """Written on the order at Moomoo, so it can be found again. Includes when this app's records began, in case they are reset."""
    began = db.get_setting("moomoo_tag")
    if not began:
        began = format(int(db.now()), "x")
        db.set_setting("moomoo_tag", began)
    return f"trader-{began}-{ticket_id}{kind}"


def _stop_tag(t: dict) -> str:
    return tag(t["id"], f"s{t['stop_n'] or ''}")  # numbered, because a stop loss can be cancelled and placed again


def _own(r: dict, tag: str) -> str | None:
    """The new order's number, unless the reply describes some other order. `follow` then finds it by its tag."""
    return None if isinstance(r.get("remark"), str) and r["remark"] != tag else str(r["order_id"])


_approving = threading.RLock()


def approve(ticket_id: int, typed: str | None = None, seen: bool = False) -> dict:
    """Sends an order to Moomoo. Only the user calls this, with the approval dialog or the button on the notification.
    `typed` and `seen` say what they did in the dialog about a real buy that `guard` has something to say about."""
    with _approving:
        return _approve(ticket_id, typed, seen)


def _approve(ticket_id: int, typed: str | None, seen: bool) -> dict:
    from . import runs
    t = ticket(ticket_id)
    if t["status"] != "waiting":
        raise TraderError("This order is no longer waiting for approval.")
    a = _account(t["account"])
    if why := by_hand(t["symbol"], a["real"]):  # before anything is cancelled to make room for it
        raise TraderError(why)
    if t["type"] == "market":
        q = quote(t["symbol"])
        if abs(q["price"] / t["price"] - 1) > 0.01:
            db.run("UPDATE tickets SET price=?, price_source=? WHERE id=? AND status='waiting'", (q["price"], q["source"], ticket_id))
            raise TraderError(f"The price moved from {t['price']:g} to {q['price']:g} since this was written. Check the new figures, then approve again.")
        t["price"] = q["price"]
        if t["side"] == "buy" and (t["stop_loss"] or t["watch_stop"] or 0) >= t["price"]:
            raise TraderError(f"The price is now {t['price']:g}, at or below your stop loss. Dismiss this order and write a new one.")
    if t["run_id"] and t["side"] == "sell":
        if a["real"] and not config()["real"]:
            raise TraderError("Real-money orders are switched off. You can allow them in Settings, under Moomoo.")
        runs.release(t, a)
    if t["plan_id"]:
        from . import plans
        plans.check_ticket(t, a)
    _check(t, a, typed, seen, sending=True)
    if not claim(ticket_id, "status", "waiting", "sending"):
        raise TraderError("This order was already handled.")
    db.run("UPDATE tickets SET sent=? WHERE id=?", (db.now(), ticket_id))
    try:
        r = _change(a, "place_order", price=t["price"], qty=t["qty"], code=t["code"], trd_side=t["side"].upper(),
                 order_type="NORMAL" if t["type"] == "limit" else "MARKET", time_in_force="DAY", remark=tag(ticket_id))[0]
        db.run("UPDATE tickets SET status='sent', order_id=? WHERE id=?", (_own(r, tag(ticket_id)), ticket_id))
    except Unclear as e:
        db.run("UPDATE tickets SET status='unclear', message=? WHERE id=?", (str(e), ticket_id))
    except TraderError as e:
        db.run("UPDATE tickets SET status='failed', message=? WHERE id=?", (str(e), ticket_id))
    except Exception as e:
        log.exception("Sending ticket %s failed", ticket_id)
        db.run("UPDATE tickets SET status='unclear', message=? WHERE id=?", (f"Unexpected problem: {type(e).__name__}", ticket_id))
    try:
        follow(ticket(ticket_id))
    except TraderError as e:
        log.warning("Couldn't check ticket %s: %s", ticket_id, e)
    return ticket(ticket_id)


def _find(a: dict, order_id: str | None, tag: str) -> dict | None:
    for history in (False, True):
        for o in _orders(a, history):
            if (order_id and o["id"] == order_id) or o["remark"] == tag:
                return o
    return None


def find_stop(t: dict, a: dict) -> dict | None:
    return _find(a, t["stop_order_id"], _stop_tag(t))


def follow(t: dict, tell: bool = False) -> None:
    """Brings a ticket up to date with Moomoo, and places its stop loss once the shares are bought. `tell` when nobody is watching."""
    began = t["status"]
    if t["status"] == "sending" and db.now() - (t["sent"] or 0) > 60:  # the app closed in the middle of sending
        db.run("UPDATE tickets SET status='unclear', message='The app closed while sending this' WHERE id=? AND status='sending'", (t["id"],))
        t = ticket(t["id"])
    a = None
    if t["status"] in ("sent", "unclear"):
        a = _account(t["account"])
        o = _find(a, t["order_id"], tag(t["id"]))
        if o:
            done = "sent" if o["open"] else "filled" if o["filled"] else "failed" if o["state"] in ("FAILED", "SUBMIT_FAILED") else "cancelled"
            db.run("UPDATE tickets SET status=?, order_id=?, filled=?, fill_price=?, message=? WHERE id=?",
                   (done, o["id"], o["filled"], o["fill_price"], o["message"], t["id"]))
        elif t["status"] == "unclear" and db.now() - t["sent"] > 180:
            db.run("UPDATE tickets SET message=? WHERE id=?", ("Moomoo has no record of this order. Check the Moomoo app before trying again.", t["id"]))
        t = ticket(t["id"])
        if t["run_id"]:
            from . import runs
            runs.sent(t)
        if (t["run_id"] or t["plan_id"] or options.parse(t["symbol"])) and tell and t["status"] != began and t["status"] in ("filled", "failed", "cancelled"):
            _tell(t)
    if t["status"] == "filled" and t["stop_state"] == "waiting":
        place_stop(t, a or _account(t["account"]))
    elif t["stop_state"] in ("unclear", "sending"):
        o = _find(a or _account(t["account"]), None, _stop_tag(t))
        if o:
            db.run("UPDATE tickets SET stop_state='placed', stop_order_id=?, stop_message=NULL WHERE id=?", (o["id"], t["id"]))
        elif t["stop_state"] == "sending" and _busy.acquire(blocking=False):  # nobody is sending it now, so the app closed halfway
            _busy.release()
            db.run("UPDATE tickets SET stop_state='unclear', stop_message='Check the Moomoo app for a stop order' WHERE id=? AND stop_state='sending'", (t["id"],))
    elif t["status"] in ("cancelled", "failed") and t["stop_state"] == "waiting":
        db.run("UPDATE tickets SET stop_state=NULL WHERE id=?", (t["id"],))
    elif t["run_id"] and t["stop_state"] in ("placed", "releasing", "released") and _approving.acquire(blocking=False):
        try:
            from . import runs
            a = a or _account(t["account"])
            runs.follow_stop(ticket(t["id"]), a)
            t = ticket(t["id"])
            if t["stop_state"] == "waiting":
                place_stop(t, a)
        finally:
            _approving.release()


def _tell(t: dict) -> None:
    from . import alerts
    what = options.described(t["symbol"], t["filled"] or t["qty"])
    if t["status"] == "filled":
        alerts.tell(f"{'Bought' if t['side'] == 'buy' else 'Sold'} {what}", f"At {t['fill_price'] or t['price']:,.6g}. {t['label']}.", "order", t["symbol"])
    else:
        alerts.tell(f"Order to {t['side']} {what} {'was cancelled' if t['status'] == 'cancelled' else 'was not accepted'}", f"{t['message'] or 'Moomoo gave no reason.'} {t['label']}.", "order", t["symbol"])


_busy = threading.Lock()


def place_stop(t: dict, a: dict) -> None:
    with _busy:
        _place_stop(t, a)


def _place_stop(t: dict, a: dict) -> None:
    """The stop loss is part of the ticket the user approved. It sits at Moomoo, so it works with this app closed."""
    before, qty = t["stop_state"], t["filled"]
    if t["run_id"]:
        from . import runs
        qty = min(qty, runs.held(t["run_id"]))  # part of them may be sold by now
        if not qty:
            db.run("UPDATE tickets SET stop_state=NULL WHERE id=? AND stop_state=?", (t["id"], before))
            return
    if not claim(t["id"], "stop_state", before, "sending"):
        return
    try:
        if why := by_hand(t["symbol"], a["real"]):
            raise TraderError(why)
        try:
            _covered({**t, "qty": qty}, a)
        except TraderError as e:
            if isinstance(e, Unclear) or db.now() - (t["stop_tried"] or db.now()) < 120:  # new shares can take a moment to show up
                db.run("UPDATE tickets SET stop_state=?, stop_tried=COALESCE(stop_tried,?) WHERE id=?", (before, db.now(), t["id"]))
                return
            raise
        r = _change(a, "place_order", price=t["stop_loss"], aux_price=t["stop_loss"], qty=qty, code=t["code"], trd_side="SELL",
                 order_type="STOP", time_in_force="GTC", remark=_stop_tag(t))[0]
        change = ("placed", _own(r, _stop_tag(t)), None)
    except Unclear as e:
        change = ("unclear", None, str(e))
    except TraderError as e:
        change = ("failed", None, str(e))
    except Exception as e:
        log.exception("Stop loss for ticket %s failed", t["id"])
        change = ("unclear", None, f"Unexpected problem: {type(e).__name__}")
    db.run("UPDATE tickets SET stop_state=?, stop_order_id=?, stop_message=? WHERE id=?", (*change, t["id"]))
    if change[0] != "placed":  # the window may be closed, so say it where it will be seen
        from . import alerts
        alerts.tell(f"Check your stop loss for {t['symbol']}", f"{'It could not be placed at Moomoo' if change[0] == 'failed' else 'Moomoo did not confirm it'}. {change[2]}", "order", t["symbol"])


def retry_stop(ticket_id: int) -> dict:
    t = ticket(ticket_id)
    if t["stop_state"] != "failed" or t["status"] != "filled":
        raise TraderError("There is no failed stop loss to place again.")
    place_stop(t, _account(t["account"]))
    return ticket(ticket_id)


def cancel(account_id: str, order_id: str) -> dict:
    a = _account(account_id)
    _change(a, "modify_order", "CANCEL", order_id, 0, 0)
    return {"ok": True}


def open_buys(a: dict) -> list[dict]:
    """Buys that can still fill, except those that close a short position, as a stop loss would."""
    short = {p["code"] for p in positions(a) if p["side"] == "SHORT"}
    return [o for o in _orders(a) if o["open"] and o["side"] == "buy" and not o["short"] and o["code"] not in short]


def cancel_ticket(t: dict) -> bool:
    """Cancels an order this app sent, if any of it is still open."""
    a = _account(t["account"])
    o = _find(a, t["order_id"], tag(t["id"]))
    if o and o["open"]:
        cancel(a["id"], o["id"])
        return True
    if not o:
        raise TraderError("Moomoo has no record of it yet. Check the Moomoo app.")
    return False


def tick() -> None:
    if not config()["on"]:
        return
    due = db.rows("SELECT * FROM tickets WHERE status IN ('sending','sent','unclear') OR (status='filled' AND stop_state IN ('waiting','sending','unclear')) "
                  "OR (run_id IS NOT NULL AND stop_state IN ('placed','releasing','released')) "
                     "ORDER BY id DESC LIMIT 30")
    if not due:
        return
    try:
        accounts()
    except TraderError:
        return  # not connected right now
    with one_look():
        for t in due:
            if db.now() - t["created"] > 7 * 86400 and t["status"] != "filled":
                continue
            try:
                follow(t, tell=True)
            except TraderError as e:
                log.warning("Couldn't check ticket %s: %s", t["id"], e)
