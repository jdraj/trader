"""Qwen through its Anthropic-style address, and the token tracker."""
import json

import pytest
from fastapi.testclient import TestClient
from test_ai import claude, gemini, server, talk  # noqa: F401

from trader import db, keys
from trader.ai import chat, spend, usage
from trader.app import app
from trader.errors import TraderError

LOOK = {"type": "tool_use", "id": "t1", "name": "list_simulation_accounts", "input": {}}
THOUGHT = {"type": "thinking", "signature": "sig"}


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8787")


def refused(status, message):
    return status, "application/json", json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": message}})


def test_qwen_answers_with_tools_and_its_thinking_is_limited(server):  # noqa: F811
    keys.save("qwen", "sk-ws-test-key")
    server.replies = [claude([THOUGHT, LOOK], "tool_use"), claude([{"type": "text", "text": "None."}], "end_turn")]
    events = talk("accounts?", "qwen")
    assert events[-1]["model"] == "qwen4-max" and "".join(e["text"] for e in events if e["type"] == "text").strip() == "None."
    (path, headers, first), (_, _, second) = server.requests
    assert path == "/apps/anthropic/v1/messages" and headers["Authorization"] == "Bearer sk-ws-test-key"
    assert "fallbacks" not in first and first["thinking"]["type"] == "enabled"
    assert first["thinking"]["budget_tokens"] < first["max_tokens"] and first["thinking"]["budget_tokens"] + first["max_tokens"] == 32_000
    assert first["system"][0]["cache_control"] and first["messages"][-1]["content"][-1]["cache_control"] and second["messages"][-1]["content"][-1]["cache_control"]
    assert second["messages"][1]["content"][0]["signature"] == "sig"  # thinking goes back with the tool's result
    assert "cache_control" not in json.dumps(second["messages"][:-1]) + json.dumps(chat.get(events[0]["id"])["history"])


def test_a_qwen_key_is_tried_before_it_is_saved(server, client):  # noqa: F811
    server.replies = [refused(401, "Incorrect API key provided.")]
    bad = client.put("/api/ai/qwen/key", json={"key": "sk-ws-wrong-key"})
    assert bad.status_code == 400 and "Singapore" in bad.text and keys.get("qwen") is None
    assert "Token Plan" in client.put("/api/ai/qwen/key", json={"key": "sk-sp-plan-key-1"}).text and len(server.requests) == 1  # never sent
    message = {"id": "m", "type": "message", "role": "assistant", "model": "qwen3.8-flash", "content": [], "stop_reason": "end_turn", "usage": {"input_tokens": 9, "output_tokens": 1}}
    server.replies = [(200, "application/json", json.dumps(message))]
    qwen = next(p for p in client.put("/api/ai/qwen/key", json={"key": "sk-ws-good-key"}).json() if p["id"] == "qwen")
    assert qwen["stored_in"] and (qwen["model"], qwen["filter"]) == ("qwen4-max", "qwen3.8-flash")
    assert [m["id"] for m in client.get("/api/ai/qwen/models").json()] == ["qwen4-max", "qwen3.8-max", "qwen3.8-flash"]


def test_used_up_free_tokens_are_explained(server):  # noqa: F811
    keys.save("qwen", "sk-ws-test-key")
    server.replies = [refused(403, "The free tier of the model has been exhausted.")]
    with pytest.raises(TraderError, match="free tokens.*used up"):
        talk("hi", "qwen")


def test_qwen_prices():
    # input, output and cached input from Qwen Cloud's price list
    for model, into, out, cached in (("qwen4-max", 1.5, 4.5, 0.075), ("qwen3.8-max", 2, 6, 0.25), ("qwen3.8-flash", 0.15, 0.47, 0.016)):
        found = spend.price(model)
        assert found[:2] == (into, out) and found[0] * found[2] == pytest.approx(cached, abs=0.0001)


def test_the_tracker_counts_answers_requests_and_failures(server, client, monkeypatch):  # noqa: F811
    assert client.get("/api/ai/usage").json()["since"] is None
    keys.save("qwen", "sk-ws-test-key")
    keys.save("gemini", "gemini-test-key")
    db.set_setting("model_gemini", "gemini-9-flash")
    text = lambda t: claude([{"type": "text", "text": t}], "end_turn")
    server.replies = [claude([LOOK], "tool_use"), text("None."), text("Hi"), gemini({"text": "Hi"}), refused(400, "Bad.")]
    talk("accounts?", "qwen")
    talk("hello", "qwen")
    talk("hello", "gemini")
    with pytest.raises(TraderError):
        talk("again", "qwen")
    rows = {r["model"]: r for r in client.get("/api/ai/usage?days=1").json()["rows"]}
    q = rows["qwen4-max"]
    assert (q["work"], q["tasks"], q["requests"], q["failed"], q["input"], q["output"]) == ("chat", 2, 3, 1, 30, 15)
    assert q["cost"] == pytest.approx((30 * 1.5 + 15 * 4.5) / 1e6) and q["seconds"] > 0
    assert (rows["gemini-9-flash"]["input"], rows["gemini-9-flash"]["output"], rows["gemini-9-flash"]["tasks"]) == (7, 3, 1)
    now = db.now()
    monkeypatch.setattr(db, "now", lambda: now + 2 * 86400)
    assert client.get("/api/ai/usage?days=1").json()["rows"] == [] and len(client.get("/api/ai/usage?days=0").json()["rows"]) == 2


def test_the_news_filter_and_the_studies_are_counted_apart(server):  # noqa: F811
    keys.save("qwen", "sk-ws-test-key")
    server.replies = [claude([{"type": "text", "text": "a"}], "end_turn"), claude([{"type": "text", "text": "b"}], "end_turn")]
    filtering = chat.provider_for("qwen", "news_filter")
    for p, model in ((filtering, "qwen3.8-flash"), (filtering.on("news_study"), "qwen4-max")):
        spend.ask(p, model, "s", [], [p.user("x")])
    assert {(r["work"], r["model"], r["tasks"]) for r in usage.report()["rows"]} == {("news_filter", "qwen3.8-flash", 1), ("news_study", "qwen4-max", 1)}
