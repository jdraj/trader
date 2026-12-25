"""What the user's own trades taught: which were good or bad decisions, and a short list of lessons.

The AI writes them (see ai/coach.py) and the user can change all of it. How well a lesson holds is worked out here from the trades it
is about, every time it's shown, so it changes as trades are added. The assistant asks `check` before it suggests a trade.
"""
import json

from . import db, journal, market, measures
from .errors import TraderError

VERDICTS = ("good", "mixed", "bad")
MOST = 12


def _strength(lesson: dict, groups: dict[str, dict]) -> dict:
    g = groups.get(lesson["about"] or "")
    return {"about": lesson["about"].split(":", 1)[1] if g else None, "trades": g["trades"] if g else len(json.loads(lesson["keys"])), "win_rate": g["win_rate"] if g else None,
            "average": g["average"] if g else None, "others": g["others"] if g else None, "clear": bool(g and g["clear"])}


def groups_of(r: dict) -> dict[str, dict]:
    """Groups by a name the AI can cite, such as time:First hour."""
    return {f"{k}:{g['name']}": g for k, v in r["breakdown"].items() for g in v if g["name"] != journal.NO_SETUP}


def listing(where: str, r: dict | None = None) -> list[dict]:
    r = r or journal.report(where)
    groups = groups_of(r)
    return [{**{k: x[k] for k in ("id", "kind", "text", "origin")}, **_strength(x, groups)} for x in db.rows("SELECT * FROM lessons WHERE env=? AND removed=0 ORDER BY origin DESC, id", (where,))]


def add(where: str, kind: str, text: str) -> None:
    if len(db.rows("SELECT id FROM lessons WHERE env=? AND removed=0 AND origin='you'", (where,))) >= MOST:
        raise TraderError(f"That's {MOST} lessons of your own. Remove one first, because a short list is easier to follow.")
    db.run("INSERT INTO lessons(env,kind,text,about,keys,origin,created) VALUES(?,?,?,NULL,'[]','you',?)", (where, kind, text.strip(), db.now()))


def remove(lesson_id: int) -> None:
    """An AI lesson is kept out of sight, so the next review doesn't bring it back."""
    db.run("DELETE FROM lessons WHERE id=? AND origin='you'", (lesson_id,))
    db.run("UPDATE lessons SET removed=1 WHERE id=?", (lesson_id,))


def save_review(where: str, verdicts: list[tuple[dict, str, str]], found: list[dict]) -> None:
    """Keeps verdicts on trades and replaces the AI's earlier lessons. The user's own stay."""
    with db.LOCK, db.connect() as c:
        c.executemany("INSERT OR REPLACE INTO journal_reviews VALUES(?,?,?,?,?)", [(t["key"], where, v, why, db.now()) for t, v, why in verdicts])
        c.execute("DELETE FROM lessons WHERE env=? AND origin='ai' AND removed=0", (where,))
        c.executemany("INSERT INTO lessons(env,kind,text,about,keys,origin,created) VALUES(?,?,?,?,?,'ai',?)",
                      [(where, x["kind"], x["text"], x["about"], json.dumps(x["keys"]), db.now()) for x in found])


def any_trades() -> bool:
    return bool(db.row("SELECT 1 FROM journal_orders LIMIT 1") or db.row("SELECT 1 FROM orders WHERE status='filled' AND realized IS NOT NULL LIMIT 1"))


def _brief(g: dict) -> dict:
    return {"trades": g["trades"], "won_percent": round(g["win_rate"]), "average": round(g["average"], 2), "average_of_other_trades": None if g["others"] is None else round(g["others"], 2),
            "evidence": "clear" if g["clear"] else "too few trades to judge" if g["few"] else "could be luck"}


def check(symbol: str, direction: str) -> dict:
    """How the user did with trades like the one being considered."""
    symbol, sign = market.clean_symbol(symbol), 1 if direction == "long" else -1
    try:
        entry = measures.names(measures.at_entry(symbol, sign, float(market.candles(measures.way(symbol, sign)[0], "1d")[0]["close"].iloc[-1]), db.now()))
    except TraderError:
        entry = []
    out = {}
    for where, label in journal.WHERE.items():
        r = journal.report(where)
        if not r["summary"]["trades"]:
            continue
        groups, now = groups_of(r), {"symbol": symbol, "sign": sign, "opened": db.now(), "closed": None, "setup": None}
        same = journal.groups(now)
        alike = [f"{k}:{same[k]}" for k in ("market", "time", "weekday", "symbol", "direction")] + [f"entry:{n}" for n in entry]
        last = r["trades"][0]
        if last["net"] < 0 and db.now() - last["closed"] < journal.SOON:
            alike.append(f"entry:{journal.AFTER_LOSS}")
        out[label] = {"currency": r["currency"], "all_trades": _brief({**r["summary"], "others": None, "clear": False}), "trades_like_this": {k.split(":", 1)[1]: _brief(groups[k]) for k in alike if k in groups},
                      "last_time_in_this_symbol": [{"direction": t["direction"], "return_percent": round(t["return_percent"], 1), "verdict": t["verdict"], "why": t["why"], "note": t["note"][:200]}
                                                   for t in r["trades"] if t["symbol"] == symbol][:3],
                      "lessons": [{"kind": x["kind"], "text": x["text"], "written_by": "user" if x["origin"] == "you" else "ai", "evidence": "clear" if x["clear"] else "the user's own rule" if x["origin"] == "you" else "early hint"}
                                  for x in listing(where, r)]}
    if not out:
        raise TraderError("There are no finished trades to learn from yet.")
    return {"entry_now": entry, "records": out}
