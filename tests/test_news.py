import json
import socket

import pytest
from conftest import bars

from trader import db, filings, ideas, market, news, odds, web
from trader.ai import tools
from trader.errors import TraderError

NOW = 1_710_000_000  # 9 March 2024


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(db, "now", lambda: NOW)


RSS = b"""<?xml version="1.0"?><rss xmlns:dc="d"><channel><title>Site</title>
<item><title>Apple &amp; Maybank sign deal</title><link>https://a.example/1?utm_source=x&amp;id=5</link><description>&lt;p&gt;Big &lt;b&gt;news&lt;/b&gt;&lt;/p&gt;</description><pubDate>Sat, 09 Mar 2024 10:00:00 GMT</pubDate></item>
<item><title>Bad link</title><link>javascript:alert(1)</link></item>
<item><title>Pineapple prices - The Star</title><source url="u">The Star</source><link>https://a.example/2</link><pubDate>nonsense</pubDate></item>
<item><title>Old</title><link>https://a.example/3</link><pubDate>Sat, 09 Dec 2023 10:00:00 GMT</pubDate></item></channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title><link rel="self" href="https://x.example/self"/><link href="https://x.example/a"/><updated>2024-03-08T01:00:00Z</updated></entry></feed>"""
RDF = b"""<rdf:RDF xmlns:rdf="r" xmlns="http://purl.org/rss/1.0/" xmlns:dc="d"><channel><items/></channel><item><title>N</title><link>https://n.example/a</link><dc:date>2024-03-08</dc:date></item></rdf:RDF>"""


def test_reads_each_feed_format():
    first, second, _ = news.parse(RSS)
    assert (first["title"], first["summary"], first["url"]) == ("Apple & Maybank sign deal", "Big news", "https://a.example/1?id=5")
    assert second["published"] == NOW
    assert news.parse(ATOM)[0]["url"] == "https://x.example/a"
    assert news.parse(RDF)[0]["published"] == 1709856000


