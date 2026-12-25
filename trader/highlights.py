"""The stories a news review picked out, and what a price did since a story came out."""
import json
from dataclasses import dataclass

import pandas as pd

from . import db, indicators, market
from .errors import TraderError

KEEP = 30 * 86400
QUARTER = pd.Timedelta(minutes=15)


def add(review: float, title: str, why: str, symbols: list[str], strength: int, evidence: list[dict]) -> int:
    return db.run("INSERT INTO highlights(review,title,why,symbols,strength,evidence) VALUES(?,?,?,?,?,?)",
                  (review, title, why, json.dumps(symbols), strength, json.dumps(evidence)))


def settle(highlight_id: int, state: str, detail: str | None = None, idea_id: int | None = None) -> None:
    """state is listed, studying, idea, note, passed, limit or problem."""
    db.run("UPDATE highlights SET state=?, detail=?, idea_id=? WHERE id=?", (state, detail, idea_id, highlight_id))


def listing(limit: int = 60) -> list[dict]:
    found = db.rows("SELECT h.*, i.id AS kept FROM highlights h LEFT JOIN ideas i ON i.id=h.idea_id ORDER BY h.review DESC, h.strength DESC, h.id LIMIT ?", (limit,))
    return [{**{k: r[k] for k in ("id", "review", "title", "why", "strength", "state", "detail")}, "idea_id": r["kept"],
             "symbols": json.loads(r["symbols"]), "evidence": json.loads(r["evidence"])} for r in found]


def recent(hours: float = 72) -> list[str]:
    return [r["title"] for r in db.rows("SELECT title FROM highlights WHERE review>? ORDER BY review DESC LIMIT 40", (db.now() - hours * 3600,))]


def tidy() -> None:
    db.run("DELETE FROM highlights WHERE review<?", (db.now() - KEEP,))


# ---- Has the price already moved? ----

@dataclass
class Since:
    """A price against the last one from before a story came out."""
    symbol: str
    before: float
    now: float
    normal: float  # an ordinary day's range, in percent
    traded: bool  # whether there were any trades after the story

    @property
    def change(self) -> float:
        return 100 * (self.now / self.before - 1)

    def describe(self) -> str:
        if not self.traded:
            return "No trading since the news yet, so the price may jump when the market opens."
        return f"{'Up' if self.change > 0 else 'Down'} {abs(self.change):.1f}% since the news. A normal day's range is {self.normal:.1f}%."


def since(symbol: str, published: float) -> Since:
    symbol, at = market.clean_symbol(symbol), pd.Timestamp(published, unit="s", tz="UTC")
    daily, info = market.candles(symbol, "1d")
    normal = float(indicators.compute(daily, "atr", {"length": 14})["value"].iloc[-1]) / float(daily["close"].iloc[-1]) * 100
    if normal != normal:
        raise TraderError(f"There isn't enough price history for {symbol}.")
    try:
        frame, _ = market.candles(symbol, "15m")
        before = frame[frame.index + QUARTER <= at]
    except TraderError:
        frame = before = daily.iloc[:0]
    if before.empty:  # rarely traded, so go by the close of the day before
        frame = daily
        before = daily[daily.index.date < at.tz_convert(info.timezone).date()]
    if before.empty:
        raise TraderError(f"There is no price for {symbol} from before the news.")
    last = frame.index[-1]
    if db.now() - last.timestamp() > 6 * 86400:
        raise TraderError(f"{symbol} hasn't traded since {last:%d %b}.")
    return Since(symbol, float(before["close"].iloc[-1]), float(frame["close"].iloc[-1]), normal, len(before) < len(frame))


def check_not_moved(s: Since, direction: str, target: float) -> None:
    """Refuses an idea when much of the move it hopes for has happened already."""
    sign = 1 if direction == "long" else -1
    moved, hoped = sign * (s.now - s.before), sign * (target - s.before)
    if moved <= 0:
        return
    said = f"{s.symbol} already went from {s.before:g} to {s.now:g} since the news"
    if hoped <= 0 or moved >= hoped / 2:
        raise TraderError(f"{said}, which is half or more of the way to the target. This is priced in, so it can't be an idea. Save a note or pass.")
    if abs(s.change) >= 1.5 * s.normal:
        raise TraderError(f"{said}, far more than the {s.normal:.1f}% of a normal day. This is priced in, so it can't be an idea. Save a note or pass.")
