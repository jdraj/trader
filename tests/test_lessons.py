"""Learning from finished trades: what is measured, what the AI may conclude, and what the assistant gets to see."""
import json

import pandas as pd
import pytest
from conftest import bars
from fastapi.testclient import TestClient
from test_ai import claude, server  # noqa: F401
from test_journal import HEAD, line
from test_notes import use

from trader import db, journal, keys, lessons, market, measures
from trader.ai import coach, tools
from trader.app import app

NOW = pd.Timestamp("2026-07-01 15:00", tz="UTC").timestamp()


@pytest.fixture
def prices(monkeypatch):
    """AAPL rises one dollar a day from 100, with a normal range of 2. 1 January is day 0."""
    def candles(symbol, interval):
        return bars([(100 + i, 101 + i, 99 + i, 100 + i) for i in range(182)], "2026-01-01", tz="America/New_York"), market.Instrument(symbol, symbol, "USD", "America/New_York", "stock", "T", "")
    monkeypatch.setattr(market, "candles", candles)
    monkeypatch.setattr(db, "now", lambda: NOW)
    keys.save("anthropic", "sk-ant-test-key")


def trades(n=12):
    """Even ones are bought at 11:00 and win, odd ones at 09:40 and lose."""
    out = ""
    for i in range(n):
        d, price = pd.Timestamp("2026-03-02") + pd.Timedelta(days=i * 3), 160 + i * 3
        early = i % 2
        out += line("Buy", "AAPL", 10, price, f"{d:%b %d, %Y} {'09:40' if early else '11:00'}:00 ET") + line("Sell", "AAPL", 10, price + (-5 - i / 10 if early else 5 + i / 10), f"{d + pd.Timedelta(days=1):%b %d, %Y} 11:00:00 ET")
    journal.import_file(HEAD + out, "real")


def test_measures_use_only_what_was_known(prices):
    trades(1)
    t = journal.finished("real")[0]
    assert measures.fill([t]) == 1 and measures.fill([t]) == 0
    m = journal.report("real")["trades"][0]["measured"]
    # Bought at 160 on day 60. The day before closed at 159, five days back at 155, and the 50-day average was 134.5.
    assert m["move_before"] == pytest.approx(2.5, abs=0.01) and m["trend"] == pytest.approx(100 * (160 / 134.5 - 1), abs=0.01)
    assert m["best_percent"] == pytest.approx(3.12, abs=0.01) and m["worst_percent"] == 0 and m["after_percent"] == pytest.approx(100 * (171 / 165 - 1), abs=0.01)


def test_a_split_since_does_not_look_like_a_loss(prices):
    t = {"key": "m1", "symbol": "AAPL", "sign": 1, "opened": pd.Timestamp("2026-03-02 11:00", tz="America/New_York").timestamp(), "closed": pd.Timestamp("2026-03-03 11:00", tz="America/New_York").timestamp(),
         "first": 1600, "entry": 1600, "exit": 1650, "qty": 1}
    assert measures._measure(t)[0]["best_percent"] == pytest.approx(3.12, abs=0.01)
    put = {**t, "symbol": "AAPL260618P00160000", "first": 4, "entry": 4, "exit": 5}
    assert measures._measure(put)[0]["trend"] < 0 and "best_percent" not in measures._measure(put)[0]  # a put bets against this rise


def test_habits(prices):
    text = "".join(line("Buy", "AAPL", 10 if i < 5 else 40, 160, f"Mar {2 + i:02d}, 2026 11:00:00 ET") + line("Sell", "AAPL", 10 if i < 5 else 40, 150, f"Mar {2 + i:02d}, 2026 12:00:00 ET") for i in range(6))
    text += line("Buy", "MSFT", 10, 100, "Apr 10, 2026 11:00:00 ET") + line("Buy", "MSFT", 10, 90, "Apr 11, 2026 11:00:00 ET") + line("Sell", "MSFT", 20, 99, "Apr 12, 2026 11:00:00 ET")
    journal.import_file(HEAD + text, "real")
    t = journal.report("real")["trades"]
    assert t[0]["entry_names"] == [journal.ADDED] and t[1]["entry_names"] == [journal.AFTER_LOSS, journal.BIG] and t[-1]["entry_names"] == []


def review(verdicts, found, i="r1"):
    return claude([use("save_review", i, verdicts=[{"id": n, "verdict": v, "reason": "Because."} for n, v in verdicts], lessons=found)], "tool_use")


