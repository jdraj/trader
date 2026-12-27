"""Trade ideas, and an honest record of how they turned out."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from . import db, journal, market, notes
from .errors import TraderError

BENCHMARK = "SPY"
ENOUGH = 30  # with fewer finished ideas of a kind, a record is a hint at most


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


def _shown(r: dict) -> dict:
    return {**{k: v for k, v in r.items() if k != "outcome"}, "evidence": json.loads(r["evidence"]), **_track(r)}


def get(idea_id: int) -> dict:
    r = db.row("SELECT * FROM ideas WHERE id=?", (idea_id,))
    if not r:
        raise TraderError("That idea doesn't exist.")
    return _shown(r)


def listing() -> dict:
    found = [_shown(r)
             for r in db.rows("SELECT * FROM ideas ORDER BY created DESC LIMIT 100")]
    return {"ideas": found, "record": _record(found), "news_record": _record([i for i in found if i["origin"] == "news"])}


def _record(found: list[dict]) -> dict:
    known = [i for i in found if i["result"] is not None]
    against = [i["result"] - i["market"] for i in known if i["market"] is not None]
    return {"count": len(found), "open": sum(i["status"] == "open" for i in found),
            "target": sum(i["status"] == "target" for i in found), "stopped": sum(i["status"] == "stopped" for i in found),
            "average": sum(i["result"] for i in known) / len(known) if known else None,
            "against_market": sum(against) / len(against) if against else None}


# ---- What the AI gets to see of the record ----

def _outcome(idea: dict) -> dict | None:
    """How the idea stands: its status, and the result as a multiple of what was risked. None if there is no price now."""
    if idea["outcome"]:
        return json.loads(idea["outcome"])
    t = _track(idea)
    if t["result"] is None:
        return None
    out = {"status": t["status"], "gain": t["result"] / (100 * abs(idea["price"] - idea["stop"]) / idea["price"])}
    if t["ended"] and t["ended"] < f"{datetime.fromtimestamp(db.now() - 2 * 86400, UTC):%Y-%m-%d}":  # that day's bar can't change any more, so don't fetch it again
        db.run("UPDATE ideas SET outcome=? WHERE id=?", (json.dumps(out), idea["id"]))
    return out


def scorecard(symbols: list[str], origin: str | None = None, details: bool = True) -> dict:
    """How earlier ideas turned out, counted here so the AI only reads the sums. Empty without ideas.

    origin keeps to ideas from the chat or the news review. details adds the direction and strength they were given."""
    found = db.rows("SELECT * FROM ideas WHERE ? IS NULL OR origin=? ORDER BY created DESC LIMIT 500", (origin, origin))
    with ThreadPoolExecutor(8) as pool:
        known = [(i, o) for i, o in zip(found, pool.map(_outcome, found)) if o]
    if not known:
        return {}
    symbols = [market.clean_symbol(s) for s in symbols]
    groups = {"all": lambda i: True}
    groups |= {m: lambda i, m=m: journal.market_name(i["symbol"]) == m for m in dict.fromkeys(map(journal.market_name, symbols))}
    groups |= {s: lambda i, s=s: i["symbol"] == s for s in symbols}
    if details:
        groups |= {d: lambda i, d=d: i["direction"] == d for d in ("long", "short")}
        groups |= {f"{x} evidence": lambda i, x=x: i["strength"] == x for x in ("weak", "fair", "strong")}
    rows = []
    for name, belongs in groups.items():
        mine = [o for i, o in known if belongs(i)]
        if mine:
            done, still = ([o for o in mine if (o["status"] == "open") == is_open] for is_open in (False, True))
            average = lambda part: round(sum(o["gain"] for o in part) / len(part), 2) if part else None
            rows.append([name, len(done), sum(o["status"] == "target" for o in done), average(done), len(still), average(still), "enough to weigh" if len(done) >= ENOUGH else "hint only"])
    return {"columns": ["ideas", "finished", "hit_target", "average_gain_per_1_risked", "still_open", "open_gain_per_1_risked_so_far", "sample"], "rows": rows}


def delete(idea_id: int) -> None:
    db.run("DELETE FROM ideas WHERE id=?", (idea_id,))
