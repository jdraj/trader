import json

import pytest
from conftest import bars
from test_ai import claude, server  # noqa: F401

from trader import db, ideas, keys, market, notes, pyrunner
from trader.ai import chat, passes
from trader.errors import TraderError


@pytest.fixture
def prices(monkeypatch):
    data = {"X": 100.0, "SPY": 10.0, "Y": 50.0}
    monkeypatch.setattr(market, "candles", lambda s, i: (bars([(data[s],) * 4] * 3), market.Instrument(s, f"{s} Inc", "USD", "UTC", "stock", "T", "")))
    return data


def story(title="Chip sales jump"):
    db.set_setting("news_at", db.now())
    return db.run("INSERT INTO news(source,publisher,kind,title,url,summary,published) VALUES('bbc','BBC','markets',?,?,'s',?)", (title, f"https://a.example/{title}", db.now() - 60))


def use(tool, i="a", /, **kw):
    return {"type": "tool_use", "id": i, "name": tool, "input": kw}


NOTE = dict(symbol="X", name="X", view="good", reason="Demand is up.")


def test_notes_are_grouped_and_measured_from_when_the_view_began(prices):
    a, b = story("one"), story("two")
    notes.save("X", "X", "good", "r", [a], [])
    prices["X"] = 110.0
    notes.save("X", "X", "good", "again", [b], [])
    prices["X"] = 120.0
    notes.save("Gold", None, "watch", "r", [a], [])
    items = {i["key"]: i for i in notes.listing()["items"]}
    assert items["X"]["change"] == pytest.approx(20) and len(items["X"]["notes"]) == 2 and items["Gold"]["change"] is None
    notes.save("X", "X", "avoid", "turned", [a], [])
    x = next(i for i in notes.listing()["items"] if i["key"] == "X")
    assert (x["view"], x["change"]) == ("avoid", 0)
    for bad in ((["X", "X", "avoid", "turned", [a], []]), (["X", "X", "good", "r", [99], []]), (["X", "X", "good", "r", [], []])):
        with pytest.raises(TraderError):
            notes.save(*bad)


def test_review_reads_new_headlines_once(server, prices):  # noqa: F811
    keys.save("anthropic", "sk-ant-test-key")
    n = story()
    server.replies = [claude([use("save_note", **NOTE, news_ids=[n]), use("save_note", "b", **{**NOTE, "symbol": "Y"}, news_ids=[99])], "tool_use"),
                      claude([use("save_note", **{**NOTE, "symbol": "Y"}, news_ids=[n]), use("finish", "b")], "tool_use")]
    assert passes.review_news("anthropic") == 2
    first = server.requests[0][2]
    assert "Chip sales jump" in json.dumps(first["messages"]) and {t["name"] for t in first["tools"]} == {
        "save_note", "read_story", "get_prices", "search_symbols", "finish"}
    assert "no story 99" in json.dumps(server.requests[1][2]["messages"][-1])
    assert passes.review_news("anthropic") == 0 and len(server.requests) == 2


REPLY = "**Long X**. Stop 90, target 120."
SAVE = dict(symbol="X", direction="long", title="t", thesis="t", risk="r", horizon="weeks", strength="fair", stop=90, target=120, other_evidence=["Buy-backs"])


def test_idea_only_written_in_the_reply_is_saved(server, prices):  # noqa: F811
    keys.save("anthropic", "sk-ant-test-key")
    server.replies = [claude([{"type": "text", "text": REPLY}], "end_turn"), claude([use("save_idea", **SAVE), use("finish", "b")], "tool_use")]
    events = list(chat.send("find ideas", "anthropic", None, {}, want_ideas=True))
    assert {"type": "refresh", "what": "ideas"} in events and events[-1]["type"] == "done"
    assert REPLY in server.requests[1][2]["messages"][0]["content"][0]["text"]
    assert ideas.listing()["ideas"][0]["symbol"] == "X"
    c = chat.get(events[0]["id"])
    assert c["view"][1]["saved"] and len(c["history"]) == 2  # the extra pass stays out of the conversation


def test_older_reply_can_be_saved(server, prices):  # noqa: F811
    keys.save("anthropic", "sk-ant-test-key")
    server.replies = [claude([{"type": "text", "text": REPLY}], "end_turn"), claude([use("save_idea", **SAVE)], "tool_use"), claude([use("finish")], "tool_use")]
    chat_id = list(chat.send("hi", "anthropic", None, {}))[0]["id"]
    assert not ideas.listing()["ideas"]
    assert chat.file_reply(chat_id, REPLY) == ["save_idea"] and chat.get(chat_id)["view"][1]["saved"]
    with pytest.raises(TraderError):
        chat.file_reply(chat_id, "hi")


def test_automatic_review_waits_and_reports_problems(prices, monkeypatch):
    calls = []

    def review(p):
        calls.append(p)
        raise TraderError("Quota reached")
    monkeypatch.setattr(passes, "review_news", review)
    keys.save("gemini", "k" * 20)
    passes.tick()
    passes.set_auto(True, "gemini")
    passes.tick()
    passes.tick()
    assert calls == ["gemini"] and notes.listing()["error"] == "Quota reached"


@pytest.mark.parametrize("line", ["import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/')", "import subprocess; subprocess.run(['true'])",
                                  "import os; os.system('true')", "open('/tmp/trader-x', 'w')", "import sqlite3; sqlite3.connect(':memory:')",
                                  "import os; os.open('/tmp/trader-x', os.O_WRONLY | os.O_CREAT)", "import ctypes, os; ctypes.CDLL('kernel32' if os.name == 'nt' else None)"])
def test_strategy_code_cannot_reach_out(line):
    code = f"def signals(df, ta):\n    {line}\n    return df.close > 0, df.close < 0"
    with pytest.raises(TraderError, match="can't use|refused|PermissionError|URLError"):
        pyrunner.run_code(code, bars([(1, 1, 1, 1)] * 60))


def test_gemini_is_made_to_use_a_tool(server, prices):  # noqa: F811
    from test_ai import gemini
    keys.save("gemini", "gemini-test-key")
    db.set_setting("model_gemini", "gemini-test")
    server.replies = [gemini({"functionCall": {"name": "save_idea", "args": SAVE, "id": "c1"}}, {"functionCall": {"name": "finish", "args": {}, "id": "c2"}})]
    assert passes.file_reply("gemini", REPLY) == ["save_idea"]
    assert server.requests[0][2]["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"


def test_refused_idea_is_reported(server, prices):  # noqa: F811
    keys.save("anthropic", "sk-ant-test-key")
    wrong = use("save_idea", **{**SAVE, "stop": 130})
    server.replies = [claude([{"type": "text", "text": REPLY}], "end_turn"), claude([wrong, use("finish", "b")], "tool_use"), claude([use("finish")], "tool_use")]
    events = list(chat.send("find ideas", "anthropic", None, {}, want_ideas=True))
    step = next(e for e in events if e.get("name") == "file_reply" and e["state"] == "done")
    assert step["failed"] and "Nothing was saved" in step["detail"] and not step["saved"] and events[-1]["type"] == "done"
