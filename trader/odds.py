"""What people betting on Polymarket think will happen. Reading only."""
import json

from . import web
from .errors import TraderError

URL = "https://gamma-api.polymarket.com/events"
TOPICS = {"economy": ("economy", "fed", "finance"), "politics": ("politics",), "world": ("geopolitics",),
          "tech": ("tech", "science"), "crypto": ("crypto",)}
SKIP = {"sports", "games", "esports", "pop-culture", "celebrities", "tweets-markets", "mentions", "hide-from-new"}


def _number(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _event(e: dict, topic: str) -> dict | None:
    if SKIP & {t.get("slug") for t in e.get("tags") or []}:
        return None
    outcomes = []
    for m in e.get("markets") or []:
        try:
            names, prices = json.loads(m.get("outcomes") or "[]"), json.loads(m.get("outcomePrices") or "[]")
        except ValueError:
            continue
        chance = _number(prices[0]) if prices else None
        if chance is None or m.get("closed") or not m.get("active", True) or names[:1] != ["Yes"]:
            continue
        change = _number(m.get("oneDayPriceChange")) or 0
        outcomes.append({"name": m.get("groupItemTitle") or "Yes", "chance": round(100 * chance, 1), "change": round(100 * change, 1)})
    if not outcomes:
        return None
    if len(outcomes) == 1:
        outcomes[0]["name"] = "Yes"
    outcomes.sort(key=lambda o: -o["chance"])
    return {"id": str(e["id"]), "title": e["title"], "topic": topic, "url": f"https://polymarket.com/event/{e['slug']}",
            "volume_day": _number(e.get("volume24hr")) or 0, "volume": _number(e.get("volume")) or 0, "ends": (e.get("endDate") or "")[:10],
            "outcomes": outcomes[:4], "more": max(0, len(outcomes) - 4),
            "biggest_move": max((o["change"] for o in outcomes), key=abs)}


def _load() -> list[dict]:
    found: dict[str, dict] = {}
    for topic, tags in TOPICS.items():
        for tag in tags:
            raw = web.get(URL, params={"active": "true", "closed": "false", "order": "volume24hr", "ascending": "false", "limit": 25, "tag_slug": tag})
            try:
                events = json.loads(raw)
            except ValueError as e:
                raise TraderError("Polymarket's reply couldn't be read.") from e
            for e in events:
                if str(e.get("id")) not in found and (item := _event(e, topic)):
                    found[item["id"]] = item
    return sorted(found.values(), key=lambda x: -x["volume_day"])


def markets(query: str = "") -> list[dict]:
    words = query.lower().split()
    return [x for x in web.cached("odds", 600, _load)
            if all(w in f"{x['title']} {x['topic']} {' '.join(o['name'] for o in x['outcomes'])}".lower() for w in words)]
