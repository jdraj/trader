import pandas as pd
import pytest
from conftest import bars
from fake_opend import PAPER, REAL
from fastapi.testclient import TestClient
from test_broker import buy, opend  # noqa: F401

from trader import broker, db, journal, market, paper
from trader.ai import tools
from trader.errors import TraderError
from trader.strategy import Costs

HEAD = ("Side,Symbol,Name,Order Price,Order Qty,Order Amount,Status,Filled@Avg Price,Order Time,Order Type,Fill Qty,Fill Price,Fill Amount,Fill Time,Markets,Currency,"
        "Commission,Platform Fees,Total\n")


def line(side, symbol, qty, price, at, place="US", currency="USD", fees=("0.50", "0.50", "1.00"), status="Filled", filled=None):
    filled = f"{qty}@{price}" if filled is None else filled
    return f'{side},{symbol},{symbol},{price},{qty},"1,000.00",{status},{filled},"{at}",Limit,{qty},{price},"1,000.00","{at}",{place},{currency},{",".join(fees)}\n'


@pytest.fixture
def prices(monkeypatch):
    def candles(symbol, interval):
        p = {"MYR=X": 4.0, "AAPL": 210.0}[symbol]
        return bars([(p,) * 4] * 900, "2024-01-01"), market.Instrument(symbol, symbol, "MYR", "UTC", "forex", "Test", "")
    monkeypatch.setattr(market, "candles", candles)
    monkeypatch.setattr(db, "now", lambda: pd.Timestamp("2026-03-01", tz="UTC").timestamp())


def test_a_file_becomes_trades_after_fees(prices):
    text = "\ufeff" + HEAD + line("Sell", "AAPL", 10, 110, "Jan 6, 2026 15:30:00 ET") + line("Buy", "AAPL", 10, 100, "Jan 5, 2026 09:45:00 ET") \
        + line("Buy", "MSFT", 5, 50, "Jan 5, 2026 10:00:00 ET", status="Cancelled", filled="0@0.00")
    assert journal.import_file(text, "real") == {"orders": 2, "new": 2, "known": 0, "unfilled": 1, "unreadable": 0, "unsupported": 0}
    r = journal.report()
    t = r["trades"][0]
    assert r["where"] == "real" and r["currency"] == "USD" and t["net"] == pytest.approx(98) and t["fees"] == 2 and t["return_percent"] == pytest.approx(9.8)
    assert t["opened"] == pd.Timestamp("2026-01-05 09:45", tz="America/New_York").timestamp()
    assert {k: r["breakdown"][k][0]["name"] for k in ("setup", "market", "time", "weekday", "held")} == {
        "setup": "No setup noted", "market": "US shares", "time": "First hour", "weekday": "Monday", "held": "1 to 7 days"}
    assert journal.import_file(text, "real")["new"] == 0


def test_an_order_filled_in_parts_and_two_equal_orders(prices):
    part = ',,,,,,,,,,4,102,408.00,"Jan 5, 2026 09:50:00 ET",,,,,\n'
    first = line("Buy", "AAPL", 10, 100, "Jan 5, 2026 09:45:00 ET").replace("10@100", "10@100.8").replace("Limit,10,100", "Limit,6,100")
    same = line("Sell", "AAPL", 5, 110, "Jan 6, 2026 15:30:00 ET")
    journal.import_file(HEAD + same + same + first + part, "paper")
    t = journal.report()["trades"][0]
    assert t["qty"] == 10 and t["entry"] == pytest.approx(100.8) and t["net"] == pytest.approx(92 - 3)


def test_ringgit_total_uses_the_rate_and_other_markets(prices):
    text = HEAD + line("Buy", "00700", 100, 400, "2026/01/05 10:00:00", "HK", "HKD") + line("Buy", "1155", 100, 10, "2026/01/05 16:30:00", "MY", "MYR") \
        + line("Sell", "1155", 100, 11, "2026/01/06 09:10:00", "MY", "MYR") + line("Buy", "AAPL", 1, 100, "2026/01/05 10:00:00") + line("Sell", "AAPL", 1, 112, "2026/01/05 11:00:00")
    journal.import_file(text, "real")
    r = journal.report("real")
    assert r["currency"] == "MYR" and r["converted"] and r["summary"]["total"] == pytest.approx(98 + 10 * 4)
    assert {(t["symbol"], round(t["own"])) for t in r["trades"]} == {("1155.KL", 98), ("AAPL", 10)}
    assert [o["symbol"] for o in r["open"]] == ["0700.HK"] and [g["name"] for g in r["breakdown"]["time"]] == ["First hour", "Last hour"]


