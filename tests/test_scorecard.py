"""What the AI is told before it judges: the fact sheet from the Brain and the record of earlier ideas."""
import json

import duckdb
import pandas as pd
import pytest
from conftest import bars
from test_ai import claude, server  # noqa: F401

from trader import brain, company, db, factsheet, ideas, keys, market, study
from trader.ai import chat

NOW = pd.Timestamp("2026-06-10 15:00", tz="UTC").timestamp()
TABLES = {
    "swings": "SELECT * FROM (VALUES ('AAA', false, DATE '2026-06-09', 14.04, 2.51, 9.0, 'results due'), ('OLD', false, DATE '2026-05-01', 9.0, 1.0, 9.0, ''), "
              "('GONE', true, DATE '2026-06-09', 9.0, 1.0, 9.0, '')) t(symbol, stale, day, chance, times_usual, big_move, why)",
    "short_interest": "SELECT * FROM (VALUES ('AAA', DATE '2026-05-15', 100, 90, 2.0, false, DATE '2026-05-27'), ('AAA', DATE '2026-05-29', 150, 100, 4.0, false, DATE '2026-06-09'), "
                      "('AAA', DATE '2026-06-08', 999, 150, 9.0, false, DATE '2026-06-17'), ('SPLIT', DATE '2026-05-15', 100, 90, 2.0, false, DATE '2026-05-27'), "
                      "('SPLIT', DATE '2026-05-29', 1000, 100, 2.0, true, DATE '2026-06-09'), ('OLD', DATE '2026-03-13', 100, 90, 2.0, false, DATE '2026-03-24')) "
                      "t(symbol, day, shares_short, shares_short_before, days_to_cover, split, published)",
    "insider_trades": "SELECT * FROM (VALUES ('AAA', DATE '2026-03-31', 1, 'buy', NULL, 1000.0), ('AAA', DATE '2026-03-30', 1, 'buy', false, 500.0), ('AAA', DATE '2026-03-30', 2, 'sell', true, 9e6), "
                      "('AAA', DATE '2025-06-30', 3, 'sell', false, 7.0)) t(symbol, filed, insider_id, side, planned, value)",
    "instruments": "SELECT * FROM (VALUES ('AAA', 1), ('AAAB', 1), ('OLD', 2)) t(symbol, cik)"}


@pytest.fixture
def filled(monkeypatch):
    """A Brain with a few rows."""
    monkeypatch.setattr(db, "now", lambda: NOW)
    monkeypatch.setattr(company, "next_report", lambda s: None)
    brain.folder().mkdir()
    for name, sql in TABLES.items():
        duckdb.sql(f"COPY ({sql}) TO '{(brain.folder() / name).as_posix()}.parquet' (FORMAT parquet)")
    (brain.folder() / "manifest.json").write_text(json.dumps({"tables": dict.fromkeys(TABLES, {})}))


def test_fact_sheet_has_what_was_public_and_is_recent(filled):
    sheet = factsheet.make("AAA")
    assert sheet["swing"] == {"as_of": "2026-06-09", "chance_of_big_move_%": 14.0, "times_the_usual_chance": 2.5, "big_move_means_over_%": 9.0, "why": "results due"}
    assert sheet["short_interest"] == {"counted": "2026-05-29", "days_to_cover": 4.0, "usual_this_year": 3.0, "shares_short_change_%": 50.0}  # the newest count isn't public yet
    trades = sheet["insider_trades_outside_preset_plans"]
    assert (trades["buyers"], trades["bought_usd"], trades["sellers"]) == (1, 1500, 0)
    assert factsheet.make("AAAB") == {"insider_trades_outside_preset_plans": trades}  # the other share class of the same company
    assert "shares_short_change_%" not in factsheet.make("SPLIT")["short_interest"]
    assert set(factsheet.make("OLD")) == {"insider_trades_outside_preset_plans"} and factsheet.make("GONE") == {}


