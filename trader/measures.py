"""What the chart looked like around a trade: the trend and the last move when it was opened, how far the price went for and against it, and what
happened after it was closed. The app measures these from daily prices, so the AI that reviews trades judges numbers instead of guessing.
"""
import json
import logging

import pandas as pd

from . import db, indicators, market, options
from .errors import TraderError

log = logging.getLogger("trader.measures")
DAY = 86400
STRONG = 2.5  # a move over five days, in normal days' ranges
AFTER = 10  # bars looked at after the end
WITH, AGAINST = "With the trend", "Against the trend"
CHASED, FADED = "Chased a strong move", "Went in against a strong move"


def way(symbol: str, sign: int) -> tuple[str, int]:
    """The chart that matters, and whether the trade gains when it rises. A put gains when its share falls."""
    o = options.parse(symbol)
    return (o["underlying"], sign * (1 if o["kind"] == "call" else -1)) if o else (symbol, sign)


def at_entry(symbol: str, sign: int, price: float | None, at: float, frame: pd.DataFrame | None = None) -> dict:
    """Only uses days that were over when the trade was opened."""
    chart, up = way(symbol, sign)
    frame = market.candles(chart, "1d")[0] if frame is None else frame
    day = pd.Timestamp(at, unit="s", tz="UTC").tz_convert(frame.index.tz).date()
    past = frame[[d.date() < day for d in frame.index]]
    if len(past) < 20:
        return {}
    before, normal = float(past["close"].iloc[-1]), float(indicators.atr(past)["value"].iloc[-1])
    now = price if price and chart == symbol else before
    out = {"normal_day_percent": 100 * normal / before}
    if normal > 0:
        out["move_before"] = up * (now - float(past["close"].iloc[-5])) / normal
    if len(past) >= 50:
        out["trend"] = 100 * up * (now / float(past["close"].iloc[-50:].mean()) - 1)
    return out


def _measure(t: dict) -> tuple[dict, bool]:
    """Returns the measures, and whether they are final. What happened afterwards takes two weeks to know."""
    chart, up = way(t["symbol"], t["sign"])
    frame = market.candles(chart, "1d")[0]
    days = [d.date() for d in frame.index]
    on = lambda at: pd.Timestamp(at, unit="s", tz="UTC").tz_convert(frame.index.tz).date()  # noqa: E731
    first = next((i for i, d in enumerate(days) if d >= on(t["opened"])), None)
    if first is None:
        return {}, False
    # Past prices are adjusted for splits and dividends since, and the price the user paid isn't.
    bar, scale = frame.iloc[first], 1.0
    if chart == t["symbol"] and not bar["low"] * 0.97 <= t["first"] <= bar["high"] * 1.03:
        scale = t["first"] / float((bar["high"] + bar["low"]) / 2)
    out = at_entry(t["symbol"], t["sign"], t["first"] / scale, t["opened"], frame)
    last = max(i for i, d in enumerate(days) if d <= max(on(t["closed"]), days[first]))
    if chart != t["symbol"]:
        return out, True
    entry, left = t["entry"] / scale, t["exit"] / scale
    # On the first and last day nobody can tell from daily prices what came before the order, so only the days between count in full.
    held = [entry, left, *frame["high"].iloc[first + 1:last], *frame["low"].iloc[first + 1:last]] + ([float(bar["close"])] if last > first else [])
    gains = [100 * up * (p / entry - 1) for p in held]
    out["best_percent"], out["worst_percent"] = max(gains), min(gains)
    later = frame["close"].iloc[last + 1:last + 1 + AFTER]
    if len(later) == AFTER:
        out["after_percent"] = 100 * up * (float(later.iloc[-1]) / left - 1)
    return out, len(later) == AFTER


def _mark(t: dict) -> str:
    """Changes when an older file adds orders to the trade."""
    return f"{t['opened']:.0f}|{t['closed']:.0f}|{t['qty']:.6g}|{t['entry']:.6g}|{t['exit']:.6g}"


def attach(trades: list[dict]) -> None:
    """Adds the measures that are already known. Looking up prices here would hold up the page."""
    known = {r["key"]: r for r in db.rows("SELECT * FROM journal_measures")}
    for t in trades:
        r = known.get(t["key"])
        t["measured"] = json.loads(r["data"]) if r and r["mark"] == _mark(t) else {}


def fill(trades: list[dict], most: int = 40) -> int:
    """Measures trades that weren't yet, newest first. Returns how many it looked at."""
    known, looked = {r["key"]: r for r in db.rows("SELECT * FROM journal_measures")}, 0
    for t in sorted(trades, key=lambda t: -t["closed"]):
        r = known.get(t["key"])
        if r and r["mark"] == _mark(t) and (r["final"] or db.now() - r["made"] < DAY):
            continue
        if looked >= most:
            break
        looked += 1
        try:
            data, final = _measure(t)
        except TraderError as e:
            log.info("Couldn't measure %s: %s", t["symbol"], e)
            data, final = {}, False
        data = {k: round(float(v), 2) for k, v in data.items()}
        db.run("INSERT OR REPLACE INTO journal_measures VALUES(?,?,?,?,?)", (t["key"], _mark(t), json.dumps(data), int(final), db.now()))
    return looked


def names(measured: dict) -> list[str]:
    """How a trade was entered, in words that trades can be compared by."""
    out = []
    if "trend" in measured:
        out.append(WITH if measured["trend"] >= 0 else AGAINST)
    move = measured.get("move_before", 0)
    if abs(move) >= STRONG:
        out.append(CHASED if move > 0 else FADED)
    return out
