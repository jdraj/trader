import json
from datetime import date

import pandas as pd
import pytest

from brain import brief, snapshot, sources, store


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    return tmp_path


def fact(metric, start, end, value, filed, rank=0):
    d = date.fromisoformat
    return {"symbol": "X", "metric": metric, "label_rank": rank, "period_start": start and d(start), "period_end": d(end), "value": float(value), "filed": d(filed), "form": "10-Q"}


YEAR = [fact("revenue", "2024-01-01", "2024-12-31", 400, "2025-02-10"), fact("revenue", "2024-01-01", "2024-03-31", 90, "2024-05-01"),
        fact("revenue", "2025-01-01", "2025-03-31", 120, "2025-05-01")]


def test_last_year_adds_the_year_so_far_and_removes_the_same_stretch():
    f = pd.DataFrame(YEAR)
    assert snapshot.last_year(f, "revenue", date(2025, 6, 1)) == (430, date(2025, 3, 31))
    assert snapshot.last_year(f, "revenue", date(2025, 5, 1))[0] == 400  # published that day, so not known before it


def test_a_later_correction_is_invisible_until_it_is_filed():
    f = pd.DataFrame(YEAR + [fact("revenue", "2024-01-01", "2024-12-31", 396, "2025-09-01")])
    assert snapshot.last_year(f, "revenue", date(2025, 3, 1))[0] == 400
    assert snapshot.last_year(f, "revenue", date(2025, 9, 2))[0] == 426


def test_no_figure_after_a_company_restates_only_part_of_its_past():
    f = pd.DataFrame(YEAR + [fact("revenue", "2024-01-01", "2024-03-31", 40, "2025-05-01")])
    assert snapshot.last_year(f, "revenue", date(2025, 6, 1)) == (None, None)


def test_revenue_uses_the_label_that_covers_all_of_it():
    part = [{**r, "label_rank": 0, "value": r["value"] / 10} for r in YEAR]
    assert snapshot.last_year(pd.DataFrame(part + [{**r, "label_rank": 1} for r in YEAR]), "revenue", date(2025, 6, 1))[0] == 430


def test_labels_are_only_mixed_when_they_agree():
    yearly = fact("revenue", "2024-01-01", "2024-12-31", 400, "2025-02-10", rank=1)
    quarters = YEAR[1:]
    same, different = fact("revenue", "2024-01-01", "2024-03-31", 90, "2024-05-01", 1), fact("revenue", "2024-01-01", "2024-03-31", 60, "2024-05-01", 1)
    assert snapshot.last_year(pd.DataFrame(quarters + [yearly, same]), "revenue", date(2025, 6, 1))[0] == 430
    assert snapshot.last_year(pd.DataFrame(quarters + [yearly, different]), "revenue", date(2025, 6, 1)) == (None, None)


def test_split_after_the_report_changes_the_share_count():
    f = pd.DataFrame(YEAR + [fact("diluted_shares", "2025-01-01", "2025-03-31", 10, "2025-05-01")])
    splits = pd.DataFrame({"day": [date(2025, 5, 20)], "split": [4.0]})
    assert snapshot.company_row(f, 50.0, splits, date(2025, 6, 1))["market_value"] == 2000
    assert snapshot.company_row(f, 50.0, splits.iloc[:0], date(2025, 6, 1))["market_value"] == 500


def test_parse_facts_keeps_the_first_filing_date():
    row = {"start": "2024-01-01", "end": "2024-12-31", "val": 5, "form": "10-K"}
    data = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [{**row, "filed": "2026-02-01"}, {**row, "filed": "2025-02-01"}, {**row, "val": 6, "filed": "2026-02-01"}]}}}}}
    assert [(r["value"], r["filed"]) for r in sources.parse_facts("X", data)] == [(5, "2025-02-01"), (6, "2026-02-01")]


def test_unfinished_bars_are_dropped():
    p = pd.DataFrame({"symbol": ["A", "A", "BTC-USD"], "day": [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 6)]})
    assert len(snapshot.finished(p, pd.Timestamp("2026-01-06 15:00", tz="UTC"))) == 1
    assert snapshot.finished(p, pd.Timestamp("2026-01-06 22:30", tz="UTC"))["symbol"].tolist() == ["A", "A"]


