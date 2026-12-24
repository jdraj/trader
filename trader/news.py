"""Headlines from news, science, official and forum feeds, matched to the watchlist."""
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from . import db, web
from .errors import TraderError

STALE = 15 * 60
KEEP = 30 * 86400
KINDS = {"markets": "Markets", "world": "World and politics", "science": "Science and tech",
         "official": "Official", "forum": "Forums", "company": "Your watchlist"}
SOURCES = [
    ("marketwatch", "MarketWatch", "markets", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("bbc-business", "BBC Business", "markets", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ("malaysia", "Malaysia business", "markets", "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-MY&gl=MY&ceid=MY:en"),
    ("bbc-world", "BBC World", "world", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("aljazeera", "Al Jazeera", "world", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("fed", "US Federal Reserve", "official", "https://www.federalreserve.gov/feeds/press_all.xml"),
    ("sciencedaily", "ScienceDaily", "science", "https://www.sciencedaily.com/rss/top/science.xml"),
    ("nature", "Nature", "science", "https://www.nature.com/nature.rss"),
    ("phys", "Phys.org", "science", "https://phys.org/rss-feed/breaking/"),
    ("hackernews", "Hacker News", "forum", "https://hnrss.org/frontpage?points=100"),
]
WATCH = "watchlist"  # one switch for every per-company feed
_refreshing = threading.Lock()


def _text(html: str | None, limit: int) -> str:
    text = BeautifulSoup(html or "", "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _time(value: str | None) -> float:
    now = db.now()
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            when = datetime.fromisoformat((value or "").strip())
        except ValueError:
            return now
    return min((when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp(), now)


def _clean_url(url: str) -> str:
    """Drops tracking codes so the same story isn't stored twice."""
    p = urlsplit(url.strip())
    keep = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
            if not re.match(r"utm_|at_|\.?tsrc$|mod$|traffic_source$|oc$", k)]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(keep), ""))


def parse(data: bytes) -> list[dict]:
    """Reads RSS, RDF and Atom."""
    items = []
    for node in web.xml(data).iter():
        if not isinstance(node.tag, str) or node.tag.split("}")[-1] not in ("item", "entry"):
            continue
        found: dict[str, str] = {}
        for child in node:
            name = child.tag.split("}")[-1] if isinstance(child.tag, str) else ""
            value = "".join(child.itertext())
            if name == "link" and not value.strip() and child.get("rel", "alternate") == "alternate":
                value = child.get("href", "")
            if value.strip():
                found.setdefault(name, value)
        title, url = _text(found.get("title"), 300), found.get("link", "").strip()
        if not title or urlsplit(url).scheme not in ("http", "https"):
            continue
        summary = _text(found.get("description") or found.get("summary") or found.get("encoded") or found.get("content"), 500)
        publisher = _text(found.get("source"), 80)
        items.append({"title": title, "url": _clean_url(url), "publisher": publisher,
                      "summary": "" if publisher or summary.startswith(("Article URL:", title)) else summary,
                      "published": _time(found.get("pubDate") or found.get("date") or found.get("published") or found.get("updated"))})
    return items


# ---- Which feeds ----

def _config() -> dict:
    return {"off": [], "custom": [], **(db.get_setting("news_sources") or {})}


def _short_name(name: str) -> str:
    return re.sub(r"[ ,]+(inc|corp|corporation|company|co|ltd|limited|plc|berhad|bhd|holdings?|group|etf|trust)\b\.?.*$", "", name, flags=re.I).strip()


def watchlist() -> list[dict]:
    return [w for w in db.rows("SELECT symbol,name FROM watchlist ORDER BY position") if not w["symbol"].startswith("DEMO:")]


def _company_feeds() -> list[tuple]:
    feeds = []
    for w in watchlist()[:25]:
        s = w["symbol"]
        if re.search(r"\.[A-Z]{1,3}$", s) and w["name"] and w["name"] != s:  # Yahoo carries little for exchanges outside the US
            q = quote(f'"{_short_name(w["name"])}" shares when:7d')
            url = f"https://news.google.com/rss/search?q={q}&hl=en-MY&gl=MY&ceid=MY:en"
        else:
            url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote(s)}&region=US&lang=en-US"
        feeds.append((WATCH, w["name"] or s, "company", url, s))
    return feeds


def sources() -> list[dict]:
    c, state = _config(), db.get_setting("news_status") or {}
    fixed = [(i, n, k, u, False) for i, n, k, u in SOURCES] + [(WATCH, "Companies you watch", "company", "", False)]
    return [{"id": i, "name": n, "kind": k, "url": u, "custom": own, "on": i not in c["off"], "error": state.get(i)}
            for i, n, k, u, own in fixed + [(x["id"], x["name"], x["kind"], x["url"], True) for x in c["custom"]]]


def set_source(source_id: str, on: bool) -> list[dict]:
    c = _config()
    c["off"] = [x for x in c["off"] if x != source_id] + ([] if on else [source_id])
    db.set_setting("news_sources", c)
    return sources()


def add_source(name: str, url: str, kind: str) -> list[dict]:
    if kind not in KINDS or kind == "company":
        raise TraderError("Choose what kind of source this is.")
    c, url = _config(), url.strip()
    if any(x["url"] == url for x in sources()):
        raise TraderError("That feed is already in your list.")
    if not parse(web.get(url)):
        raise TraderError("That feed has no stories in it.")
    c["custom"].append({"id": f"own-{int(db.now() * 1000)}", "name": name.strip()[:60] or urlsplit(url).hostname, "url": url, "kind": kind})
    db.set_setting("news_sources", c)
    db.set_setting("news_at", 0)
    return sources()


def remove_source(source_id: str) -> list[dict]:
    c = _config()
    c["custom"] = [x for x in c["custom"] if x["id"] != source_id]
    db.set_setting("news_sources", c)
    return sources()


# ---- Fetching ----

def _matcher():
    """Finds watchlist companies mentioned by name or by ticker."""
    rules = []
    for w in watchlist():
        symbol, name = w["symbol"], _short_name(w["name"] or "")
        words = []
        if re.fullmatch(r"[A-Z]{3,5}", symbol):
            words.append(re.escape(symbol))
        if len(name) > 3 and "=" not in symbol and name != symbol and "ETF" not in (w["name"] or ""):
            words.append(re.escape(name))
        if words:
            rules.append((symbol, re.compile(rf"(?<!\w)(?:{'|'.join(words)})(?!\w)")))
    return lambda text: {s for s, rule in rules if rule.search(text)}


def refresh() -> None:
    """Loads every feed that's switched on. Does nothing if a refresh is already running."""
    if not _refreshing.acquire(blocking=False):
        return
    try:
        on = [s for s in sources() if s["on"]]
        jobs = [(s["id"], s["name"], s["kind"], s["url"], None) for s in on if s["id"] != WATCH]
        if any(s["id"] == WATCH for s in on):
            jobs += _company_feeds()

        def load(job):
            try:
                return job, parse(web.get(job[3])), None
            except TraderError as e:
                return job, [], str(e)
        with ThreadPoolExecutor(6) as pool:
            done = list(pool.map(load, jobs))
        match, now, errors = _matcher(), db.now(), {}
        with db.connect() as c:
            for (source, name, kind, _, symbol), items, error in done:
                if error:
                    errors[source] = error
                for x in items:
                    if x["published"] < now - KEEP:
                        continue
                    who, title = name, x["title"]
                    if x["publisher"]:  # Google News puts the publisher at the end of the headline
                        who, title = x["publisher"], title.removesuffix(f" - {x['publisher']}")
                    elif kind == "company":
                        who = "Yahoo Finance"
                    c.execute("INSERT OR IGNORE INTO news(source,publisher,kind,title,url,summary,published) VALUES(?,?,?,?,?,?,?)",
                              (source, who, kind, title, x["url"], x["summary"], x["published"]))
                    news_id = c.execute("SELECT id FROM news WHERE url=?", (x["url"],)).fetchone()["id"]
                    for s in match(f"{title} {x['summary']}") | ({symbol} if symbol else set()):
                        c.execute("INSERT OR IGNORE INTO news_symbols VALUES(?,?)", (news_id, s))
            c.execute("DELETE FROM news WHERE published<?", (now - KEEP,))
        db.set_setting("news_status", errors)
        db.set_setting("news_at", now)
    finally:
        _refreshing.release()


def refresh_if_stale(wait: bool) -> bool:
    """Returns whether a refresh is running in the background."""
    if _refreshing.locked():
        return True
    if db.now() - (db.get_setting("news_at") or 0) < STALE:
        return False
    if wait:
        refresh()
        return False
    threading.Thread(target=refresh, daemon=True).start()
    return True


def search(query: str = "", kind: str | None = None, symbol: str | None = None, hours: float = 24 * 30, limit: int = 150) -> list[dict]:
    off = _config()["off"]
    where, args = ["published>?", f"source NOT IN ({','.join('?' * len(off))})"], [db.now() - hours * 3600, *off]
    if kind == "company":
        where.append("id IN (SELECT news_id FROM news_symbols)")
    elif kind:
        where.append("kind=?")
        args.append(kind)
    if symbol:
        where.append("id IN (SELECT news_id FROM news_symbols WHERE symbol=?)")
        args.append(symbol)
    for word in query.split()[:8]:
        word = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')")
        args += [f"%{word}%"] * 2
    found = db.rows(f"SELECT n.*, (SELECT group_concat(symbol) FROM news_symbols WHERE news_id=n.id) AS symbols "
                    f"FROM news n WHERE {' AND '.join(where)} ORDER BY published DESC LIMIT ?", (*args, limit))
    return [{**r, "symbols": sorted((r["symbols"] or "").split(",")) if r["symbols"] else []} for r in found]


def read(news_id: int) -> dict:
    """The main text of a story, for the assistant. Only stories already in the list can be opened."""
    r = db.row("SELECT * FROM news WHERE id=?", (news_id,))
    if not r:
        raise TraderError("That story isn't in the list any more.")
    out = {"id": r["id"], "title": r["title"], "publisher": r["publisher"], "summary": r["summary"]}
    if urlsplit(r["url"]).hostname == "news.google.com":
        return {**out, "note": "Google News links can't be read by the app. Only the headline is available."}
    page = BeautifulSoup(web.get(r["url"]), "html.parser")
    for tag in page(["script", "style", "nav", "header", "footer", "aside", "form", "figure"]):
        tag.decompose()
    body = page.find("article") or page.find("main") or page
    paragraphs = [re.sub(r"\s+", " ", p.get_text(" ")).strip() for p in body.find_all("p") if not p.find("p")]
    text = "\n".join(p for p in paragraphs if len(p) > 40 and "official website" not in p.lower() and ".gov website" not in p.lower())
    if len(text) < 200:
        return {**out, "note": "The site didn't show the full story, which often means a paywall."}
    return {**out, "text": text[:8000]}
