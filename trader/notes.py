"""Notes on what the news means for each investment: good to consider, better avoided, or worth watching."""
import json
from concurrent.futures import ThreadPoolExecutor

from . import db, market, news
from .errors import TraderError

VIEWS = ("good", "avoid", "watch")


def cite(news_ids: list[int], other: list[str]) -> list[dict]:
    """Turns story ids and short facts into evidence that can be shown and opened."""
    found = []
    for n in dict.fromkeys(news_ids):
        r = db.row("SELECT id,title,url,publisher,published FROM news WHERE id=?", (n,))
        if not r:
            raise TraderError(f"There is no story {n}. Cite ids you were given.")
        found.append(r)
    found += [{"title": x[:300]} for x in other if x.strip()]
    if not found:
        raise TraderError("This needs at least one piece of evidence.")
    return found


def save(name: str, symbol: str | None, view: str, reason: str, news_ids: list[int], other_evidence: list[str]) -> dict:
    price = currency = None
    if symbol:
        symbol = market.clean_symbol(symbol)
        if symbol.startswith("DEMO:"):
            raise TraderError("Demo prices are made up, so they can't have notes.")
        frame, info = market.candles(symbol, "1d")
        price, currency, name = float(frame["close"].iloc[-1]), info.currency, info.name
    evidence = json.dumps(cite(news_ids, other_evidence))
    if db.row("SELECT 1 FROM notes WHERE COALESCE(symbol,name)=? AND view=? AND evidence=?", (symbol or name, view, evidence)):
        raise TraderError("That note is already saved.")
    new = db.run("INSERT INTO notes(symbol,name,view,reason,evidence,price,currency,created) VALUES(?,?,?,?,?,?,?,?)",
                 (symbol or None, name, view, reason, evidence, price, currency, db.now()))
    return {"id": new, "symbol": symbol, "name": name, "view": view}


def latest() -> list[dict]:
    """The current view on each investment, without prices. Used to brief the AI."""
    return db.rows("SELECT symbol,name,view,reason,created FROM notes WHERE id IN "
                   "(SELECT MAX(id) FROM notes GROUP BY COALESCE(symbol,name)) ORDER BY created DESC LIMIT 60")


def listing() -> dict:
    groups: dict[str, list[dict]] = {}
    for r in db.rows("SELECT * FROM notes ORDER BY created DESC, id DESC LIMIT 600"):
        groups.setdefault(r["symbol"] or r["name"], []).append({**r, "evidence": json.loads(r["evidence"])})
    groups = dict(list(groups.items())[:80])

    def item(entry):
        key, notes = entry
        now, since = notes[0], notes[0]
        for n in notes[1:]:  # measure from when the current view was first taken
            if n["view"] != now["view"]:
                break
            since = n
        out = {"key": key, "symbol": now["symbol"], "name": now["name"], "view": now["view"], "since": since["created"],
               "last": None, "change": None, "currency": now["currency"], "notes": notes[:20]}
        if now["symbol"] and since["price"]:
            try:
                out["last"] = float(market.candles(now["symbol"], "1d")[0]["close"].iloc[-1])
                out["change"] = 100 * (out["last"] / since["price"] - 1)
            except TraderError:
                pass
        return out
    with ThreadPoolExecutor(6) as pool:
        items = list(pool.map(item, groups.items()))

    def average(view):
        known = [i["change"] for i in items if i["view"] == view and i["change"] is not None]
        return sum(known) / len(known) if known else None
    auto = db.get_setting("notes_auto") or {}
    return {"items": items, "averages": {v: average(v) for v in VIEWS}, "reviewed": db.get_setting("notes_at"),
            "auto": bool(auto.get("on")), "error": db.get_setting("notes_error")}


def delete(note_id: int) -> None:
    db.run("DELETE FROM notes WHERE id=?", (note_id,))


def fresh_stories(limit: int = 140) -> list[dict]:
    """Stories collected since the last review, at most two days old."""
    seen = db.get_setting("notes_seen") or 0
    return [n for n in news.search(hours=48, limit=400) if n["id"] > seen][:limit]
