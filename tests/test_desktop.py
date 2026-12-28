import json
import os
import subprocess
import sys
import threading
import urllib.request

from fastapi.testclient import TestClient

from trader import broker, db, market
from trader.app import app


def test_server_names_its_port_and_stops_with_its_parent(tmp_path):
    p = subprocess.Popen([sys.executable, "-m", "trader.desktop"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         env={**os.environ, "TRADER_DATA_DIR": str(tmp_path)})
    too_long = threading.Timer(60, p.kill)  # a server that never answers fails the test instead of hanging it
    too_long.start()
    try:
        port = json.loads(p.stdout.readline())["port"]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/busy", timeout=10) as r:
            assert json.load(r) == {"automations": 0, "runs": 0, "plans": 0, "steps": [], "stops": 0, "waiting": 0, "buying": 0, "real": False}
        p.stdin.close()
        assert p.wait(20) == 0
    finally:
        too_long.cancel()
        p.kill()


def test_counts_only_stop_losses_that_still_need_the_app():
    def ticket(status, stop_loss, stop_state):
        db.run("INSERT INTO tickets(account,env,label,symbol,code,name,currency,side,type,qty,price,price_source,source,created,status,stop_loss,stop_state) "
               "VALUES('1','real','x','AAPL','US.AAPL','Apple','USD','buy','limit',1,10,'Yahoo','you',?,?,?,?)", (db.now(), status, stop_loss, stop_state))
    for state in (("sent", 9, "waiting"), ("filled", 9, "waiting"), ("filled", 9, "placed"), ("waiting", 9, None), ("cancelled", 9, None), ("sent", None, None)):
        ticket(*state)
    assert broker.stops_to_place() == 2


def test_ready_made_lists_can_be_added_at_once():
    client = TestClient(app, base_url="http://127.0.0.1")
    baskets = {b["name"]: b["items"] for b in client.get("/api/baskets").json()}
    everything = [i["symbol"] for items in baskets.values() for i in items]
    assert len(set(everything)) == len(everything) and all(market.clean_symbol(s) == s for s in everything)
    assert max(map(len, baskets.values())) <= 50  # the most that can be added in one go
    client.post("/api/watchlist", json={"items": baskets["Forex"]})
    after = client.post("/api/watchlist", json={"items": baskets["Forex"]}).json()
    assert [w["symbol"] for w in after] == [i["symbol"] for i in baskets["Forex"]]
