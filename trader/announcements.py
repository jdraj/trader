"""What US companies tell the SEC as it happens: results, deals, changes at the top, new shares and trouble.

Companies report such events on form 8-K, which lists them by number, and offers of new shares in a prospectus. Trader
follows the companies the user holds or watches, one request at a time, while an alert asks for it. trader/alerts.py tells
the user. Foreign companies listed in the US report on form 6-K, which doesn't say what it's about, so those are left out.
"""
import json
import logging
import re
import time

import pandas as pd
from bs4 import BeautifulSoup

from . import broker, db, filings, news, options
from .errors import TraderError

log = logging.getLogger("trader.announcements")
TOPICS = {"results": "results", "leaders": "changes at the top", "deals": "big deals", "shares": "new shares for sale", "trouble": "signs of trouble"}
# The numbers on form 8-K, most telling first. A report with several is titled after the first.
ITEMS = {
    "1.03": ("trouble", "bankruptcy"), "4.02": ("trouble", "past accounts can't be relied on"), "3.01": ("trouble", "may lose its stock exchange listing"),
    "2.04": ("trouble", "a debt has to be repaid early"), "1.05": ("trouble", "a serious cyberattack"), "2.06": ("trouble", "a large write-down"),
    "2.05": ("trouble", "job cuts or closures"), "5.01": ("deals", "the company has new owners"), "2.02": ("results", "new results"), "2.01": ("deals", "bought or sold a business"),
    "1.01": ("deals", "a major agreement"), "1.02": ("deals", "a major agreement ended"), "5.02": ("leaders", "a change at the top"),
    "4.01": ("trouble", "a new auditor"), "3.02": ("shares", "sold new shares privately"),
}
LATE = {"NT 10-K": "yearly report is late", "NT 10-Q": "quarterly report is late"}
OFFERS = {"424B1", "424B4", "424B5", "S-1"}
KEEP = 30 * 86400
GAP = 300  # seconds between two looks at the same company
_problem: str | None = None
_held: tuple[float, set[str]] = (float("-inf"), set())


# ---- Which companies ----

def is_us(symbol: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{1,5}(-[A-Z]{1,2})?", symbol))


def held() -> set[str]:
    """Everything in simulated and Moomoo accounts. Moomoo is asked every 15 minutes, and its last answer counts while it's away."""
    global _held
    if broker.config()["on"] and time.monotonic() - _held[0] > 900:
        try:
            _held = time.monotonic(), {p["symbol"] for a in broker.accounts() for p in broker.positions(a)}
            db.set_setting("moomoo_held", sorted(_held[1]))
        except TraderError as e:
            _held = time.monotonic(), _held[1]
            log.info("Couldn't read what Moomoo holds: %s", e)
    ours = {r["symbol"] for r in db.rows("SELECT DISTINCT symbol FROM positions WHERE qty<>0")}
    theirs = set(db.get_setting("moomoo_held", [])) if broker.config()["on"] else set()
    return {o["underlying"] if (o := options.parse(s)) else s for s in ours | theirs}


def companies() -> set[str]:
    return {s for s in held() | {w["symbol"] for w in news.watchlist()} if is_us(s)}


def follow(symbols: set[str]) -> None:
    """Starts and stops following companies. Only what they publish from here on counts as new."""
    known, numbers = {r["symbol"] for r in db.rows("SELECT symbol FROM announcement_watch")}, None
    for s in known - symbols:
        db.run("DELETE FROM announcement_watch WHERE symbol=?", (s,))
    for s in symbols - known:
        numbers = numbers or filings.ciks()
        db.run("INSERT OR IGNORE INTO announcement_watch(symbol,cik,since,looked) VALUES(?,?,?,0)", (s, numbers.get(s), db.now()))


# ---- Reading ----

def _plain(html: bytes) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["ix:header", "script", "style"]):  # data for machines, hidden on the page
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def _short(text: str, limit: int = 300) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    whole = [m.end() for m in re.finditer(r"(?<=[a-z\d)]{3})\.(?= [A-Z])", cut)]
    return cut[:whole[-1]] if whole and whole[-1] > 100 else cut.rsplit(" ", 1)[0] + "…"


