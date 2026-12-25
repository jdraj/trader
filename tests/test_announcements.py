import json

import pandas as pd
import pytest

from trader import alerts, announcements, broker, db, filings, web
from trader.ai import tools
from trader.errors import TraderError

T0 = pd.Timestamp("2024-03-06 21:00", tz="UTC").timestamp()  # a Wednesday, 16:00 in New York
CIKS = {"AAPL": "320193", "GOOG": "1652044", "GOOGL": "1652044", "NVDA": "1045810"}
LEAVES = """<html><body><div style="display:none"><ix:header>Item 5.02 hidden data that nobody should ever see in a notification at all</ix:header></div>
<p>FORM 8-K</p><p><b>Item&nbsp;5.02</b></p><p>Departure of Directors or Certain Officers; Election of Directors; Appointment of Certain Officers; Compensatory Arrangements of Certain Officers.</p>
<p>(b) On March 5, 2024, Jane Doe notified Example Inc. of her decision to resign as Chief Financial Officer.</p><p>She leaves on April 1.</p><p>Item 9.01 Financial Statements and Exhibits.</p><p>SIGNATURE</p></body></html>"""


class Sec:
    """The SEC's answers, and a clock that tests move by hand."""

    def __init__(self, monkeypatch):
        self.now, self.lists, self.pages, self.asked, self.down = T0, {}, {}, [], False
        monkeypatch.setattr(db, "now", lambda: self.now)
        monkeypatch.setattr(filings.time, "sleep", lambda s: None)
        monkeypatch.setattr(web, "get", self.get)
        monkeypatch.setattr(announcements, "_problem", None)
        monkeypatch.setattr(announcements, "_held", (float("-inf"), set()))
        alerts._next.clear()

    def get(self, url, agent, limit):
        self.asked.append(url)
        if self.down:
            raise TraderError("Couldn't reach data.sec.gov.")
        if url.endswith("company_tickers.json"):
            return json.dumps({i: {"ticker": t, "cik_str": int(c)} for i, (t, c) in enumerate(CIKS.items())}).encode()
        if "/submissions/" in url:
            rows = self.lists.get(str(int(url.split("CIK")[1].removesuffix(".json"))), [])
            keys = ("form", "items", "accessionNumber", "acceptanceDateTime", "primaryDocument")
            return json.dumps({"filings": {"recent": {k: [r[k] for r in rows] for k in keys}}}).encode()
        name = url.split("/")[-1]
        if name not in self.pages:
            raise TraderError("www.sec.gov refused the request (404).")
        return self.pages[name].encode()

    def file(self, symbol, items="", form="8-K", page=None, ago=0):
        n = sum(len(x) for x in self.lists.values()) + 1
        if page:
            self.pages[f"d{n}.htm"] = page
        self.lists.setdefault(CIKS[symbol], []).insert(0, {"form": form, "items": items, "accessionNumber": f"0-24-{n}", "primaryDocument": f"d{n}.htm",
                                                             "acceptanceDateTime": pd.Timestamp(self.now - ago, unit="s").strftime("%Y-%m-%dT%H:%M:%S.000Z")})

    def round(self, wait=400):
        """Looks at every company once, and what was told."""
        self.now += wait
        before = alerts.since(None)["latest"]
        for _ in range(6):
            announcements.tick()
        alerts._next.clear()
        alerts.tick()
        return [(e["title"], e["text"]) for e in alerts.since(before)["events"]]


@pytest.fixture
def sec(monkeypatch):
    s = Sec(monkeypatch)
    filings.set_contact("me@example.com")
    for i, x in enumerate(("AAPL", "1155.KL", "BTC-USD", "MYR=X")):
        db.run("INSERT INTO watchlist VALUES(?,?,?)", (x, x.title(), i))
    return s


def test_tells_what_is_new_once(sec):
    sec.file("AAPL", "2.02,9.01", ago=60)  # before the alert
    a = alerts.save({"kind": "filing"})
    assert a["text"] == "Filings by US companies you hold or watch" and sec.round() == []
    assert [r["symbol"] for r in db.rows("SELECT symbol FROM announcement_watch")] == ["AAPL"]
    sec.now += 60
    sec.file("AAPL", "2.02,9.01")
    sec.file("AAPL", "7.01,8.01,9.01")
    sec.file("AAPL", "5.02", form="8-K/A")
    sec.file("AAPL", "5.02,9.01", page=LEAVES)
    told = sec.round()
    assert [t for t, _ in told] == ["AAPL: new results", "AAPL: a change at the top"]
    assert told[1][1] == "On March 5, 2024, Jane Doe notified Example Inc. of her decision to resign as Chief Financial Officer. She leaves on April 1."
    assert sec.round() == [] and alerts.events()[0]["url"].endswith("/data/320193/0245/d5.htm") and alerts.events()[0]["symbol"] == "AAPL"


def test_topics_and_one_company(sec):
    alerts.save({"kind": "filing", "topics": ["deals"]}, "nvda")
    assert alerts.listing()[0]["text"] == "Filings by NVDA: big deals"
    sec.round()
    sec.file("NVDA", "2.02,9.01")
    sec.file("AAPL", "1.01,9.01")
    sec.file("NVDA", "3.01,1.01")  # titled after the part that was asked for
    assert [t for t, _ in sec.round()] == ["NVDA: a major agreement"]
    with pytest.raises(TraderError, match="can't be saved"):
        alerts.save({"kind": "filing", "topics": []})
    with pytest.raises(TraderError, match="doesn't file with the SEC"):
        alerts.save({"kind": "filing"}, "1155.KL")