def test_questions_are_read_only_and_small(data):
    store.save("prices", pd.DataFrame({"symbol": ["A"] * 500, "close": range(500)}), "Prices.", "test")
    answer = store.ask("SELECT * FROM prices ORDER BY close", limit=20)
    assert len(answer["rows"]) == 20 and answer["more_rows"]
    for bad in ("DROP VIEW prices", "COPY (SELECT 1) TO 'x.csv'", "SELECT 1; SELECT 2", "SELECT * FROM read_text('/etc/hostname')", "SELECT * FROM missing",
                "SET enable_external_access=true", f"COPY (SELECT 1) TO '{data}/prices.parquet'"):
        with pytest.raises(store.BrainError):
            store.ask(bad)
    with pytest.raises(store.BrainError, match="longer than"):
        store.ask("SELECT count(*) FROM range(10000000000) a, range(1000) b WHERE a.range % 7 = b.range", seconds=0.3)


def test_an_empty_source_keeps_the_old_table():
    store.save("rates", pd.DataFrame({"us_10y": [4.0]}), "Rates.", "test")
    with pytest.raises(store.BrainError):
        store.save("rates", pd.DataFrame({"us_10y": []}), "Rates.", "test")
    assert len(store.load("rates")) == 1


def test_bad_strategy_cards_are_named_and_good_ones_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "CARDS", tmp_path)
    card = {"name": "Trend", "idea": "Trends last.", "markets": ["US shares"], "entry": "Close above SMA 200", "exit": "Close below SMA 200", "source": "A paper"}
    (tmp_path / "good.json").write_text(json.dumps(card))
    (tmp_path / "bad.json").write_text(json.dumps({"name": "No rules"}))
    with pytest.raises(store.BrainError, match="bad.json"):
        sources.strategies()
    assert store.load("strategies")["markets"].tolist() == ["US shares"]


def test_one_failed_source_does_not_stop_the_others(monkeypatch):
    from brain import __main__ as main

    def broken():
        raise store.BrainError("no answer")
    ran = []
    monkeypatch.setattr(main, "STEPS", {"rates": broken, "signals": lambda: ran.append(1)})
    assert main.update([]) == 1 and ran == [1]
    assert store.manifest()["last_run"]["problems"] == {"rates": "no answer"}


def test_snapshot_and_brief_from_small_tables():
    days = pd.bdate_range("2024-01-01", periods=400).date
    close = [100 * 1.001 ** i for i in range(400)]
    store.save("prices", pd.DataFrame({"symbol": "X", "day": days, "open": close, "high": close, "low": close, "close": close, "volume": 1e7, "split": 0.0}), "Prices.", "test")
    store.save("instruments", pd.DataFrame({"symbol": ["X"], "name": ["X Inc"], "market": ["US"], "sector": ["Tech"], "cik": [1]}), "Symbols.", "test")
    store.save("fundamentals", pd.DataFrame(YEAR), "Accounts.", "test")
    snapshot.build(pd.Timestamp("2025-08-01", tz="UTC"))
    row = store.load("snapshot").iloc[0]
    assert row["change_1d"] == pytest.approx(0.1) and row["revenue"] == 430 and row["easy_to_trade"]
    brief.build()
    assert json.loads(brief.text())["us_shares"]["followed"] == 1


def test_us_figures_become_yearly_change_and_new_jobs():
    def series(code, value):
        return {"seriesID": code, "data": [{"year": str(2024 + i // 12), "period": f"M{i % 12 + 1:02d}", "value": str(value(i))} for i in reversed(range(13))] + [{"year": "2024", "period": "M13", "value": "0"}]}
    answer = {"Results": {"series": [series("CUSR0000SA0", lambda i: 100 + i / 4), series("CUSR0000SA0L1E", lambda i: 100), series("LNS14000000", lambda i: 4.1), series("CES0000000001", lambda i: 150000 + 200 * i)]}}
    last = {f["indicator"].iloc[0]: f["value"].iloc[-1] for f in sources.parse_bls(answer)}
    assert last == pytest.approx({"inflation": 3, "core inflation": 0, "unemployment": 4.1, "new jobs": 200})


def test_one_economy_source_failing_keeps_its_old_figures(monkeypatch):
    def broken():
        raise store.BrainError("no answer")
    monkeypatch.setattr(sources, "_malaysia_statistics", lambda: [sources._tidy("Malaysia", "inflation", "percent", ["2026-01-01"], [2.0])])
    monkeypatch.setattr(sources, "_malaysia_policy_rate", lambda: [sources._tidy("Malaysia", "policy rate (OPR)", "percent", ["2026-01-01"], [2.75])])
    monkeypatch.setattr(sources, "_us_statistics", lambda: [sources._tidy("US", "inflation", "percent", ["2026-01-01"], [3.0])])
    sources.economy()
    monkeypatch.setattr(sources, "_malaysia_policy_rate", broken)
    with pytest.raises(store.BrainError, match="Bank Negara"):
        sources.economy()
    assert len(store.load("economy")) == 3