def test_review_saves_verdicts_and_lessons_with_live_evidence(server, prices):  # noqa: F811
    trades(24)
    every = [(n, "bad" if n % 2 else "good") for n in range(1, 25)]
    good = {"kind": "avoid", "text": "Skip the first hour", "group": "time:First hour", "trade_ids": []}
    server.replies = [review(every[:5], [good]), review(every, [{**good, "group": "time:Lunch"}], "r2"), review(every, [{**good, "group": None, "trade_ids": [1, 2]}], "r3")]
    c = TestClient(app, base_url="http://127.0.0.1:8787")
    r = c.post("/api/journal/review", json={"provider": "anthropic", "where": "real"})
    assert r.status_code == 400 and "usable review" in r.json()["error"] and not db.rows("SELECT * FROM journal_reviews")
    said = [json.dumps(x[2]["messages"][-1]) for x in server.requests[1:]]
    assert "one verdict for each" in said[0] and "no group time:Lunch" in said[1]
    server.replies = [review(every, [good])]
    assert c.post("/api/journal/review", json={"provider": "anthropic", "where": "real"}).json() == {"reviewed": 24, "lessons": 1, "left": 0}
    j = c.get("/api/journal").json()
    x = j["lessons"][0]
    assert (x["about"], x["trades"], x["win_rate"], x["clear"]) == ("First hour", 12, 0, True) and j["trades"][0]["verdict"] == "bad" and j["trades"][0]["why"] == "Because."
    # The user's own verdict counts over the AI's, and a removed lesson stays away.
    c.put("/api/journal/note", json={"key": j["trades"][0]["key"], "verdict": "good"})
    c.post("/api/journal/lessons", json={"where": "real", "kind": "do", "text": "Sleep on it"})
    c.delete(f"/api/journal/lessons/{x['id']}")
    j = c.get("/api/journal").json()
    assert j["trades"][0]["verdict"] == "good" and [y["text"] for y in j["lessons"]] == ["Sleep on it"]
    server.replies = [review([], [])]
    assert c.post("/api/journal/review", json={"provider": "anthropic", "where": "real"}).json()["reviewed"] == 0
    asked = json.loads(server.requests[-1][2]["messages"][0]["content"][0]["text"].removeprefix("<trades>").removesuffix("</trades>"))
    assert asked["removed_lessons"] == ["Skip the first hour"] and asked["users_own_lessons"] == ["Sleep on it"] and asked["reviewed_before"][0]["user_verdict"] == "good" and not asked["trades_to_review"]
    assert [y["text"] for y in lessons.listing("real")] == ["Sleep on it"]


def test_the_assistant_checks_the_record(prices):
    assert not {"check_my_history", "get_journal"} & {d["name"] for d in tools.definitions()}
    assert tools.call("check_my_history", {"symbol": "AAPL", "direction": "long"}, None)[1]
    trades(24)
    measures.fill(journal.finished("real"))
    lessons.save_review("real", [], [{"kind": "avoid", "text": "Skip the first hour", "about": "time:First hour", "keys": []}])
    assert {"check_my_history", "get_journal"} <= {d["name"] for d in tools.definitions()}
    r, bad = tools.call("check_my_history", {"symbol": "aapl", "direction": "long"}, None)
    mine = r["records"]["Real money"]
    assert not bad and list(r["records"]) == ["Real money"] and measures.WITH in r["entry_now"] and mine["lessons"] == [{"kind": "avoid", "text": "Skip the first hour", "written_by": "ai", "evidence": "clear"}]
    assert mine["trades_like_this"]["AAPL"]["trades"] == 24 and mine["trades_like_this"]["Middle of the day"]["won_percent"] == 100 and len(mine["last_time_in_this_symbol"]) == 3


def test_removing_a_file_forgets_what_was_learned_about_it(prices):
    trades(2)
    measures.fill(journal.finished("real"))
    lessons.save_review("real", [(journal.finished("real")[0], "good", "Fine.")], [])
    journal.remove_imported("real")
    assert not db.rows("SELECT * FROM journal_reviews") and not db.rows("SELECT * FROM journal_measures")


def test_the_daily_limit_holds(server, prices):  # noqa: F811
    from trader.ai import spend
    trades(4)
    spend.set_limit(0.01)
    with pytest.raises(spend.LimitReached, match="AI reviews"):
        coach.run("anthropic", "real")
    assert not server.requests and not coach.running()