def test_pay_plans_and_bonds_are_left_out(sec):
    alerts.save({"kind": "filing"})
    sec.round()
    sec.file("AAPL", "5.02", page=LEAVES.replace("notified Example Inc. of her decision to resign as", "was granted a yearly bonus and restricted stock units as").replace("She leaves on April 1.", ""))
    sec.file("AAPL", form="424B5", page="<p>$2,000,000,000 4.500% Notes due 2034. Our common stock is listed on Nasdaq.</p>")
    sec.file("AAPL", form="424B2", page="<p>10,000,000 shares of common stock</p>")
    assert sec.round() == []
    sec.file("AAPL", form="424B5", page="<p>10,000,000 Shares of Class A Common Stock. We also have 5% senior notes.</p>")
    sec.file("AAPL", form="424B5")  # the same sale
    sec.file("AAPL", form="NT 10-K")
    assert [t for t, _ in sec.round()] == ["AAPL: is selling new shares", "AAPL: yearly report is late"]
    sec.now += 5 * 86400
    sec.file("AAPL", form="424B5")  # its page can't be read
    assert [t for t, _ in sec.round(3600)] == ["AAPL: may be selling new shares or bonds"]


def test_unusual_wording_is_kept_and_loans_are_left_out(sec):
    alerts.save({"kind": "filing"})
    sec.round()
    sec.file("AAPL", "5.02", page="<p>Item 5.02 (e) Departure of Directors or Certain Officers; Compensation Arrangements of Certain Officers. The Board put Jane Doe back in charge as Chief Executive Officer, at once.</p>")
    sec.file("AAPL", "1.01,1.02,2.03", page="<p>Item 1.01. Entry into a Material Definitive Agreement. On March 6, 2024, Example Inc. entered into a Credit Agreement with several banks for $3 billion.</p>")
    sec.file("AAPL", "3.02", page="<p>Item 3.02 Unregistered Sales of Equity Securities. The information set forth in Item 1.01 above, on the agreement, is incorporated by reference here.</p>")
    assert sec.round() == [("AAPL: a change at the top", "The Board put Jane Doe back in charge as Chief Executive Officer, at once."), ("AAPL: sold new shares privately", "Open the filing to read the details.")]


def test_holdings_count_and_two_kinds_of_shares_are_told_once(sec, monkeypatch):
    broker.configure(on=True)
    monkeypatch.setattr(broker, "accounts", lambda: [{}])
    monkeypatch.setattr(broker, "positions", lambda a: [{"symbol": "GOOG"}, {"symbol": "GOOGL"}, {"symbol": "NVDA240621C00900000"}, {"symbol": "0700.HK"}])
    assert announcements.companies() == {"AAPL", "GOOG", "GOOGL", "NVDA"}
    alerts.save({"kind": "filing"})
    sec.round()
    sec.file("GOOG", "2.02")
    assert len(sec.round()) == 1

    def away(*_):
        raise TraderError("OpenD isn't running")
    monkeypatch.setattr(broker, "accounts", away)
    monkeypatch.setattr(announcements, "_held", (float("-inf"), set()))
    assert "GOOG" in announcements.companies()  # as last seen


def test_after_a_gap_and_when_first_followed(sec):
    alerts.save({"kind": "filing"})
    sec.round()
    sec.now += 3 * 86400
    sec.file("AAPL", "2.02", ago=2 * 86400)
    sec.file("NVDA", "2.02", ago=60)
    db.run("INSERT INTO watchlist VALUES('NVDA','NVIDIA',9)")
    [(title, text)] = sec.round()
    assert title == "AAPL: new results" and text.startswith("Filed on 07 Mar, New York time.")


def test_the_sec_is_asked_seldom_and_only_with_an_alert(sec):
    announcements.tick()
    assert not sec.asked
    a = alerts.save({"kind": "filing"})
    sec.round()
    n = len(sec.asked)
    sec.round(wait=100)
    assert len(sec.asked) == n
    sec.now = pd.Timestamp("2024-03-09 12:00", tz="UTC").timestamp()  # a Saturday
    sec.round()
    n = len(sec.asked)
    sec.round(wait=1800)
    assert len(sec.asked) == n
    alerts.switch(a["id"], False)
    announcements.tick()
    assert not db.rows("SELECT * FROM announcement_watch")


def test_problems_are_shown(sec):
    alerts.save({"kind": "filing"})
    sec.round()
    sec.down = True
    sec.round()
    assert "Couldn't reach" in alerts.listing()[0]["problem"]
    sec.down = False
    sec.round()
    assert alerts.listing()[0]["problem"] is None
    filings.set_contact("")
    sec.round()
    assert "contact email" in alerts.listing()[0]["problem"]
    with pytest.raises(TraderError, match="contact email"):
        alerts.save({"kind": "filing"})


def test_the_assistant_can_set_one(sec):
    r, failed = tools.call("create_alert", {"filings": ["results", "trouble"]}, lambda e: None)
    assert not failed and r["tells_when"] == "Filings by US companies you hold or watch: results, signs of trouble"
