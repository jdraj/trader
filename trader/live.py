"""Prices as they change. Yahoo streams most markets for free, usually about a second behind for US shares, indices, currencies and coins.
Where the user's Moomoo login includes live prices, those are used instead.

Nothing is followed forever: a page or an alert says which symbols it needs, and says so again while it still does.
"""
import base64
import json
import logging
import threading
import time
from dataclasses import dataclass

import pandas as pd

from . import broker, market
from .errors import TraderError

log = logging.getLogger("trader.live")
URL = "wss://streamer.finance.yahoo.com/?version=2"
KEEP = 60  # seconds a symbol is followed after someone last asked for it
MOST = 250
EVERY = 2  # seconds between looks at Moomoo's prices. Moomoo allows 60 a half minute, over all markets.
CHECK = {"US": "US.AAPL", "HK": "HK.00700", "SG": "SG.D05", "MY": "MY.1155"}  # tells "no right to this market" from "no such share"
ZONES = {"US": "America/New_York", "HK": "Asia/Hong_Kong", "SG": "Asia/Singapore", "MY": "Asia/Kuala_Lumpur"}


@dataclass
class Tick:
    price: float
    change_percent: float | None
    time: float | None  # of the trade. Missing when it isn't known, such as the first look at a closed market
    received: float
    source: str
    late: bool = False  # arrives well after the trade, as free prices of some exchanges do
    volume: float | None = None


_lock = threading.Lock()
_wanted: dict[str, float] = {}
_ticks: dict[str, Tick] = {}
_spans: dict[str, list[float]] = {}  # lowest and highest since an alert last looked
_up = {"Yahoo": False, "Moomoo": False}


def want(symbols) -> None:
    until = time.time() + KEEP
    with _lock:
        for s in symbols:
            if not s.startswith("DEMO:") and (s in _wanted or len(_wanted) < MOST):
                _wanted[s] = until


def wanted() -> set[str]:
    now = time.time()
    with _lock:
        for s in [s for s, until in _wanted.items() if until < now]:
            del _wanted[s]
            _ticks.pop(s, None)
            _spans.pop(s, None)
        return set(_wanted)


def _put(symbol: str, tick: Tick) -> None:
    with _lock:
        if symbol not in _wanted:
            return
        old = _ticks.get(symbol)
        if old and old.source == "Moomoo" and tick.source != "Moomoo" and _up["Moomoo"] and tick.received - old.received < 15:
            return
        if old and old.source == tick.source and old.time and tick.time and tick.time < old.time:
            return
        _ticks[symbol] = tick
        span = _spans.setdefault(symbol, [tick.price, tick.price])
        span[0], span[1] = min(span[0], tick.price), max(span[1], tick.price)


def _demo(symbol: str) -> Tick:
    frame, _ = market.candles(symbol, "1d")
    now = time.time()
    price = market.demo_price(symbol, now)
    today = pd.Timestamp(now, unit="s", tz="UTC").normalize()
    before = float(frame["close"][frame.index < today].iloc[-1])
    return Tick(price, 100 * (price / before - 1), now, now, "Demo")


def tick(symbol: str) -> Tick | None:
    """The newest price, unless the connection it came from has gone quiet."""
    if symbol.startswith("DEMO:"):
        try:
            return _demo(symbol)
        except TraderError:
            return None
    with _lock:
        t = _ticks.get(symbol)
        return t if t and (_up[t.source] or time.time() - t.received < 60) else None


def span(symbol: str) -> tuple[float, float] | None:
    """Lowest and highest price since the last call, so that a short spike between two looks isn't missed."""
    if symbol.startswith("DEMO:"):
        t = tick(symbol)
        return (t.price, t.price) if t else None
    t = tick(symbol)
    with _lock:
        s = _spans.pop(symbol, None)
    return (min(s[0], t.price), max(s[1], t.price)) if s and t else (t.price, t.price) if t else None


def fresh(symbol: str, seconds: float = 60) -> float | None:
    """A price from a trade within the last minute, for filling simulated orders. Never a late one."""
    t = None if symbol.startswith("DEMO:") else tick(symbol)
    return t.price if t and t.time and not t.late and time.time() - t.time < seconds else None


def snapshot(symbols: list[str]) -> dict:
    want(symbols)
    out = {}
    for s in symbols:
        if t := tick(s):
            out[s] = {"price": t.price, "change_percent": t.change_percent, "time": t.time, "source": t.source, "late": t.late}
    return out


# ---- Yahoo ----

def read_yahoo(message: str | bytes, now: float) -> tuple[str, Tick] | None:
    from yfinance.pricing_pb2 import PricingData

    p = PricingData()
    p.ParseFromString(base64.b64decode(json.loads(message).get("message", "")))
    if not p.id or not p.price > 0 or p.market_hours != 1:  # 1 is the normal session. Charts here leave out trades before and after it.
        return None
    at = min(p.time / 1000, now) if p.time else None
    return p.id, Tick(float(f"{p.price:.7g}"), round(p.change_percent, 4), at, now, "Yahoo", bool(at and now - at > 120), float(p.day_volume) or None)