def test_fact_sheet_survives_a_brain_without_a_table_and_none_at_all(filled):
    manifest = brain.folder() / "manifest.json"
    manifest.write_text(json.dumps({"tables": {"swings": {}}}))
    assert set(factsheet.make("AAA")) == {"swing"}
    manifest.unlink()
    assert factsheet.make("AAA") == {}


class Moving:
    """Daily prices that start at 100 and end where a test puts them."""

    def __init__(self, monkeypatch):
        self.now, self.last, self.asked = NOW, {}, []
        monkeypatch.setattr(db, "now", lambda: self.now)
        monkeypatch.setattr(market, "candles", self.candles)

    def candles(self, symbol, interval):
        self.asked.append(symbol)
        days = int((self.now - NOW) // 86400)
        p = self.last.get(symbol, 100)
        return bars([(100,) * 4] * 3 + [(p,) * 4] * days, pd.Timestamp(NOW, unit="s").normalize() - pd.Timedelta(days=2)), market.Instrument(symbol, symbol, "USD", "UTC", "stock", "T", "")


@pytest.fixture
def moving(monkeypatch):
    return Moving(monkeypatch)


def save(symbol, direction="long", origin="news", strength="fair", stop=90, target=120):
    ideas.save(symbol, direction, "t", "t", "r", "weeks", strength, stop, target, [], ["fact"], origin=origin)


def rows(card):
    return {r[0]: r[1:] for r in card["rows"]}


def test_scorecard_counts_results_against_what_was_risked(moving):
    assert ideas.scorecard(["CL=F"]) == {}
    save("CL=F", strength="strong")
    save("GC=F")
    save("AAPL", "short", stop=110, target=80)
    save("MSFT")
    save("NVDA", origin="chat")
    moving.last = {"CL=F": 90, "GC=F": 120, "AAPL": 110, "MSFT": 105, "NVDA": 120}
    moving.now += 86400
    got = rows(ideas.scorecard(["cl=f"], "news"))
    assert got["all"] == [3, 1, 0.0, 1, 0.5, "hint only"]  # -1, +2 and -1, and half of the risk ahead on the open one
    assert got["Commodities"] == [2, 1, 0.5, 0, None, "hint only"] and got["CL=F"] == [1, 0, -1.0, 0, None, "hint only"]
    assert got["short"][:3] == [1, 0, -1.0] and got["strong evidence"][:3] == [1, 0, -1.0] and "weak evidence" not in got
    assert set(rows(ideas.scorecard(["NVDA"], details=False))) == {"all", "US shares", "NVDA"}


def test_finished_ideas_are_remembered_once_their_day_is_over(moving):
    save("X")
    moving.last["X"] = 90
    moving.now += 86400
    first = ideas.scorecard(["X"])
    assert db.row("SELECT outcome FROM ideas")["outcome"] is None  # that day's bar can still change
    moving.now += 4 * 86400
    assert ideas.scorecard(["X"]) == first
    moving.asked.clear()
    assert ideas.scorecard(["X"]) == first and moving.asked == []


def test_thirty_finished_ideas_are_enough_to_weigh(moving):
    for i in range(30):
        save("X", stop=90 - i / 10)
    moving.last["X"] = 80
    moving.now += 86400
    assert rows(ideas.scorecard(["X"]))["X"][-1] == "enough to weigh"


def test_chart_analysis_gets_the_background(server, moving, monkeypatch):  # noqa: F811
    keys.save("anthropic", "sk-ant-test-key")
    save("DEMO2", origin="chat")
    server.replies = [claude([{"type": "text", "text": "Fine."}], "end_turn")]
    monkeypatch.setattr(study, "make", lambda *a: {"study": "abc", "symbol": "CL=F"})
    list(chat.send("Analyze this chart", "anthropic", None, {"symbol": "CL=F", "interval": "1d"}, analyze_bars=100))
    text = server.requests[0][2]["messages"][0]["content"][0]["text"]
    assert '<background>{"record_of_earlier_ideas"' in text and '["all",0,0,null,1,0.0,"hint only"]' in text
