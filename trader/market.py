"""Market data.

Each source implements `Provider`. Yahoo is the free default; DEMO: symbols are generated and
never mixed with real ones. A real-time feed (Moomoo, for example) is added by writing another
Provider and returning it from `provider_for`.
"""
import logging
import math
import threading
import time
from dataclasses import asdict, dataclass
from typing import Protocol

import numpy as np
import pandas as pd

from .errors import TraderError

# yfinance logs every hiccup itself, often misleadingly; the app shows its own message instead.
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

INTERVALS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "1d": 86400, "1wk": 604800}
FRACTION, LEAST = 0.0001, 5.0  # Moomoo's smallest part of a US share, and the smallest order for one in US dollars
COLUMNS = ["open", "high", "low", "close", "volume"]


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    currency: str
    timezone: str
    kind: str  # stock, etf, crypto, forex, index, other
    source: str
    delay_note: str

    @property
    def lot(self) -> float:
        """Smallest tradable quantity."""
        if self.kind in ("crypto", "forex"):
            return 0.0001
        return 100 if self.symbol.endswith((".KL", ".SI")) else 1

    @property
    def fractional(self) -> bool:
        """US shares and funds, which can be bought in parts in simulation. Trader's orders at Moomoo are always for whole ones. Yahoo marks other exchanges with a dot."""
        return self.kind in ("stock", "etf") and self.currency == "USD" and "." not in self.symbol

    def sizes(self, buying: bool = True) -> tuple[float, float]:
        """In simulation: the smallest step in quantity, and the least an order for part of a share may be worth. Brokers don't sell parts of a share short."""
        return (FRACTION, LEAST) if self.fractional and buying else (self.lot, 0.0)

    def as_dict(self) -> dict:
        return {**asdict(self), "lot": self.lot, "fractional": self.fractional}


def whole(qty: float) -> bool:
    return abs(qty - round(qty)) < 1e-9


def round_down(amount: float, price: float, lot: float, least: float = 0.0) -> float:
    """The largest quantity that can be ordered. Below the least value of an order, only whole shares are left."""
    qty = max(0.0, round(math.floor(amount / lot + 1e-9) * lot, 8))
    return qty if whole(qty) or qty * price >= least else float(math.floor(qty))


class Provider(Protocol):
    def candles(self, symbol: str, interval: str) -> tuple[pd.DataFrame, Instrument]:
        """All available bars, oldest first, indexed by tz-aware bar start in exchange time."""

    def search(self, query: str) -> list[dict]: ...


class YahooProvider:
    # The longest history Yahoo serves for each bar size.
    PERIOD = {"1m": "5d", "5m": "60d", "15m": "60d", "30m": "60d", "1h": "730d", "1d": "max", "1wk": "max"}
    KINDS = {"EQUITY": "stock", "ETF": "etf", "CRYPTOCURRENCY": "crypto", "CURRENCY": "forex", "INDEX": "index"}

    def candles(self, symbol, interval):
        import yfinance as yf

        ticker = yf.Ticker(symbol)
        try:
            raw = ticker.history(period=self.PERIOD[interval], interval=interval, auto_adjust=True, timeout=20)
            meta = ticker.history_metadata or {}
        except Exception as e:
            raise TraderError(f"Yahoo Finance didn't return data for {symbol}: {e}") from e
        if raw is None or raw.empty:
            raise TraderError(
                f"No {interval} data for {symbol}. Check the symbol (Bursa stocks end in .KL, Hong Kong in .HK) "
                "and your internet connection.")
        frame = raw.rename(columns=str.lower)[COLUMNS]
        frame = frame.dropna(subset=["open", "high", "low", "close"]).astype(float)
        frame = frame[~frame.index.duplicated(keep="last")].sort_index()
        # Yahoo sometimes sends a high or low that the open or close lies outside of.
        frame["high"], frame["low"] = frame[["open", "high", "close"]].max(axis=1), frame[["open", "low", "close"]].min(axis=1)
        tz = meta.get("exchangeTimezoneName") or str(frame.index.tz or "UTC")
        frame.index = frame.index.tz_localize(tz) if frame.index.tz is None else frame.index.tz_convert(tz)
        return frame, Instrument(
            symbol=symbol,
            name=meta.get("longName") or meta.get("shortName") or symbol,
            currency=meta.get("currency") or "USD",
            timezone=tz,
            kind=self.KINDS.get(meta.get("instrumentType"), "other"),
            source="Yahoo Finance",
            delay_note="Free data. US prices are usually near real time; other exchanges can lag 15 minutes or more.",
        )

    def unadjusted(self, symbol):
        import yfinance as yf

        try:
            raw = yf.Ticker(symbol).history(period="max", interval="1d", auto_adjust=False, actions=True, timeout=20)
        except Exception as e:
            raise TraderError(f"Yahoo Finance didn't return data for {symbol}: {e}") from e
        if raw is None or raw.empty:
            raise TraderError(f"No daily prices for {symbol}.")
        return raw.rename(columns={"Close": "close", "Stock Splits": "split"})[["close", "split"]].dropna()

    def search(self, query):
        import yfinance as yf

        try:
            quotes = yf.Search(query, max_results=10, news_count=0, lists_count=0, timeout=10).quotes
        except Exception as e:
            raise TraderError(f"Symbol search failed: {e}") from e
        return [{"symbol": q["symbol"], "name": q.get("longname") or q.get("shortname") or q["symbol"],
                 "exchange": q.get("exchDisp") or q.get("exchange") or "",
                 "kind": self.KINDS.get(q.get("quoteType"), "other")}
                for q in quotes if q.get("symbol")]


