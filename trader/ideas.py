"""Trade ideas, and an honest record of how they turned out."""
import json

from . import db, market, notes
from .errors import TraderError

BENCHMARK = "SPY"


def save(symbol: str, direction: str, title: str, thesis: str, risk: str, horizon: str, strength: str,
         stop: float, target: float, news_ids: list[int], other_evidence: list[str], origin: str = "chat", since_news: str | None = None) -> dict:
    """origin is chat, or news for ideas from the news review. since_news says what the price did after the story."""
    symbol = market.clean_symbol(symbol)
    if symbol.startswith("DEMO:"):
        raise TraderError("Demo prices are made up, so they can't have ideas.")
    frame, info = market.candles(symbol, "1d")
    price, sign = float(frame["close"].iloc[-1]), 1 if direction == "long" else -1
    if not sign * (price - stop) > 0 or not sign * (target - price) > 0 or min(stop, target) <= 0:
        raise TraderError(f"The price is {price:g}. For a {direction} idea the stop must be {'below' if sign > 0 else 'above'} it "
                          f"and the target {'above' if sign > 0 else 'below'} it.")
    evidence = notes.cite(news_ids, other_evidence)
    if db.row("SELECT 1 FROM ideas WHERE symbol=? AND direction=? AND stop=? AND target=? AND created>?",
              (symbol, direction, stop, target, db.now() - 86400)):
        raise TraderError("That idea is already saved.")
    check = frame.iloc[:-1] if len(frame) > 1 else frame  # a finished bar, used later to notice share splits
    try:
        base = float(market.candles(BENCHMARK, "1d")[0]["close"].iloc[-1])
    except TraderError:
        base = None
    new = db.run("INSERT INTO ideas(symbol,name,currency,direction,title,thesis,risk,horizon,strength,price,stop,target,benchmark,evidence,"
                 "created,last_bar,check_bar,check_close,origin,since_news) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (symbol, info.name, info.currency, direction, title, thesis, risk, horizon, strength, price, stop, target, base,
                  json.dumps(evidence), db.now(), f"{frame.index[-1]:%Y-%m-%d}", f"{check.index[-1]:%Y-%m-%d}", float(check["close"].iloc[-1]), origin, since_news))
    return get(new)


def _track(idea: dict) -> dict:
    """Follows the idea bar by bar from the day after it was made. If a day touches both levels, the stop counts."""
    sign = 1 if idea["direction"] == "long" else -1
    out = {"status": "open", "last": None, "result": None, "ended": None, "market": None}
    try:
        frame, _ = market.candles(idea["symbol"], "1d")
    except TraderError as e:
        return {**out, "error": str(e)}
    days = frame.index.strftime("%Y-%m-%d")
    then = frame["close"][days == idea["check_bar"]]
    split = float(then.iloc[-1]) / idea["check_close"] if len(then) else 1
    if 0.8 < split < 1.25:  # small differences are dividends
        split = 1
    price, stop, target = (idea[k] * split for k in ("price", "stop", "target"))
    out.update(price=price, stop=stop, target=target)
    last, ended = float(frame["close"].iloc[-1]), None
    for day, bar in frame[days > idea["last_bar"]].iterrows():
        stopped = bar["low"] <= stop if sign > 0 else bar["high"] >= stop
        reached = bar["high"] >= target if sign > 0 else bar["low"] <= target
        if stopped or reached:
            level = stop if stopped else target
            # A gap past the level fills at the open, for better or worse.
            past = sign * (bar["open"] - level) < 0 if stopped else sign * (bar["open"] - level) > 0
            last, ended = float(bar["open"] if past else level), day
            out["status"] = "stopped" if stopped else "target"
            break
    out.update(last=last, result=100 * sign * (last / price - 1), ended=ended.strftime("%Y-%m-%d") if ended is not None else None)
    if idea["benchmark"]:
        try:
            base = market.candles(BENCHMARK, "1d")[0]["close"]
            if ended is not None:
                base = base[base.index.strftime("%Y-%m-%d") <= out["ended"]]
            out["market"] = 100 * (float(base.iloc[-1]) / idea["benchmark"] - 1)
        except (TraderError, IndexError):
            pass
    return out


def get(idea_id: int) -> dict:
    r = db.row("SELECT * FROM ideas WHERE id=?", (idea_id,))
    if not r:
        raise TraderError("That idea doesn't exist.")
    return {**r, "evidence": json.loads(r["evidence"]), **_track(r)}


def listing() -> dict:
    found = [{**r, "evidence": json.loads(r["evidence"]), **_track(r)}
             for r in db.rows("SELECT * FROM ideas ORDER BY created DESC LIMIT 100")]
    return {"ideas": found, "record": _record(found), "news_record": _record([i for i in found if i["origin"] == "news"])}


def _record(found: list[dict]) -> dict:
    known = [i for i in found if i["result"] is not None]
    against = [i["result"] - i["market"] for i in known if i["market"] is not None]
    return {"count": len(found), "open": sum(i["status"] == "open" for i in found),
            "target": sum(i["status"] == "target" for i in found), "stopped": sum(i["status"] == "stopped" for i in found),
            "average": sum(i["result"] for i in known) / len(known) if known else None,
            "against_market": sum(against) / len(against) if against else None}


def delete(idea_id: int) -> None:
    db.run("DELETE FROM ideas WHERE id=?", (idea_id,))
