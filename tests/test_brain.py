import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import duckdb
import pytest
from fastapi.testclient import TestClient

from trader import brain, db, keys
from trader.ai import tools
from trader.app import app
from trader.errors import TraderError

TOKEN = "github_pat_test_1234567890"


class GitHub:
    """Stands in for GitHub: checks the key, lists the release's files and redirects to them.

    Everything is on 127.0.0.1: Windows tries IPv6 first for "localhost" and loses about 2 seconds per connection.
    """

    def __init__(self, tmp):
        self.files, self.ids, self.next, self.tmp, self.downloads, self.leaked = {}, {}, 1, tmp, [], False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                key = self.headers.get("Authorization")
                if self.path.startswith("/file/"):
                    outer.leaked |= key is not None
                    return self.reply(200, outer.files[self.path[6:]])
                if key != f"Bearer {TOKEN}":
                    return self.reply(401, b"{}")
                if self.path.endswith("/releases/tags/data"):
                    return self.reply(200, json.dumps({"assets": [{"name": n, "id": outer.ids[n], "size": len(d), "state": "uploaded", "digest": f"sha256:{hashlib.sha256(d).hexdigest()}"}
                                                                  for n, d in outer.files.items()]}).encode())
                name = next(n for n, i in outer.ids.items() if i == int(self.path.split("/")[-1]))
                outer.downloads.append(name)
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{outer.http.server_port}/file/{name}")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def reply(self, status, body):
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a): pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def put(self, name, data):
        self.files[name], self.ids[name], self.next = data, self.next, self.next + 1

    def publish(self, price=100, schema=1):
        file = self.tmp / "made.parquet"
        duckdb.sql(f"COPY (SELECT 'S' || range AS symbol, {price}::DOUBLE AS price FROM range(300)) TO '{file.as_posix()}' (FORMAT parquet)")
        self.put("snapshot.parquet", file.read_bytes())
        if "rates.parquet" not in self.files:
            duckdb.sql(f"COPY (SELECT 5.0 AS us_10y) TO '{file.as_posix()}' (FORMAT parquet)")
            self.put("rates.parquet", file.read_bytes())
        self.put("brief.json", json.dumps({"price": price}).encode())
        tables = {n: {"about": "Test.", "rows": r, "updated": 1.0, "bytes": len(self.files[f"{n}.parquet"]), "columns": c}
                  for n, r, c in (("snapshot", 300, [["symbol", "VARCHAR"], ["price", "DOUBLE"]]), ("rates", 1, [["us_10y", "DECIMAL"]]))}
        self.put("manifest.json", json.dumps({"schema": schema, "tables": tables, "last_run": {"time": 2.0, "problems": {}}}).encode())


@pytest.fixture
def github(tmp_path_factory, monkeypatch):
    g = GitHub(tmp_path_factory.mktemp("github"))
    monkeypatch.setattr(brain, "API", f"http://127.0.0.1:{g.http.server_port}")
    g.publish()
    yield g
    g.http.shutdown()


@pytest.fixture
def connected(github):
    keys.save(brain.KEY, TOKEN)
    assert brain.sync()
    return github


def test_downloads_once_then_only_what_changed(connected):
    assert not connected.leaked  # the key is never passed on when GitHub redirects to a file
    assert brain.brief() == {"price": 100}
    assert not brain.sync()
    connected.downloads.clear()
    connected.publish(price=200)
    assert brain.sync() and "rates.parquet" not in connected.downloads
    assert brain.ask("SELECT max(price) FROM snapshot")["rows"] == [[200]]
    assert brain.ask("SELECT us_10y::DOUBLE FROM rates")["rows"] == [[5]]
    assert {p.name for p in db.DATA_DIR.iterdir() if p.is_dir()} == {"brain"}


@pytest.mark.parametrize("damage, words", [
    (lambda g: g.publish(schema=99), "Update Trader"),
    (lambda g: g.put("snapshot.parquet", b"half"), "being refreshed"),
    (lambda g: g.put("manifest.json", b"not json"), "can't read"),
    (lambda g: g.files.pop("manifest.json"), "being refreshed"),
    (lambda g: g.http.shutdown() or g.http.server_close(), "Couldn't reach"),
])
def test_a_bad_refresh_keeps_the_last_copy(connected, damage, words):
    damage(connected)
    assert words in brain.refresh()["message"]
    assert brain.ask("SELECT count(*) FROM snapshot")["rows"] == [[300]]


def test_an_expired_key_is_explained_and_the_copy_still_works(connected):
    keys.save(brain.KEY, "github_pat_expired")
    assert "expired" in brain.refresh()["message"]
    assert brain.ready()


def test_questions_only_read_the_brain(connected):
    (db.DATA_DIR / "private.csv").write_text("secret\n1\n")
    for bad in ("DROP VIEW snapshot", "SELECT 1; SELECT 2", f"SELECT * FROM read_csv('{(db.DATA_DIR / 'private.csv').as_posix()}')", "SELECT * FROM missing",
                f"COPY (SELECT 1) TO '{(brain.folder() / 'snapshot.parquet').as_posix()}'", "SET enable_external_access=true", "SELEC"):
        with pytest.raises(TraderError):
            brain.ask(bad)
    answer = brain.ask("SELECT symbol FROM snapshot", limit=10)
    assert len(answer["rows"]) == 10 and answer["more_rows"]
    assert brain.query("SELECT price FROM snapshot WHERE symbol = $s", {"s": "S7"}) == (["price"], [(100.0,)])


def test_the_assistant_only_sees_the_tools_when_there_is_data(github):
    names = lambda: {d["name"] for d in tools.definitions()}
    assert not tools.BRAIN & names()
    keys.save(brain.KEY, TOKEN)
    brain.sync()
    assert tools.BRAIN <= names()
    assert tools.call("ask_brain", {"sql": "SELECT count(*) AS n FROM snapshot"}, None) == ({"columns": ["n"], "rows": [[300]], "more_rows": False}, False)
    assert tools.call("get_market_brief", {}, None) == ({"price": 100}, False)
    assert tools.call("ask_brain", {"sql": "SELECT nope FROM snapshot"}, None)[1]


def test_connecting_from_settings(github):
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get("/api/brain").json()["connected"] is False
    assert "didn't accept" in client.put("/api/brain/key", json={"key": "wrong-key-123"}).json()["error"]
    assert keys.get(brain.KEY) is None
    assert client.put("/api/brain/key", json={"key": f" {TOKEN} "}).json()["connected"]
    for _ in range(100):
        s = client.get("/api/brain").json()
        if s["ready"] and not s["checking"]:
            break
        time.sleep(0.05)
    assert s["ready"] and TOKEN not in json.dumps(s)
    assert client.delete("/api/brain/key").json()["ready"] is False
    assert not brain.folder().exists()