class DemoProvider:
    """Made-up prices that trade around the clock, computed from the clock so they never disagree."""

    SYMBOLS = {
        "DEMO:TREND": ("Demo, steady trend", 11, 0.18, 0.7),
        "DEMO:CHOP": ("Demo, sideways", 23, 0.0, 0.8),
        "DEMO:WILD": ("Demo, very volatile", 37, 0.05, 2.0),
    }
    BARS = {"1m": 3000, "5m": 6000, "15m": 5000, "30m": 5000, "1h": 8000, "1d": 2500, "1wk": 400}
    START = pd.Timestamp("2018-01-01", tz="UTC").timestamp()
    DAY = 86400.0
    PERIODS = [d * 86400.0 for d in (300, 90, 30, 10, 3, 1, 0.3, 0.1, 0.03, 0.01, 0.003)]

    @staticmethod
    def _lattice(index: np.ndarray, seed: int) -> np.ndarray:
        x = index.astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15) + np.uint64(seed * 0x1234567)
        x = (x ^ (x >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        x = (x ^ (x >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        x = x ^ (x >> np.uint64(31))
        return x.astype(np.float64) / 2**64 * 2 - 1

    def _price(self, t: np.ndarray, seed: int, drift: float, vol: float) -> np.ndarray:
        log = drift * (t - self.START) / (365 * self.DAY)
        for i, period in enumerate(self.PERIODS):
            pos = (t - self.START) / period
            base = np.floor(pos)
            f = pos - base
            f = f * f * (3 - 2 * f)
            a, b = self._lattice(base, seed + i * 101), self._lattice(base + 1, seed + i * 101)
            log = log + (a + (b - a) * f) * vol * 0.014 * np.sqrt(period / self.DAY)
        return 100 * np.exp(log)

    def candles(self, symbol, interval):
        if symbol not in self.SYMBOLS:
            raise TraderError(f"{symbol} isn't a demo symbol. Try {', '.join(self.SYMBOLS)}.")
        name, seed, drift, vol = self.SYMBOLS[symbol]
        step, now = INTERVALS[interval], time.time()
        # Yahoo-style weekly bars start on a Monday; the epoch was a Thursday.
        shift = 4 * 86400 if interval == "1wk" else 0
        last = (int(now) - shift) // step * step + shift
        starts = np.arange(last - step * (self.BARS[interval] - 1), last + 1, step, dtype=np.float64)
        starts = starts[starts >= self.START]
        samples = np.minimum(starts[:, None] + np.linspace(0, step, 13)[None, :], now)
        p = self._price(samples, seed, drift, vol)
        volume = 1e5 * (1.5 + self._lattice(starts // step, seed + 7)) * (step / self.DAY) ** 0.5
        frame = pd.DataFrame({"open": p[:, 0], "high": p.max(1), "low": p.min(1), "close": p[:, -1],
                              "volume": np.round(volume)},
                             index=pd.to_datetime(starts, unit="s", utc=True))
        return frame, Instrument(symbol, name, "USD", "UTC", "crypto", "Demo",
                                 "Made-up prices for trying the app. Not a real market.")

    def search(self, query):
        q = query.upper()
        return [{"symbol": s, "name": v[0], "exchange": "Demo", "kind": "demo"}
                for s, v in self.SYMBOLS.items() if q in s or q in v[0].upper()]


_yahoo, _demo = YahooProvider(), DemoProvider()
_cache: dict[tuple[str, str], tuple[float, tuple[pd.DataFrame, Instrument]]] = {}
_locks: dict[tuple[str, str], threading.Lock] = {}
_guard = threading.Lock()


def demo_price(symbol: str, at: float) -> float:
    _, seed, drift, vol = _demo.SYMBOLS[symbol]
    return float(_demo._price(np.array([at]), seed, drift, vol)[0])


def provider_for(symbol: str) -> Provider:
    return _demo if symbol.startswith("DEMO:") else _yahoo


def clean_symbol(symbol: str) -> str:
    symbol = symbol.strip().upper()
    if not symbol or len(symbol) > 30 or any(ch.isspace() for ch in symbol):
        raise TraderError("Enter a symbol such as AAPL, 1155.KL or BTC-USD.")
    return symbol


def candles(symbol: str, interval: str) -> tuple[pd.DataFrame, Instrument]:
    symbol = clean_symbol(symbol)
    if interval not in INTERVALS:
        raise TraderError(f"Unknown interval {interval}. Use one of {', '.join(INTERVALS)}.")
    key, ttl = (symbol, interval), 15 if interval == "1m" else 45 if INTERVALS[interval] < 86400 else 120
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:  # one download at a time per series
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        result = provider_for(symbol).candles(symbol, interval)
        _cache[key] = (time.time(), result)
        return result


_raw: dict[str, tuple[float, pd.DataFrame]] = {}


def unadjusted(symbol: str) -> pd.DataFrame:
    """Daily closing prices adjusted for splits but not for dividends, and the splits. For working out what a company was valued at."""
    symbol = clean_symbol(symbol)
    hit = _raw.get(symbol)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    frame = _yahoo.unadjusted(symbol)
    if len(_raw) > 100:
        _raw.clear()
    _raw[symbol] = (time.time(), frame)
    return frame


def closed_bars(frame: pd.DataFrame, interval: str, at: float | None = None) -> pd.DataFrame:
    """Drop the bar that is still forming."""
    if frame.empty:
        return frame
    at_ts = pd.Timestamp(time.time() if at is None else at, unit="s", tz="UTC").tz_convert(frame.index.tz)
    if interval == "1d":
        return frame[frame.index.normalize() < at_ts.normalize()]
    return frame[frame.index + pd.Timedelta(seconds=INTERVALS[interval]) <= at_ts]


def close_before(symbol: str, at: float) -> float:
    """The last daily close before a moment, or the first one known."""
    days, day = candles(symbol, "1d")[0], pd.Timestamp(at, unit="s").date()
    before = days[[d.date() < day for d in days.index]]
    return float((before if len(before) else days)["close"].iloc[-1 if len(before) else 0])


def search(query: str) -> list[dict]:
    query = query.strip()
    if not query:
        return []
    demo = _demo.search(query)
    try:
        return demo + _yahoo.search(query)
    except TraderError:
        if demo:
            return demo
        raise


def chart_times(index: pd.DatetimeIndex) -> np.ndarray:
    """Seconds that read as exchange wall-clock time when the chart formats them as UTC."""
    return index.tz_localize(None).as_unit("s").astype("int64").to_numpy()


def slice_period(frame: pd.DataFrame, start: str | None, end: str | None) -> pd.DataFrame:
    try:
        if start:
            frame = frame[frame.index >= pd.Timestamp(start, tz=frame.index.tz)]
        if end:
            frame = frame[frame.index < pd.Timestamp(end, tz=frame.index.tz) + pd.Timedelta(days=1)]
    except ValueError as e:
        raise TraderError("Dates must look like 2024-01-31.") from e
    return frame
