"""The news review: a cheap model filters, a strong one studies the finalists, within a daily limit."""
import json

import pandas as pd
import pytest
from conftest import bars
from fastapi.testclient import TestClient
from test_ai import claude, gemini, server  # noqa: F401
from test_notes import story, use

from trader import alerts, broker, company, db, highlights, ideas, keys, market, notes
from trader.ai import chat, review, spend
from trader.ai.providers import Turn
from trader.app import app
from trader.errors import TraderError

NOW = pd.Timestamp("2026-06-10 15:00", tz="UTC").timestamp()


class Prices:
    """Daily bars with a range of 2%, and quarter-hour bars at 100 until the news and at `after` since."""

    def __init__(self):
        self.after, self.news, self.end = 100.5, NOW - 3600, NOW

    def candles(self, symbol, interval):
        info = market.Instrument(symbol, f"{symbol} Inc", "USD", "UTC", "stock", "T", "")
        if symbol == "NONE":
            raise TraderError("No data for NONE.")
        if interval == "1d":
            daily = [(100, 101, 99, 100)] * 40
            return bars([*daily[:-1], (100, 101, 99, self.after if self.end > self.news else 100)], pd.Timestamp(self.end, unit="s").normalize() - pd.Timedelta(days=39)), info
        n = 200
        frame = bars([(100,) * 4] * n, pd.Timestamp(self.end, unit="s") - pd.Timedelta(minutes=15) * n, "15min")
        frame.loc[frame.index >= pd.Timestamp(self.news, unit="s", tz="UTC"), :] = self.after
        return frame, info


@pytest.fixture
def prices(monkeypatch):
    p = Prices()
    monkeypatch.setattr(market, "candles", p.candles)
    monkeypatch.setattr(db, "now", lambda: NOW)
    monkeypatch.setattr(review.news.web, "get", lambda url, *a, **k: b"<p>" + b"The company raised its forecast a lot. " * 9 + b"</p>")
    monkeypatch.setattr(company, "next_report", lambda s: {"day": "2026-06-15", "estimate": False})
    keys.save("anthropic", "sk-ant-test-key")
    return p


def headline(title="Chip sales jump", kind="markets", age=3600):
    n = story(title)
    db.run("UPDATE news SET published=?, kind=? WHERE id=?", (NOW - age, kind, n))
    db.set_setting("news_at", NOW)
    return n


def pick(n, i="p", **kw):
    return {"title": "X raised its forecast", "why": "Profit rises.", "news_ids": [n], "symbols": ["X"], "strength": 4, "study": True, **kw}


def picks(*found):
    return claude([use("pick_highlights", highlights=list(found))], "tool_use")


def idea(n, **kw):
    return use("save_idea", **{**dict(symbol="X", direction="long", title="Buy X", thesis="t", risk="r", horizon="weeks", strength="fair", stop=95, target=110, news_ids=[n]), **kw})


def test_cheap_model_filters_and_strong_one_studies_only_the_finalists(server, prices):  # noqa: F811
    a, b = headline("one"), headline("two")
    server.replies = [picks(pick(b, title="Small thing", strength=2, study=False), pick(a)), claude([idea(a)], "tool_use")]
    assert review.run("anthropic", notify=True) == {"highlights": 2, "ideas": 1, "notes": 0}
    first, second = (r[2] for r in server.requests)
    assert (first["model"], second["model"]) == ("claude-haiku-5-5", "claude-opus-5-6")
    assert "one" in json.dumps(first["messages"]) and "raised its forecast a lot" in json.dumps(second["messages"])
    assert {t["name"] for t in second["tools"]} == {"read_story", "get_prices", "get_company", "save_idea", "save_note", "pass_on"}  # nothing that trades
    assert '\\"change_percent\\": 0.5' in json.dumps(second["messages"])
    made = ideas.listing()
    assert made["ideas"][0]["origin"] == "news" and "Up 0.5% since the news" in made["ideas"][0]["since_news"] and made["news_record"]["count"] == 1
    top, other = review.status()["items"]
    assert (top["state"], top["idea_id"], other["state"]) == ("idea", made["ideas"][0]["id"], "listed")
    e = alerts.events()[0]
    assert e["title"] == "2 news highlights and 1 trade idea to look at" and e["kind"] == "highlights"
    assert broker.tickets("waiting") == [] and db.rows("SELECT * FROM orders") == []
    assert review.run("anthropic") == {"highlights": 0, "ideas": 0, "notes": 0} and len(server.requests) == 2  # nothing new, so nothing is asked


def test_study_gets_the_background_and_the_record_of_news_ideas(server, prices):  # noqa: F811
    ideas.save("X", "long", "from the chat", "t", "r", "weeks", "fair", 90, 120, [], ["fact"])
    n = headline()
    server.replies = [picks(pick(n)), claude([use("pass_on", reason="r")], "tool_use")]
    review.run("anthropic")
    sent = json.loads(server.requests[1][2]["messages"][0]["content"][0]["text"].removeprefix("<gathered>").removesuffix("</gathered>"))
    assert sent["background"] == {"X": {"next_results": {"day": "2026-06-15", "in_days": 5, "is": "announced"}}}  # no Brain here, so nothing from it
    assert sent["record_of_earlier_ideas"] == {}  # ideas from the chat don't count for the news