# The official headings of the items whose text is shown, which would otherwise fill the notification.
HEADING = re.compile(r"^[\s.:\-–—]*(\([a-f]\)\s*)?(entry into an?( material)? definitive agreement|termination of an?( material)? definitive agreement|completion of acquisition or disposition of assets"
                     r"|departure of (certain )?(directors|officers).{0,220}?compensat\w+ arrangements (of|with) (certain|principal) officers|unregistered sales? of equity securities|changes? in control of (the )?registrant"
                     r"|changes? in registrant[’']?s certifying accountants?|bankruptcy or receivership|material impairments?|material cybersecurity incidents?"
                     r"|costs associated with exit or disposal activities|triggering events that accelerate.{0,150}?arrangement|non-reliance on previously issued.{0,150}?(interim review|audit report)"
                     r"|notice of delisting.{0,120}?transfer of listing)[\s.:;\-–—]*(\([a-f]\)\s*)?", re.I)


def item_text(page: str, item: str) -> str | None:
    """What an 8-K says under one of its numbers."""
    number = item.replace(".", r"\.\s?")
    for m in re.finditer(rf"\bItem\s*{number}(?!\d)(.*?)(?=\bItem\s*\d\.\s?\d\d(?!\d)\W{{0,3}}\s*(?-i:[A-Z])|\bSIGNATURES?\b|$)", page, re.S | re.I):
        text = HEADING.sub("", m[1]).lstrip(" .:–—-").rstrip()
        if len(text) > 60 and not REFERS.match(text):
            return text
    return None


REFERS = re.compile(r"(the )?(information|disclosures?|applicable|relevant)\b.{0,120}?\bItem\s*\d\.", re.I)  # "The information in Item 1.01 also applies here"
PAY = re.compile(r"\b(compensation|incentive|bonus(es)?|salar(y|ies)|equity awards?|restricted stock|stock purchase plan|retention)\b", re.I)
LOAN = re.compile(r"\b(credit agreement|facilit(y|ies) agreement|credit facility|loan agreement|underwriting agreement|aggregate principal amount of)\b", re.I)
PEOPLE = re.compile(r"\b(resign|retire|step(s|ped|ping)? down|depart|terminat|successor|succeed|appoint|elect|will join|passed away|death|promot|reinstat|cease|separat|designat|nam(ed|ing) |leav(e|ing) the company)", re.I)
SHARES = re.compile(r"\bshares\b.{0,60}\b(common|ordinary|class [a-c])\b|\bcommon stock\b|\bordinary shares\b|\bamerican depositary shares\b", re.I)
DEBT = re.compile(r"\b(senior|subordinated|floating rate|fixed rate|medium-term|convertible|\d(\.\d+)?\s?%)[^.]{0,40}\bnotes\b|\bnotes due\b|\bdebentures\b|\bbonds\b", re.I)


def _offer(page: str) -> str | None:
    """Whether a prospectus offers shares. Large companies use the same form for bonds, which matter much less."""
    share, debt = SHARES.search(page), DEBT.search(page[:15000])
    if debt and (not share or debt.start() < share.start()):
        return None
    return "is selling new shares" if share and share.start() < 15000 else "is selling new shares or other securities"


