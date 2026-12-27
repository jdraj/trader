"""Runs the real Anthropic and Gemini SDKs against local stand-ins for their servers."""
import json
import os
import stat
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from trader import db, keys, paper, study
from trader.ai import chat, spend
from trader.ai.providers import stand_ins
from trader.app import app
from trader.errors import TraderError


class Server:
    def __init__(self):
        self.requests, self.replies = [], []
        outer = self

        self.models = []  # what Google says the key can use

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                text = json.dumps({"models": [{"name": f"models/{m}", "displayName": m, "supportedGenerationMethods": ["generateContent"]} for m in outer.models]})
                self.answer(200, "application/json", text)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, dict(self.headers), body))
                self.answer(*outer.replies.pop(0))

            def answer(self, status, kind, text):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(text.encode())))
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *a): pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def server(monkeypatch):
    s = Server()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", s.url)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", s.url)
    monkeypatch.setattr(chat.PROVIDERS["qwen"], "URL", s.url + "/apps/anthropic")
    yield s
    s.http.shutdown()


def claude(blocks, stop):
    ev = [("message_start", {"message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}})]
    for i, b in enumerate(blocks):
        if b["type"] == "text":
            start, delta = {"type": "text", "text": ""}, [{"type": "text_delta", "text": b["text"]}]
        elif b["type"] == "thinking":
            start, delta = {"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": b["signature"]}]
        else:
            start, delta = {**b, "input": {}}, [{"type": "input_json_delta", "partial_json": json.dumps(b["input"])}]
        ev += [("content_block_start", {"index": i, "content_block": start}), *(("content_block_delta", {"index": i, "delta": d}) for d in delta), ("content_block_stop", {"index": i})]
    ev += [("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}}), ("message_stop", {})]
    return 200, "text/event-stream", "".join(f"event: {n}\ndata: {json.dumps({'type': n, **d})}\n\n" for n, d in ev)


def gemini(*parts, finish="STOP"):
    chunk = {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": finish}], "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3}}
    return 200, "text/event-stream", f"data: {json.dumps(chunk)}\r\n\r\n"


def talk(text, provider, chat_id=None):
    return list(chat.send(text, provider, chat_id, {"symbol": "DEMO:TREND"}))


def test_claude_places_a_trade_and_history_is_replayed_unchanged(server):
    a = paper.create_account("Practice", "USD", 10_000)["id"]
    keys.save("anthropic", "sk-ant-test-key")
    order = {"account_id": a, "symbol": "DEMO:TREND", "side": "buy", "qty": 2}
    server.replies = [
        claude([{"type": "thinking", "signature": "sig=="}, {"type": "text", "text": "Buying."}, {"type": "tool_use", "id": "t1", "name": "place_simulated_order", "input": order}, {"type": "tool_use", "id": "t2", "name": "get_prices", "input": {"symbol": "DEMO:TREND", "bars": 9999}}], "tool_use"),
        claude([{"type": "text", "text": "Done."}], "end_turn"), claude([{"type": "text", "text": "Hi"}], "end_turn")]
    events = talk("buy 2", "anthropic")
    assert paper.account(a)["positions"][0]["qty"] == 2 and paper.orders(a)[0]["source"] == "ai"
    assert [e["failed"] for e in events if e.get("state") == "done"] == [False, True]
    assert {"type": "refresh", "what": "accounts"} in events and events[-1]["type"] == "done"
    path, headers, first = server.requests[0]
    assert path.startswith("/v1/messages") and any("sk-ant-test-key" in v for v in headers.values())
    assert first["model"] == "claude-opus-5-6" and first["fallbacks"] == "default"
    second = server.requests[1][2]["messages"]
    assert second[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig=="}
    assert [r["is_error"] for r in second[2]["content"]] == [False, True]
    talk("hello", "anthropic", events[0]["id"])
    third = server.requests[2][2]["messages"]
    assert third[:3] == second and len(third) == 5


def test_a_suggested_trade_stays_in_the_chat_as_a_card(server):
    a = paper.create_account("Practice", "USD", 10_000)["id"]
    keys.save("anthropic", "sk-ant-test-key")
    trade = {"symbol": "DEMO:TREND", "side": "buy", "stop_loss": 0.01, "take_profit": 1e6, "reason": "Test"}
    server.replies = [claude([{"type": "tool_use", "id": "t1", "name": "suggest_trade", "input": trade}], "tool_use"), claude([{"type": "text", "text": "Here it is."}], "end_turn")]
    events = talk("suggest a trade", "anthropic")
    card = next(e["card"] for e in events if e["type"] == "card")
    assert chat.get(events[0]["id"])["view"][-1]["cards"] == [card] and not paper.orders(a)


def test_gemini_tool_call_keeps_its_signature(server):
    keys.save("gemini", "gemini-test-key")
    db.set_setting("model_gemini", "gemini-test")
    call = {"functionCall": {"name": "list_simulation_accounts", "args": {}, "id": "c1"}, "thoughtSignature": "YWJjZA=="}
    server.replies = [gemini({"text": "Let me look."}, call), gemini({"text": "You have none."}), gemini({"text": "Hi"})]
    events = talk("accounts?", "gemini")
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Let me look.\n\nYou have none."
    second = server.requests[1][2]["contents"]
    assert second[1]["parts"][1]["thoughtSignature"] == "YWJjZA=="
    assert second[2]["parts"][0]["functionResponse"]["name"] == "list_simulation_accounts"
    declared = server.requests[0][2]["tools"][0]["functionDeclarations"]
    assert len(declared) == len(chat.tools.definitions())
    talk("hello", "gemini", events[0]["id"])
    assert server.requests[2][2]["contents"][:3] == second


BUSY = 503, "application/json", json.dumps({"error": {"code": 503, "message": "This model is currently experiencing high demand.", "status": "UNAVAILABLE"}})
QUOTA = 429, "application/json", json.dumps({"error": {"code": 429, "message": "Quota", "status": "RESOURCE_EXHAUSTED"}})
GEMINIS = ["gemini-flash-latest", "gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview", "gemini-4-carbon", "gemini-3.5-flash"]


def asked_models(server):
    return [path.split("/models/")[1].split(":")[0] for path, _, _ in server.requests]


@pytest.fixture
def busy_gemini(server):
    keys.save("gemini", "gemini-test-key")
    db.set_setting("model_gemini", "gemini-3.8-flash")
    server.models = GEMINIS
    return server


def test_another_gemini_answers_when_the_chosen_one_is_overloaded(busy_gemini):
    server = busy_gemini
    call = lambda i, sign: {"functionCall": {"name": "list_simulation_accounts", "args": {}, "id": i}, "thoughtSignature": sign}
    server.replies = [gemini(call("c1", "YWJjZA==")), BUSY, QUOTA, gemini(call("c2", "ZWZnaA==")), gemini({"text": "None."}), gemini({"text": "Hi"})]
    events = talk("accounts?", "gemini")
    # once it has switched, it stays there for the rest of the answer
    assert asked_models(server) == ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash"]
    assert events[-1]["note"] == "gemini-3.8-flash was overloaded, so gemini-3.5-flash answered." and events[-1]["model"] == "gemini-3.5-flash"
    signs = lambda n: [p["thoughtSignature"] for c in server.requests[n][2]["contents"] for p in c["parts"] if "thoughtSignature" in p]
    skip = "skip_thought_signature_validator"
    assert signs(1) == ["YWJjZA=="] and signs(3) == [skip] and signs(4) == [skip, "ZWZnaA=="]
    assert talk("hello", "gemini", events[0]["id"])[-1]["note"] is None
    assert asked_models(server)[-1] == "gemini-3.8-flash" and signs(5) == ["YWJjZA==", skip]


def test_a_reply_that_broke_off_is_not_started_again_by_another_model(busy_gemini):
    broken = json.loads(BUSY[2])
    status, kind, text = gemini({"text": "Buy"})
    busy_gemini.replies = [(status, kind, f"{text}data: {json.dumps(broken)}\r\n\r\n")]
    with pytest.raises(TraderError, match="503"):
        talk("hi", "gemini")
    assert len(busy_gemini.requests) == 1


def test_when_every_gemini_is_overloaded_it_says_so(busy_gemini):
    busy_gemini.replies = [BUSY] * 4
    with pytest.raises(TraderError, match="overloaded.*Try again") as e:
        talk("hi", "gemini")
    assert e.value.unbilled and asked_models(busy_gemini) == ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]


def test_a_quota_problem_does_not_switch_models(busy_gemini):
    busy_gemini.replies = [QUOTA]
    with pytest.raises(TraderError, match="quota"):
        talk("hi", "gemini")
    assert len(busy_gemini.requests) == 1


@pytest.mark.parametrize("model,expected", [
    ("gemini-3.1-pro-preview", ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]),
    ("gemini-flash-latest", ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]),
    ("gemini-3.5-flash-lite", []), ("gemini-5-unknown", ["gemini-3.5-flash-lite"]),
    ("gemini-4-carbon", ["gemini-3.1-pro-preview", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"])])
def test_a_stand_in_is_never_from_a_more_expensive_family(model, expected):
    assert stand_ins(model, GEMINIS) == expected
    assert all(spend.price(i) <= spend.price(model) for i in expected)


def test_chat_from_an_older_version_still_works(server):
    keys.save("anthropic", "sk-ant-test-key")
    server.replies = [claude([{"type": "thinking", "signature": "sig=="}, {"type": "text", "text": "Hi"}], "end_turn"), claude([{"type": "text", "text": "ok"}], "end_turn")]
    chat_id = talk("hello", "anthropic")[0]["id"]
    db.run("UPDATE chats SET setup=NULL")
    talk("again", "anthropic", chat_id)
    assert [b["type"] for b in server.requests[1][2]["messages"][1]["content"]] == ["text"]


def test_database_from_an_older_version_is_upgraded(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(db, "DATA_DIR", tmp_path / "old")
    (tmp_path / "old").mkdir()
    with sqlite3.connect(tmp_path / "old" / "trader.db") as c:
        c.execute("CREATE TABLE chats(id INTEGER PRIMARY KEY, title TEXT NOT NULL, provider TEXT NOT NULL, history TEXT NOT NULL, view TEXT NOT NULL, updated REAL NOT NULL)")
        c.execute("INSERT INTO chats VALUES(1,'t','anthropic','[]','[]',1)")
    assert chat.get(1)["setup"] is None


def test_analyzing_a_chart_sends_little_and_the_chat_goes_on_with_every_tool(server, monkeypatch):
    keys.save("anthropic", "sk-ant-test-key")
    monkeypatch.setattr(study.uuid, "uuid4", lambda: uuid.UUID(int=0xabcdef << 104))
    level = {"symbol": "DEMO:TREND", "interval": "1d", "study": "abcdef", "drawings": [{"id": "L1", "label": "Resistance"}]}
    server.replies = [claude([{"type": "thinking", "signature": "sig=="}, {"type": "tool_use", "id": "t1", "name": "draw_on_chart", "input": level}], "tool_use"),
                      claude([{"type": "text", "text": "**Trend**: up."}], "end_turn"), claude([{"type": "text", "text": "ok"}], "end_turn")]
    r = TestClient(app, base_url="http://127.0.0.1:8787").post("/api/chat", json={"text": "Analyze this chart", "provider": "anthropic", "analyze_bars": 150,
                                                                                  "screen": {"symbol": "DEMO:TREND", "interval": "1d"}})
    events = [json.loads(x) for x in r.text.splitlines()]
    drawn = next(e for e in events if e["type"] == "draw")
    assert [(x["kind"], x["text"], x["by"]) for x in drawn["shapes"]] == [("level", "Resistance", "ai")]
    first = server.requests[0][2]
    assert [t["name"] for t in first["tools"]] == ["draw_on_chart"] and first["system"] == chat.CHART_SYSTEM
    sent = first["messages"][0]["content"][0]["text"]
    assert '"study":"abcdef"' in sent and '"bars":150' in sent and len(json.dumps(first)) < 16_000
    c = chat.get(events[0]["id"])
    assert c["view"][0]["text"] == "Analyze this chart" and c["view"][1]["tokens"] == {"input": 20, "output": 10}
    talk("and the week?", "anthropic", c["id"])
    later = server.requests[2][2]
    assert len(later["tools"]) == len(chat.tools.definitions()) and later["system"] == chat.SYSTEM
    assert [b["type"] for b in later["messages"][1]["content"]] == ["tool_use"]


def test_cut_off_reply_never_acts(server):
    a = paper.create_account("Practice", "USD", 10_000)["id"]
    keys.save("anthropic", "sk-ant-test-key")
    server.replies = [claude([{"type": "tool_use", "id": "t1", "name": "place_simulated_order", "input": {"account_id": a, "symbol": "DEMO:TREND", "side": "buy", "qty": 2}}], "max_tokens"), claude([{"type": "text", "text": "ok"}], "end_turn")]
    talk("buy", "anthropic")
    assert paper.orders(a) == []


def test_refused_question_does_not_stay_in_history(server):
    keys.save("anthropic", "sk-ant-test-key")
    server.replies = [claude([], "refusal"), claude([{"type": "text", "text": "ok"}], "end_turn")]
    events = talk("something", "anthropic")
    assert "declined" in events[-1]["note"]
    talk("other", "anthropic", events[0]["id"])
    assert len(server.requests[1][2]["messages"]) == 1


@pytest.mark.parametrize("provider,status,body,text", [
    ("anthropic", 401, {"type": "error", "error": {"type": "authentication_error", "message": "x"}}, "Anthropic rejected"),
    ("gemini", 400, {"error": {"code": 400, "message": "API key not valid.", "status": "INVALID_ARGUMENT"}}, "Google rejected")])
def test_bad_key_message(server, provider, status, body, text):
    keys.save(provider, "wrong-key-value")
    db.set_setting("model_gemini", "gemini-test")
    server.replies = [(status, "application/json", json.dumps(body))]
    with pytest.raises(TraderError, match=text):
        talk("hi", provider)


def test_keys_are_private_and_never_returned():
    client = TestClient(app, base_url="http://127.0.0.1:8787")
    keys.save("anthropic", "sk-ant-secret-value")
    assert "secret-value" not in client.get("/api/ai").text
    if os.name != "nt":
        assert stat.S_IMODE(keys._file().stat().st_mode) == 0o600
    client.delete("/api/ai/anthropic/key")
    assert keys.get("anthropic") is None


def test_other_websites_are_refused():
    client = TestClient(app, base_url="http://127.0.0.1:8787")
    assert client.get("/api/accounts").status_code == 200
    assert client.get("/api/accounts", headers={"Origin": "http://127.0.0.1:8787"}).status_code == 200
    for bad in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Host": "evil.example"}, {"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://127.0.0.1:9999"}):
        assert client.post("/api/strategies", json={"name": "x", "spec": {}}, headers=bad).status_code == 403
