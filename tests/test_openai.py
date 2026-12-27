"""ChatGPT: runs the real OpenAI SDK against a local stand-in for its server."""
import json

import pytest
from fastapi.testclient import TestClient
from test_ai import Server, talk

from trader import db, keys
from trader.ai import chat, passes, spend, usage
from trader.app import app
from trader.errors import TraderError

THOUGHT = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "secret=="}


@pytest.fixture
def server(monkeypatch):
    s = Server()
    monkeypatch.setenv("OPENAI_BASE_URL", s.url + "/v1")
    keys.save("openai", "sk-test-key")
    yield s
    s.http.shutdown()


def call(name, n, **args):
    return {"type": "function_call", "id": f"fc_{n}", "call_id": f"call_{n}", "name": name, "arguments": json.dumps(args), "status": "completed"}


def words(text):
    return {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": text, "annotations": []}]}


def gpt(*items, status="completed", reason=None, error=None, cached=0, written=0):
    events = []
    for i, item in enumerate(items):
        if item["type"] == "message":
            events.append({"type": "response.output_text.delta", "delta": item["content"][0]["text"], "output_index": i, "content_index": 0, "item_id": item["id"], "logprobs": []})
        events.append({"type": "response.output_item.done", "output_index": i, "item": item})
    response = {"id": "resp_1", "object": "response", "created_at": 1, "model": "m", "status": status, "output": list(items), "error": error, "parallel_tool_calls": True,
                "tool_choice": "auto", "tools": [], "incomplete_details": {"reason": reason} if reason else None,
                "usage": {"input_tokens": 100, "input_tokens_details": {"cached_tokens": cached, "cache_write_tokens": written}, "output_tokens": 20,
                          "output_tokens_details": {"reasoning_tokens": 5}, "total_tokens": 120}}
    events.append({"type": f"response.{status}", "response": response})
    return 200, "text/event-stream", "".join(f"event: {e['type']}\ndata: {json.dumps({**e, 'sequence_number': n})}\n\n" for n, e in enumerate(events))


def refused(status, code, message="No."):
    return status, "application/json", json.dumps({"error": {"message": message, "type": "x", "param": None, "code": code}})


def test_tools_run_and_the_reasoning_goes_back(server):
    server.replies = [gpt(THOUGHT, call("list_simulation_accounts", 1), call("get_prices", 2, symbol="DEMO:TREND", bars=9999)), gpt(words("None.")), gpt(words("Hi"))]
    events = talk("accounts?", "openai")
    assert [e["failed"] for e in events if e.get("state") == "done"] == [False, True] and events[-1]["model"] == "gpt-6.2-sol"
    path, headers, first = server.requests[0]
    assert path == "/v1/responses" and "Bearer sk-test-key" in headers.values()
    assert first["store"] is False and first["tool_choice"] == "auto" and first["max_output_tokens"] == 32_000 and first["tools"][0]["strict"] is False
    items = server.requests[1][2]["input"]
    assert items[1]["encrypted_content"] == "secret==" and [i["type"] for i in items[1:]] == ["reasoning", "function_call", "function_call", "function_call_output", "function_call_output"]
    assert [i["call_id"] for i in items[4:]] == ["call_1", "call_2"]
    talk("hello", "openai", events[0]["id"])
    third = server.requests[2][2]["input"]
    assert third[:6] == items and len(third) == 8
    db.run("UPDATE chats SET setup='old'")  # as after an update of the app
    server.replies = [gpt(words("Hi"))]
    talk("again", "openai", events[0]["id"])
    assert "reasoning" not in json.dumps([i.get("type") for i in server.requests[3][2]["input"]]) and "fc_1" not in json.dumps(server.requests[3][2]["input"])


def test_a_call_that_was_cut_off_is_not_run(server):
    half = {**call("create_simulation_account", 1), "arguments": '{"name": "X'}
    server.replies = [gpt(half, status="incomplete", reason="max_output_tokens"), gpt(words("Sorry."))]
    talk("make an account", "openai")
    assert db.row("SELECT COUNT(*) AS n FROM accounts")["n"] == 0 and "cut off" in server.requests[1][2]["input"][-1]["output"]


@pytest.mark.parametrize("reply,text", [
    (refused(401, "invalid_api_key"), "rejected the API key"), (refused(429, "insufficient_quota"), "no API credit"), (refused(404, "model_not_found"), "can't use that model"),
    (refused(400, "invalid_prompt", "Your prompt was flagged as potentially violating our usage policy."), "usage rules"), (refused(400, "invalid_prompt", "Bad item."), "Bad item"),
    (gpt(status="failed", error={"code": "server_error", "message": "Broke."}), "Broke")])
def test_problems_are_explained(server, monkeypatch, reply, text):
    monkeypatch.setattr("openai._base_client.BaseClient._calculate_retry_timeout", lambda *a, **k: 0)
    server.replies = [reply] * 3
    with pytest.raises(TraderError, match=text):
        talk("hi", "openai")


def test_refused_news_is_left_out(server, monkeypatch):
    monkeypatch.setattr("trader.news.search", lambda *a, **k: [{"id": 1, "title": "Headline 1", "publisher": "P", "symbols": [], "summary": "", "published": db.now(), "kind": "news", "url": "u"}])
    monkeypatch.setattr("trader.news.refresh_if_stale", lambda *a, **k: None)
    server.replies = [gpt(call("search_news", 1), call("list_simulation_accounts", 2)), refused(400, "invalid_prompt", "Flagged: usage policy."), gpt(words("Without it."))]
    events = talk("ideas?", "openai")
    before, after = (server.requests[n][2]["input"][-2:] for n in (1, 2))
    assert "Headline 1" in before[0]["output"] and "left_out" in after[0]["output"] and before[1] == after[1]
    assert events[-1]["note"].startswith("OpenAI's content filter refused")


def test_records_must_be_filed_with_a_tool(server, monkeypatch):
    monkeypatch.setattr("trader.news.search", lambda *a, **k: [])
    server.replies = [gpt(call("finish", 1))]
    assert passes.file_reply("openai", "Nothing.") == [] and server.requests[0][2]["tool_choice"] == "required"


def test_only_models_that_fit_are_offered(server):
    ids = ["gpt-4o", "gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-sol-2026-11-01", "gpt-realtime-3", "gpt-6-audio", "text-embedding-9", "gpt-5.4-mini"]
    replies = json.dumps({"object": "list", "data": [{"id": i, "object": "model", "created": n, "owned_by": "openai"} for n, i in enumerate(ids)]})
    server.http.RequestHandlerClass.do_GET = lambda self: self.answer(200, "application/json", replies)
    client = TestClient(app, base_url="http://127.0.0.1:8787")
    assert client.get("/api/ai/openai/models").json() == [
        {"id": "gpt-5.4-mini", "name": "GPT-5.4 Mini"}, {"id": "gpt-6.2-sol", "name": "GPT-6.2 Sol"}, {"id": "gpt-6-luna", "name": "GPT-6 Luna"}]
    saved = next(p for p in client.put("/api/ai/openai/key", json={"key": "sk-another-key"}).json() if p["id"] == "openai")
    assert (saved["model"], saved["filter"]) == ("gpt-6.2-sol", "gpt-6-luna") and keys.get("openai") == "sk-another-key"


def test_cost_counts_cached_and_long_requests(server):
    server.replies = [gpt(words("Hi"), cached=60, written=30)]
    talk("hi", "openai")
    row = usage.report()["rows"][0]
    assert (row["input"], row["cached"], row["written"], row["output"]) == (10, 60, 30, 20)
    assert row["cost"] == pytest.approx((10 * 2 + 60 * 0.1 + 30 * 2.5 + 20 * 10) / 1e6)
    for model, into, out, cached in (("gpt-6.3-astra", 8, 40, 0.4), ("gpt-6.2-sol", 2, 10, 0.1), ("gpt-6.1-terra", 1, 5, 0.05), ("gpt-6-luna", 0.1, 0.5, 0.01)):
        p = spend.price(model)
        assert p[:2] == (into, out) and p[0] * p[2] == pytest.approx(cached)
    assert spend.price("gpt-6.2-sol", 300_000)[:2] == (4, 15)
    assert chat.PROVIDERS["openai"].filter_model == "gpt-6-luna"