def _yahoo(stop: threading.Event) -> None:
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import connect

    wait = 3
    while not stop.is_set():
        if not wanted():
            stop.wait(1)
            continue
        try:
            with connect(URL, open_timeout=15, close_timeout=2) as ws:
                _up["Yahoo"], wait, sent, asked = True, 3, set(), 0.0
                while not stop.is_set():
                    now, need = time.time(), wanted()
                    if gone := sent - need:
                        ws.send(json.dumps({"unsubscribe": sorted(gone)}))
                    if need and (need - sent or now - asked > 15):  # it forgets those who don't ask again
                        ws.send(json.dumps({"subscribe": sorted(need)}))
                        asked = now
                    sent = need
                    try:
                        message = ws.recv(timeout=1)
                    except TimeoutError:
                        continue
                    try:
                        found = read_yahoo(message, time.time())
                    except Exception:
                        log.debug("Unreadable price", exc_info=True)
                        continue
                    if found:
                        _put(*found)
        except (OSError, TimeoutError, ConnectionClosed) as e:
            log.info("Live prices from Yahoo stopped: %s", e)
        except Exception:
            log.exception("Live prices from Yahoo failed")
        _up["Yahoo"] = False
        stop.wait(wait)
        wait = min(wait * 2, 60)


# ---- Moomoo ----

_no_right: dict[str, float] = {}  # market: when to try again
_unknown: dict[str, float] = {}  # code: when to try again


def _look(place: str, codes: list[str]) -> list[dict]:
    """Prices for these codes. One bad code makes Moomoo refuse the whole list, so the list is halved until it's found."""
    try:
        return broker.snapshot(codes)
    except broker.Unclear:
        raise
    except TraderError:
        pass
    if codes != [CHECK[place]]:
        try:
            broker.snapshot([CHECK[place]])
        except broker.Unclear:
            raise
        except TraderError:
            _no_right[place] = time.time() + 600
            return []
        if len(codes) == 1:
            _unknown[codes[0]] = time.time() + 3600
            return []
        half = len(codes) // 2
        return _look(place, codes[:half]) + ([] if place in _no_right else _look(place, codes[half:]))
    _no_right[place] = time.time() + 600
    return []


def moomoo_once() -> int:
    """One look at every wanted share that Moomoo covers. Returns how many prices came back."""
    now, groups = time.time(), {}
    for held in (_no_right, _unknown):
        for k in [k for k, until in held.items() if until < now]:
            del held[k]
    for s in wanted():
        try:
            code = broker.code_for(s)
        except TraderError:
            continue
        place = code.split(".")[0]
        if place not in _no_right and code not in _unknown:
            groups.setdefault(place, []).append(code)
    count = 0
    for place, codes in groups.items():
        size = 20 if place == "HK" else 200  # Moomoo's limit for its free Hong Kong prices
        for i in range(0, len(codes), size):
            for r in _look(place, codes[i:i + size]) if place not in _no_right else []:
                price, before, volume = (broker.number(r[k]) for k in ("last_price", "prev_close_price", "volume"))
                if not price or r.get("suspension") is True:
                    continue
                symbol, at = broker.symbol_for(r["code"]), None
                with _lock:
                    old = _ticks.get(symbol)
                if old and old.source == "Moomoo":
                    # Moomoo's time also moves with trades outside the normal session, which don't change this price.
                    at = pd.Timestamp(r["update_time"], tz=ZONES[place]).timestamp() if (price, volume) != (old.price, old.volume) else old.time
                now = time.time()
                _put(symbol, Tick(price, 100 * (price / before - 1) if before else None, min(at, now) if at else None, now, "Moomoo", False, volume))
                count += 1
    return count


def _moomoo(stop: threading.Event) -> None:
    while not stop.is_set():
        wait = EVERY
        if not broker.config()["on"]:
            _up["Moomoo"] = False
        elif wanted():
            try:
                broker.connect_quotes()
                _up["Moomoo"] = moomoo_once() > 0
            except TraderError:  # OpenD is closed or slow
                _up["Moomoo"], wait = False, 20
            except Exception:
                log.exception("Live prices from Moomoo failed")
                _up["Moomoo"], wait = False, 20
        stop.wait(wait)


def status() -> dict:
    return {"yahoo": _up["Yahoo"], "moomoo": _up["Moomoo"], "markets": sorted({broker.code_for(s).split(".")[0] for s, t in list(_ticks.items()) if t.source == "Moomoo"}) if _up["Moomoo"] else []}


class Feed:
    def __init__(self):
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=f, args=(self._stop,), name=f.__name__, daemon=True) for f in (_yahoo, _moomoo)]

    def start(self):
        for t in self._threads:
            t.start()

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=3)