def test_at_most_three_are_studied_and_a_problem_with_one_leaves_the_rest(server, prices):  # noqa: F811
    ids = [headline(f"story {i}") for i in range(5)]
    server.replies = [picks(*(pick(n, title=f"H{i}", strength=5 - i % 5) for i, n in enumerate(ids))), claude([], "refusal"),
                      claude([use("save_note", name="X", symbol="X", view="watch", reason="Unclear.", news_ids=[ids[1]])], "tool_use"),
                      claude([use("pass_on", reason="Old news.")], "tool_use")]
    assert review.run("anthropic") == {"highlights": 5, "ideas": 0, "notes": 1}
    assert [i["state"] for i in review.status()["items"]] == ["problem", "note", "passed", "listed", "listed"]
    assert notes.listing()["items"][0]["view"] == "watch" and not server.replies


@pytest.mark.parametrize("after,change,said", [
    (106, {}, "half or more"), (104, {"target": 130}, "normal day"), (100.5, {"news_ids": [99]}, "Cite the story"), (100.5, {"stop": 120}, "stop must be"),
    (100.5, {"symbol": "NONE"}, "No data")])
def test_ideas_that_break_a_rule_are_refused(server, prices, after, change, said):  # noqa: F811
    prices.after, n = after, headline()
    server.replies = [picks(pick(n)), claude([idea(n, **change)], "tool_use"), claude([use("pass_on", reason="Priced in.")], "tool_use")]
    review.run("anthropic")
    assert said in json.dumps(server.requests[2][2]["messages"][-1])
    assert not ideas.listing()["ideas"] and review.status()["items"][0]["state"] == "passed"


def test_forum_posts_and_repeated_ideas_are_refused(server, prices):  # noqa: F811
    n = headline(kind="forum")
    server.replies = [picks(pick(n)), claude([idea(n)], "tool_use"), claude([use("pass_on", reason="r")], "tool_use")]
    review.run("anthropic")
    assert "Forum posts alone" in json.dumps(server.requests[2][2]["messages"][-1])
    ideas.save("X", "long", "t", "t", "r", "weeks", "fair", 95, 110, [], ["fact"])
    m = headline("more")
    server.replies = [picks(pick(m)), claude([idea(m, stop=94)], "tool_use"), claude([use("pass_on", reason="r")], "tool_use")]
    review.run("anthropic")
    assert "already is a recent long idea" in json.dumps(server.requests[5][2]["messages"][-1])


def test_price_since_the_news(prices):
    prices.after = 98
    s = highlights.since("X", prices.news)
    assert (s.before, s.now, s.traded) == (100, 98, True) and s.normal == pytest.approx(2, abs=0.2) and s.describe().startswith("Down 2.0%")
    highlights.check_not_moved(s, "long", 110)  # it moved the other way, so nothing is used up
    with pytest.raises(TraderError, match="priced in"):
        highlights.check_not_moved(s, "short", 97)
    prices.end = prices.news - 600  # the exchange closed before the story
    s = highlights.since("X", prices.news)
    assert not s.traded and s.change == 0 and "No trading since" in s.describe()
    prices.end = NOW - 9 * 86400
    with pytest.raises(TraderError, match="hasn't traded"):
        highlights.since("X", prices.news)


def test_price_since_the_news_from_daily_bars_when_there_are_no_others(prices, monkeypatch):
    def daily_only(symbol, interval):
        if interval != "1d":
            raise TraderError("No 15m data.")
        return prices.candles(symbol, interval)
    prices.after = 103
    monkeypatch.setattr(market, "candles", daily_only)
    s = highlights.since("X", prices.news)
    assert (s.before, s.now, s.traded) == (100, 103, True)


def test_filter_gets_to_correct_itself(server, prices):  # noqa: F811
    n = headline()
    server.replies = [claude([{"type": "text", "text": "Nothing much."}], "end_turn"), picks(pick(999)), picks(pick(n, study=False))]
    assert review.run("anthropic")["highlights"] == 1
    assert "not in the headlines" in json.dumps(server.requests[2][2]["messages"][-1])
    headline("again")
    server.replies = [claude([{"type": "text", "text": "No."}], "end_turn")] * 3
    with pytest.raises(TraderError, match="usable answer"):
        review.run("anthropic")
    assert len(review.fresh_stories()) == 1  # still there for the next try


# ---- Spending ----

def test_cost_of_a_request():
    use_ = {"model": "claude-opus-5-6", "input": 1000, "cached": 10_000, "written": 2000, "output": 500}
    assert spend.cost(use_) == pytest.approx((1000 * 4 + 10_000 * 0.2 + 2000 * 5 + 500 * 20) / 1e6)
    assert spend.price("claude-haiku-5-5", 200_000)[0] == 0.5 and spend.price("something-new") == spend.HIGHEST


