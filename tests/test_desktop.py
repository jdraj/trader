import json
import os
import subprocess
import sys
import threading
import urllib.request

from trader import broker, db


def test_server_names_its_port_and_stops_with_its_parent(tmp_path):
    p = subprocess.Popen([sys.executable, "-m", "trader.desktop"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         env={**os.environ, "TRADER_DATA_DIR": str(tmp_path)})
    too_long = threading.Timer(60, p.kill)  # a server that never answers fails the test instead of hanging it
    too_long.start()
    try:
        port = json.loads(p.stdout.readline())["port"]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/busy", timeout=10) as r:
            assert json.load(r) == {"automations": 0, "stops": 0}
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