def test_times_with_milliseconds_find_a_rate(prices, monkeypatch):
    """Moomoo sends milliseconds, and Yahoo's days come in whole seconds."""
    whole = market.candles

    def candles(symbol, interval):
        frame, info = whole(symbol, interval)
        frame.index = frame.index.as_unit("s")
        return frame, info
    monkeypatch.setattr(market, "candles", candles)
    journal.import_file(HEAD + line("Buy", "1155", 100, 10, "2026-01-05 16:30:00.250", "MY", "MYR") + line("Sell", "1155", 100, 11, "2026-01-06 09:10:00.250", "MY", "MYR")
                        + line("Buy", "AAPL", 1, 100, "2026-01-05 10:00:00.123") + line("Sell", "AAPL", 1, 112, "2026-01-05 11:00:00.456"), "real")
    assert journal.report("real")["summary"]["total"] == pytest.approx(98 + 10 * 4)


def test_selling_in_parts_is_one_trade_by_average_cost():
    def o(n, side, qty, price):
        return {"key": f"m{n}", "group": 0, "symbol": "AAPL", "name": "Apple", "currency": "USD", "side": side, "short": 0, "qty": qty, "price": price, "fees": 0, "time": n, "setup": None, "stop": 90 if n == 1 else None}
    done, missing = journal._pair([o(1, "buy", 10, 100), o(2, "sell", 5, 120), o(3, "buy", 5, 140), o(4, "sell", 10, 130), o(5, "sell", 3, 100)])
    assert len(done) == 1 and done[0]["gross"] == pytest.approx(200) and done[0]["closed"] == 4 and missing == {"AAPL": 3}
    assert done[0]["bought_all"] == 15 and done[0]["cost_all"] == 1700
    short, _ = journal._pair([{**o(1, "sell", 10, 100), "short": 1}, o(2, "buy", 10, 90)])
    assert short[0]["direction"] == "short" and short[0]["gross"] == 100


def test_options_count_100_shares_and_can_run_out(prices):
    text = HEAD + line("Buy", "AAPL260116C200000", 1, 4, "Jan 5, 2026 10:45:00 ET") + line("Buy", "AAPL260116C250000", 1, 2, "Jan 5, 2026 10:45:00 ET")
    journal.import_file(text, "real")
    r = journal.report("real")
    assert sorted(round(t["net"]) for t in r["trades"]) == [-201, 599] and all(t["ended"] for t in r["trades"]) and r["breakdown"]["market"][0]["name"] == "US options"


def test_files_it_cannot_read(prices):
    for text, said in (("", "found: nothing"), ("Ticker name,Worth\nAAPL,3\n", "found: Ticker name, Worth"), ("Side,Symbol\nBuy,AAPL\n", "no column"),
                       (HEAD + line("Buy", "AAPL", 1, 1, "03/04/2026 10:00:00"), "day/month"), (HEAD, "no filled orders")):
        with pytest.raises(TraderError, match=said):
            journal.import_file(text, "real")
    journal.import_file(HEAD + line("Buy", "AAPL", 1, 1, "03/04/2025 10:00:00") + line("Sell", "AAPL", 1, 2, "13/04/2025 10:00:00"), "real")
    assert pd.Timestamp(journal.report()["trades"][0]["opened"], unit="s").month == 4