class Costly:
    """Answers with as many tokens as it may, or fails."""

    def __init__(self, problem=None):
        self.asked, self.problem = [], problem

    def stream(self, model, system, tools, history, must_call, max_tokens):
        self.asked.append(max_tokens)
        if self.problem:
            raise self.problem
        yield Turn(message={}, stop="tools", usage=[{"model": model, "input": 100, "cached": 0, "written": 0, "output": max_tokens}])


def test_daily_limit_holds_even_when_replies_are_as_long_as_they_may_be(monkeypatch):
    p, clock = Costly(), [NOW]
    monkeypatch.setattr(db, "now", lambda: clock[0])
    spend.set_limit(0.4)
    with pytest.raises(spend.LimitReached):
        for _ in range(50):
            spend.ask(p, "claude-opus-5-6", "s", [], [])
    assert 0.3 < spend.today() <= spend.limit() and p.asked[-1] < p.asked[0]
    before = len(p.asked)
    with pytest.raises(spend.LimitReached):
        spend.ask(p, "claude-opus-5-6", "s", [], [])
    assert len(p.asked) == before
    clock[0] += 86400
    spend.ask(p, "claude-opus-5-6", "s", [], [])


def test_requests_turned_away_cost_nothing_but_broken_ones_count():
    away = TraderError("busy")
    away.unbilled = True
    for problem, costs in ((away, False), (TraderError("lost the connection"), True)):
        with pytest.raises(TraderError):
            spend.ask(Costly(problem), "claude-opus-5-6", "s", [], [])
        assert (spend.today() > 0) == costs


def test_rate_limit_from_the_server_is_not_counted(server, prices):  # noqa: F811
    headline()
    server.replies = [(400, "application/json", json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": "x"}}))]
    with pytest.raises(TraderError):
        review.run("anthropic")
    assert spend.today() == 0


def test_finalists_wait_when_the_limit_is_reached(server, prices):  # noqa: F811
    spend.set_limit(0.06)  # enough for the filter only
    n = headline()
    server.replies = [picks(pick(n))]
    review.run("anthropic")
    s = review.status()
    assert s["items"][0]["state"] == "limit" and 0 < s["spent"] < 0.06 and len(server.requests) == 1


# ---- By itself ----

def test_automatic_review_waits_and_reports_problems(prices, monkeypatch):
    calls, clock = [], [NOW]
    monkeypatch.setattr(db, "now", lambda: clock[0])

    def run(p, notify):
        calls.append(notify)
        raise TraderError("Quota reached")
    monkeypatch.setattr(review, "run", run)
    review.tick()
    review.set_auto(3, "anthropic")
    review.tick()
    clock[0] += 2 * 3600
    review.tick()
    assert calls == [True] and review.status()["error"] == "Quota reached" and review.status()["hours"] == 3
    clock[0] += 3601
    review.tick()
    assert len(calls) == 2
    db.set_setting("notes_auto", {"on": True, "provider": "anthropic", "tried": 0})  # as saved by an earlier version
    assert review.status()["hours"] == 6
    review.set_auto(0, "anthropic")
    clock[0] += 86400
    review.tick()
    assert len(calls) == 2


def test_settings_over_the_api(prices):
    c = TestClient(app, base_url="http://127.0.0.1:8787")
    assert c.put("/api/review/limit", json={"dollars": 0}).status_code == 422
    assert c.put("/api/review/limit", json={"dollars": 2}).json()["limit"] == 2
    assert c.put("/api/review/auto", json={"hours": 2, "provider": "anthropic"}).status_code == 400
    assert c.put("/api/review/auto", json={"hours": 1, "provider": "anthropic"}).json()["hours"] == 1
    assert c.put("/api/ai/anthropic/filter", json={"model": "claude-sonnet-5-6"}).json()[0]["filter"] == "claude-sonnet-5-6"
    assert review.filter_model("anthropic") == "claude-sonnet-5-6"


def test_gemini_filter_is_the_smallest_model_the_key_can_use(server, prices, monkeypatch):  # noqa: F811
    keys.save("gemini", "gemini-test-key")
    db.set_setting("model_gemini", "gemini-9-pro")
    monkeypatch.setattr(chat.PROVIDERS["gemini"], "models", lambda self: [{"id": i} for i in ("gemini-9-pro", "gemini-9-flash", "gemini-8-flash-lite", "gemini-9-flash-lite")])
    n = headline()
    server.replies = [gemini({"functionCall": {"name": "pick_highlights", "args": {"highlights": [pick(n)]}, "id": "c1"}}),
                      gemini({"functionCall": {"name": "pass_on", "args": {"reason": "r"}, "id": "c2"}})]
    assert review.run("gemini")["highlights"] == 1
    assert "gemini-9-flash-lite" in server.requests[0][0] and "gemini-9-pro" in server.requests[1][0]
    assert spend.today() > 0