def test_entity_bombs_and_non_feeds_are_refused():
    for bad in (b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', b"<html><p>hello", b""):
        with pytest.raises(TraderError):
            news.parse(bad)


def test_refresh_stores_once_matches_whole_words_and_reports_failures(monkeypatch):
    db.run("INSERT INTO watchlist VALUES('AAPL','Apple Inc.',0)")
    db.run("INSERT INTO watchlist VALUES('1155.KL','Malayan Maybank Berhad',1)")
    db.run("INSERT INTO watchlist VALUES('0001.KL','Maybank',2)")

    def get(url, **_):
        if "aljazeera" in url:
            raise TraderError("refused")
        return RSS if "mw_topstories" in url else b"<rss/>"
    monkeypatch.setattr(web, "get", get)
    news.refresh()
    news.refresh()
    found = news.search()
    assert [(n["title"], n["publisher"], n["symbols"]) for n in found] == [
        ("Pineapple prices", "The Star", []), ("Apple & Maybank sign deal", "MarketWatch", ["0001.KL", "AAPL"])]
    assert {s["id"]: s["error"] for s in news.sources()}["aljazeera"] == "refused"
    assert len(news.search("apple deal")) == 1 and not news.search("100%") and len(news.search(symbol="AAPL")) == 1
    news.set_source("marketwatch", False)
    assert not news.search()


def test_links_into_the_home_network_are_refused(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [(0, 0, 0, "", (host, 0))])
    for url in ("http://127.0.0.1:8787/api/accounts", "http://192.168.1.1/", "http://169.254.169.254/", "file:///etc/passwd"):
        with pytest.raises(TraderError):
            web.get(url)


def test_a_site_blocked_by_the_provider_is_named(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [(0, 0, 0, "", ("175.139.142.25", 0))])
    with pytest.raises(TraderError, match="gamma-api.polymarket.com appears to be blocked by your internet provider"):
        odds.markets()


def test_cache_falls_back_to_the_last_good_answer():
    def broken():
        raise TraderError("down")
    with pytest.raises(TraderError):
        web.cached("k", 0, broken)
    assert web.cached("k", 0, lambda: 1) == 1 and web.cached("k", 0, broken) == 1


def test_odds():
    m = lambda name, p, ch, **kw: {"outcomes": '["Yes","No"]', "outcomePrices": json.dumps([str(p), str(1 - p)]), "groupItemTitle": name, "oneDayPriceChange": ch, **kw}
    e = {"id": 1, "title": "Fed?", "slug": "fed", "tags": [{"slug": "fed"}], "markets": [m("Cut", .2, -.05), m("Hold", .7, .01), m("Old", .9, 0, closed=True)]}
    r = odds._event(e, "economy")
    assert [(o["name"], o["chance"]) for o in r["outcomes"]] == [("Hold", 70), ("Cut", 20)] and r["biggest_move"] == -5
    assert odds._event({**e, "tags": [{"slug": "sports"}]}, "economy") is None


def table(*rows):
    return ('<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">' + "".join(
        f"<infoTable><nameOfIssuer>{n}</nameOfIssuer><titleOfClass>{k[0] if k else 'COM'}</titleOfClass><cusip>{c}</cusip><value>{v}</value><shrsOrPrnAmt><sshPrnamt>{s}</sshPrnamt></shrsOrPrnAmt>"
        + (f"<putCall>{o}</putCall>" if o else "") + "</infoTable>" for n, c, v, s, o, *k in rows) + "</informationTable>").encode()


def test_fund_moves(monkeypatch):
    now = table(("APPLE INC", "1", 500, 5, ""), ("APPLE INC", "1", 500, 5, ""), ("NEWCO", "2", 300, 3, ""), ("FLAT", "3", 700, 7, ""), ("APPLE INC", "1", 50, 5, "Put"))
    old = table(("APPLE INC", "1", 1000, 20, ""), ("GONE", "4", 90, 9, ""), ("FLAT", "3", 100, 7, ""))
    recent = {"form": ["13F-HR/A", "13F-HR", "4", "13F-HR"], "reportDate": ["2024-03-31", "2024-03-31", "", "2023-12-31"], "filingDate": ["x"] * 4, "accessionNumber": ["9-9", "0-1", "5", "0-2"]}

    def get(url, agent, **_):
        assert "me@example.com" in agent and url.split("/")[2].endswith("sec.gov")
        if "submissions" in url:
            return json.dumps({"filings": {"recent": recent}}).encode()
        if "index.json" in url:
            return b'{"directory":{"item":[{"name":"primary_doc.xml"},{"name":"table.xml"}]}}'
        return now if "/01/" in url else old
    monkeypatch.setattr(web, "get", get)
    with pytest.raises(TraderError, match="contact email"):
        filings.fund("1067983")
    with pytest.raises(TraderError):
        filings.set_contact("me@example.com\r\nX: y")
    filings.set_contact("me@example.com")
    r = filings.fund("1067983")
    moves = {(m["name"], m["option"]): (m["action"], m["traded"], m["change"]) for m in r["moves"]}
    assert moves == {("Apple Inc", None): ("reduced", -1000, -50), ("Newco", None): ("new", 300, None),
                     ("Gone", None): ("sold out", -90, -100), ("Apple Inc", "put"): ("new", 50, None)}
    assert r["period"] == "2024-03-31" and r["positions"] == 4


def test_holdings_reported_in_thousands():
    held = filings.parse_holdings(table(("A", "1", 15, 100, ""), ("B", "2", 200, 1000, ""), ("PENNY", "3", 900, 100, "")))
    assert [h["value"] for h in held.values()] == [15_000, 200_000, 900_000]


def test_entries_from_one_issuer_can_be_told_apart():
    held = filings.parse_holdings(table(("ISHARES TR", "1", 500, 5, "", "GOLD ETF"), ("ISHARES TR", "2", 400, 4, "", "CHINA ETF"), ("X", "3", 100, 1, "")))
    assert [t["name"] for t in filings.compare(held, held)["top"]] == ["Ishares Tr (GOLD ETF)", "Ishares Tr (CHINA ETF)", "X"]


def test_insider_report_keeps_only_real_trades():
    t = lambda code, n: f"<nonDerivativeTransaction><transactionDate><value>2024-03-01</value></transactionDate><transactionCoding><transactionCode>{code}</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>{n}</value></transactionShares><transactionPricePerShare><value>10</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>"
    x = f"<ownershipDocument><issuer><issuerCik>0000000123</issuerCik></issuer><aff10b5One>1</aff10b5One><reportingOwner><reportingOwnerId><rptOwnerName>DOE JANE</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isOfficer>1</isOfficer><officerTitle>CFO</officerTitle></reportingOwnerRelationship></reportingOwner><nonDerivativeTable>{t('S', 5)}{t('F', 7)}{t('P', 2)}</nonDerivativeTable></ownershipDocument>"
    got = filings.parse_insider(x.encode(), "123")
    assert filings.parse_insider(x.encode(), "999") is None  # this company trading another's shares
    assert filings.parse_insider(x.replace("CFO", "See Remarks").encode(), "123")[0]["role"] == "Executive"
    assert [(g["side"], g["value"], g["role"], g["planned"]) for g in got] == [("sell", 50, "CFO", True), ("buy", 20, "CFO", True)]


class Prices:
    def __init__(self, monkeypatch):
        self.data = {}
        monkeypatch.setattr(market, "candles", lambda s, i: (bars(self.data[s], "2024-03-01"), market.Instrument(s, s, "USD", "UTC", "stock", "Test", "")))


@pytest.fixture
def prices(monkeypatch):
    p = Prices(monkeypatch)
    p.data = {"X": [(100,) * 4] * 3, "SPY": [(10,) * 4] * 3}
    return p


def idea(**kw):
    return ideas.save(**{"symbol": "X", "direction": "long", "title": "t", "thesis": "t", "risk": "r", "horizon": "days", "strength": "fair",
                         "stop": 90, "target": 120, "news_ids": [], "other_evidence": ["e"], **kw})


def test_idea_checks(prices):
    for bad in ({"stop": 110}, {"target": 95}, {"direction": "short"}, {"news_ids": [99]}, {"other_evidence": []}):
        with pytest.raises(TraderError):
            idea(**bad)


def test_idea_results(prices):
    a, b = idea(), idea(direction="short", stop=110, target=80)
    prices.data["X"] += [(100, 105, 95, 104), (104, 125, 85, 104), (104,) * 4]  # day 5 touches both of a's levels
    prices.data["SPY"] += [(10,) * 4, (11,) * 4, (20,) * 4]
    a, b = ideas.get(a["id"]), ideas.get(b["id"])
    assert (a["status"], a["result"], a["ended"], round(a["market"])) == ("stopped", pytest.approx(-10), "2024-03-05", 10)
    assert (b["status"], b["result"]) == ("stopped", pytest.approx(-10))
    r = ideas.listing()["record"]
    assert r["stopped"] == 2 and r["average"] == pytest.approx(-10) and r["against_market"] == pytest.approx(-20)


def test_idea_survives_a_share_split(prices):
    a = idea()
    prices.data["X"] = [(10,) * 4] * 3 + [(10, 10.5, 9.5, 10.5)]
    a = ideas.get(a["id"])
    assert (a["status"], a["stop"], a["result"]) == ("open", pytest.approx(9), pytest.approx(5))


def test_ai_saves_an_idea_from_a_story(prices, monkeypatch):
    monkeypatch.setattr(web, "get", lambda url, **_: RSS if "mw_topstories" in url else b"<rss/>")
    found, bad = tools.call("search_news", {"query": "deal", "hours": 48}, lambda e: None)
    assert not bad and len(found) == 1
    events = []
    _, bad = tools.call("save_idea", {"symbol": "X", "direction": "long", "title": "t", "thesis": "t", "risk": "r", "horizon": "days", "strength": "weak", "stop": 90, "target": 120, "news_ids": [found[0]["id"]]}, events.append)
    assert not bad and events == [{"type": "refresh", "what": "ideas"}]
    assert ideas.listing()["ideas"][0]["evidence"][0]["publisher"] == "MarketWatch"