def read(cik: str, f: dict) -> dict | None:
    """One filing as an announcement, or None if it's of no interest."""
    folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{f['accessionNumber'].replace('-', '')}"
    url = f"{folder}/{f['primaryDocument'].split('/')[-1]}"

    def page() -> str | None:
        try:
            return _plain(filings.get(url))
        except TraderError as e:  # the list alone says what it's about
            log.info("Couldn't read %s: %s", url, e)
            return None
    if f["form"] in LATE:
        return {"topics": ["trouble"], "titles": {"trouble": LATE[f["form"]]}, "text": "The company told the SEC that it can't publish it on time.", "url": url}
    if f["form"] in OFFERS:
        said = page()
        what = _offer(said) if said else "may be selling new shares or bonds"
        return {"topics": ["shares"], "titles": {"shares": what}, "text": "It filed a prospectus. New shares make each existing share a smaller part of the company.", "url": url} if what else None
    if f["form"] != "8-K":  # also leaves out amendments, which mostly add detail to old news
        return None
    given = set(f["items"].split(","))
    found = [i for i in ITEMS if i in given]
    if not found:
        return None
    said = page() if found != ["2.02"] else None  # for results, it only says that there is a press release
    texts = {i: item_text(said, i) for i in found if i != "2.02"} if said else {}
    pay, deal = (texts.get("5.02") or "")[:500], (texts.get("1.01") or "")[:500]
    if PAY.search(pay) and not PEOPLE.search(pay):
        found.remove("5.02")  # pay plans have the same number
    if LOAN.search(deal):  # ordinary borrowing does too, and share sales come with a prospectus
        found = [i for i in found if i not in ("1.01", "1.02")]
    titles, topics, text = {}, [], {}
    for i in found:
        topic, title = ITEMS[i]
        if topic not in titles:
            titles[topic] = title
            topics.append(topic)
            text[topic] = "The company published results. Open the filing to read its press release." if i == "2.02" else _short(texts.get(i) or "") or "Open the filing to read the details."
    return {"topics": topics, "titles": titles, "text": text, "url": url} if topics else None


def look(w: dict) -> None:
    """Keeps what one company published since Trader began to follow it."""
    after = max(w["since"], db.now() - KEEP)
    have = {r["accession"] for r in db.rows("SELECT accession FROM announcements WHERE symbol=?", (w["symbol"],))}
    for f in reversed(filings.recent(w["cik"])):
        filed = pd.Timestamp(f["acceptanceDateTime"]).timestamp()
        if filed < after or f["accessionNumber"] in have or not (f["form"] == "8-K" or f["form"] in LATE or f["form"] in OFFERS):
            continue
        offers = [r["filed"] for r in db.rows("SELECT filed FROM announcements WHERE symbol=? AND topics='shares' AND titles LIKE '%selling%'", (w["symbol"],))]
        again = f["form"] in OFFERS and any(abs(filed - o) < 3 * 86400 for o in offers)  # one sale often takes several prospectuses
        a = None if again else read(w["cik"], f)
        db.run("INSERT OR IGNORE INTO announcements(accession,symbol,topics,titles,text,url,filed) VALUES(?,?,?,?,?,?,?)",
               (f["accessionNumber"], w["symbol"], *((",".join(a["topics"]), json.dumps(a["titles"]), json.dumps(a["text"]), a["url"]) if a else ("", "{}", '""', "")), filed))


# ---- In the background ----

def gap() -> int:
    """The SEC takes filings from 6:00 to 22:00 in New York on weekdays."""
    t = pd.Timestamp(db.now(), unit="s", tz="America/New_York")
    return GAP if t.weekday() < 5 and 6 <= t.hour < 23 else 3600


def tick() -> None:
    """Looks at the company it's been longest since. One each time, so that a long watchlist doesn't flood the SEC."""
    global _problem
    wanted = db.rows("SELECT symbol FROM alerts WHERE active=1 AND kind='filing'")
    if not wanted:
        if db.row("SELECT 1 FROM announcement_watch"):
            db.run("DELETE FROM announcement_watch")
        return
    if not filings.contact():
        return
    try:
        follow({w["symbol"] for w in wanted if w["symbol"]} | (companies() if any(not w["symbol"] for w in wanted) else set()))
        w = db.row("SELECT * FROM announcement_watch WHERE cik IS NOT NULL AND looked<? ORDER BY looked LIMIT 1", (db.now() - gap(),))
        if w:
            db.run("UPDATE announcement_watch SET looked=? WHERE symbol=?", (db.now(), w["symbol"]))  # first, so that one that fails doesn't hold up the rest
            look(w)
            _problem = None
    except TraderError as e:
        _problem = str(e)


def problem() -> str | None:
    return None if filings.contact() is None else _problem


def tidy() -> None:
    db.run("DELETE FROM announcements WHERE filed<?", (db.now() - KEEP - 86400,))