def test_notes_name_the_setup(prices):
    journal.import_file(HEAD + line("Buy", "AAPL", 10, 100, "Jan 5, 2026 09:45:00 ET") + line("Sell", "AAPL", 10, 110, "Jan 6, 2026 15:30:00 ET"), "real")
    c = TestClient(__import__("trader.app", fromlist=["app"]).app, base_url="http://127.0.0.1:8787")
    key = c.get("/api/journal").json()["trades"][0]["key"]
    assert c.put("/api/journal/note", json={"key": key, "setup": " Breakout ", "note": "Waited"}).status_code == 200
    r = c.get("/api/journal?where=real&days=90").json()
    assert (r["trades"][0]["setup"], r["trades"][0]["note"], r["setups"], r["breakdown"]["setup"][0]["name"]) == ("Breakout", "Waited", ["Breakout"], "Breakout")
    assert c.put("/api/journal/note", json={"key": "m99", "setup": "x"}).status_code == 400
    assert tools.call("get_journal", {}, None)[0]["by"]["setup"][0]["name"] == "Breakout"
    assert c.delete("/api/journal/import?where=real").json() == {"removed": 2} and not c.get("/api/journal").json()["trades"]


def test_simulation_and_a_reset(fake_market):
    a = paper.create_account("Test", "USD", 10_000, Costs(per_order=1, percent=0, per_unit=0, slippage_bps=0))["id"]
    paper.place(a, "AAPL", "buy", "market", 10, stop_loss=95, source="automation: Dip buyer")
    fake_market.bar(110, 110, 110, 110)
    paper.close_position(a, "AAPL")
    paper.place(a, "AAPL", "sell", "market", 1)  # short
    r = journal.report()
    t = r["trades"][0]
    assert r["where"] == "sim" and t["net"] == pytest.approx(98) and t["setup"] == "Dip buyer" and t["times_risk"] == pytest.approx(98 / 50) and r["open"][0]["symbol"] == "AAPL"
    journal.annotate(t["key"], "", "")
    assert journal.report()["trades"][0]["setup"] is None  # the user emptied it
    paper.reset_account(a)
    assert not db.rows("SELECT * FROM journal_notes") and not journal.report()["trades"]


def test_moomoo_history_and_the_same_orders_from_a_file(opend, monkeypatch):  # noqa: F811
    monkeypatch.setattr(journal, "PAUSE", 0)
    monkeypatch.setattr(db, "now", lambda: pd.Timestamp("2026-01-03", tz="UTC").timestamp())
    broker.configure(real=True)
    journal.import_file(HEAD + line("Buy", "AAPL", 4, 100, "Jan 2, 2026 10:00:20 ET", fees=("", "", "")), "real")
    key = journal.report()["open"][0]["key"]
    journal.annotate(key, "Breakout", "")
    t = broker.approve(buy(str(REAL), stop_loss=90)["id"])
    broker.approve(buy(str(PAPER))["id"])
    assert t["status"] == "filled"
    journal.sync()
    real = db.rows("SELECT * FROM journal_orders WHERE env='real'")
    assert len(real) == 1 and (real[0]["source"], real[0]["ref"], real[0]["fees"], real[0]["stop"]) == ("moomoo", t["order_id"], 1.5, 90)
    assert journal.report("real")["open"][0]["key"] == key and len(db.rows("SELECT * FROM journal_orders WHERE env='paper'")) == 1
    days = [(pd.Timestamp(b) - pd.Timestamp(a)).days for a, b in opend.spans]
    assert max(days) < 90 and len(days) >= 10
    opend.spans.clear()
    journal.sync()
    assert db.row("SELECT COUNT(*) AS n FROM journal_orders")["n"] == 2 and len(opend.spans) == 2  # only the last days
    assert journal.import_file(HEAD + line("Buy", "AAPL", 4, 100, "Jan 2, 2026 10:00:20 ET"), "real")["new"] == 0


def test_what_stands_out_differs_from_the_other_trades():
    good, bad, same = [{"net": 10.0 + i % 3} for i in range(12)], [{"net": -5.0 + i % 3} for i in range(12)], [{"net": 10.0 + (i + 1) % 3} for i in range(12)]
    assert journal._apart(good, bad) and journal._apart(bad, good)
    assert not journal._apart(good, same) and not journal._apart(good[:9], bad) and not journal._apart(good, bad[:9])
