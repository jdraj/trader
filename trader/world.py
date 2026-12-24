"""The markets page: indices, futures, commodities, currencies, bonds and coins, fetched together so the page costs one request."""
import logging
import threading
import time

from . import company
from .errors import TraderError

log = logging.getLogger("trader.world")
# group: [(symbol, name, latitude and longitude on the map)]
GROUPS = {
    "World indices": [("^GSPC", "S&P 500", (40, -74)), ("^IXIC", "Nasdaq", (37.5, -122)), ("^DJI", "Dow Jones", (41.9, -87.6)), ("^KLSE", "KLCI, Malaysia", (3.1, 101.7)),
                      ("^HSI", "Hang Seng", (22.3, 114.2)), ("^STI", "Straits Times", (1.3, 103.8)), ("^N225", "Nikkei 225", (35.7, 139.7)), ("000001.SS", "Shanghai", (31.2, 121.5)),
                      ("^TWII", "Taiwan", (25, 121.5)), ("^KS11", "Korea", (37.5, 127)), ("^BSESN", "Sensex, India", (19, 72.8)), ("^AXJO", "ASX 200", (-33.9, 151.2)),
                      ("^FTSE", "FTSE 100", (51.5, -0.1)), ("^GDAXI", "DAX", (50.1, 8.7)), ("^FCHI", "CAC 40", (48.9, 2.4)), ("^GSPTSE", "TSX, Canada", (43.7, -79.4)), ("^BVSP", "Bovespa, Brazil", (-23.5, -46.6))],
    "Index futures": [("ES=F", "S&P 500 futures", None), ("NQ=F", "Nasdaq 100 futures", None), ("YM=F", "Dow Jones futures", None)],
    "Commodities": [("GC=F", "Gold", None), ("CL=F", "US crude oil", None), ("CPO=F", "Palm oil", None)],
    "Currencies": [("MYR=X", "US dollar in ringgit", None), ("SGDMYR=X", "Singapore dollar in ringgit", None), ("DX-Y.NYB", "US dollar index", None)],
    "US bond yields": [("^FVX", "5 years", None), ("^TNX", "10 years", None), ("^TYX", "30 years", None)],
    "Crypto": [("BTC-USD", "Bitcoin", None), ("ETH-USD", "Ethereum", None), ("SOL-USD", "Solana", None)],
}
EVERY = 60
_lock = threading.Lock()
_last: dict = {}


def _fetch() -> dict:
    import yfinance as yf

    symbols = [s for items in GROUPS.values() for s, _, _ in items]
    raw = yf.download(symbols, period="3mo", interval="1d", auto_adjust=True, group_by="ticker", progress=False, threads=8, timeout=20)
    out = {}
    for s in symbols:
        if raw is None or s not in raw.columns.get_level_values(0):
            continue
        closes = raw[s]["Close"].dropna()
        if len(closes) > 1:
            last, before = float(closes.iloc[-1]), float(closes.iloc[-2])
            out[s] = {"price": last, "change": last - before, "change_percent": 100 * (last / before - 1), "day": closes.index[-1].date().isoformat(), "spark": [company._num(float(f"{v:.6g}")) for v in closes]}
    return out


def overview() -> dict:
    """Prices no older than a minute. If Yahoo doesn't answer, the last ones with their time."""
    with _lock:
        if not _last or time.time() - _last["tried"] > EVERY:
            try:
                found = _fetch()
            except Exception:
                log.warning("Market overview failed", exc_info=True)
                found = {}
            if found:
                _last.update(quotes=_last.get("quotes", {}) | found, updated=time.time())
            elif not _last.get("quotes"):
                raise TraderError("Yahoo Finance didn't return market prices. Check your internet connection.")
            _last["tried"] = time.time()
        quotes, updated = _last["quotes"], _last["updated"]
    return {"updated": updated, "groups": [{"name": g, "items": [{"symbol": s, "name": n, "at": at, **quotes[s]} for s, n, at in items if s in quotes]} for g, items in GROUPS.items()]}
