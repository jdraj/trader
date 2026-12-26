"""Company accounts, the screener and the market pages, on a small Brain made here."""
import json
from datetime import date, timedelta

import duckdb
import pandas as pd
import pytest
from conftest import bars
from fastapi.testclient import TestClient

from trader import backtest, brain, company, db, market, research, strategies, world
from trader.ai import tools
from trader.app import app
from trader.errors import TraderError

D = date.fromisoformat


def fact(metric, start, end, value, filed, rank=0, symbol="AAA", form="10-Q"):
    return (symbol, metric, rank, start, end, float(value), filed, form)


def year(y, revenue, profit, filed):
    s, e = f"{y}-01-01", f"{y}-12-31"
    return [fact("revenue", s, e, revenue, filed, form="10-K"), fact("net_income", s, e, profit, filed, form="10-K"), fact("equity", None, e, 200, filed, form="10-K"),
            fact("long_term_debt", None, e, 100, filed, form="10-K"), fact("diluted_shares", s, e, 10, filed, form="10-K")]


FACTS = [*year(2022, 300, 30, "2023-02-10"), *year(2023, 400, 40, "2024-02-10"),
         fact("revenue", "2023-01-01", "2023-03-31", 90, "2023-05-01"), fact("revenue", "2024-01-01", "2024-03-31", 120, "2024-05-01"),
         fact("net_income", "2023-01-01", "2023-03-31", 9, "2023-05-01"), fact("net_income", "2024-01-01", "2024-03-31", 14, "2024-05-01")]


@pytest.fixture
def small_brain(tmp_path):
    folder = tmp_path / "brain"
    folder.mkdir()
    known = "symbol VARCHAR, name VARCHAR, market VARCHAR, sector VARCHAR, industry VARCHAR, shariah BOOLEAN"
    numbers = [*research.FIELDS, "value_traded"]
    tables = {
        "fundamentals": ("symbol VARCHAR, metric VARCHAR, label_rank BIGINT, period_start DATE, period_end DATE, value DOUBLE, filed DATE, form VARCHAR", FACTS),
        "instruments": (known + ", cik BIGINT", [("AAA", "Alpha", "US", "Tech", "Chips", None, 1), ("AAB", "Alpha B", "US", "Tech", "Chips", None, 1), ("BBB", "Beta", "US", "Tech", "Chips", None, 2),
                                                 ("CCC", "Gamma", "US", "Tech", "Chips", None, 3), ("1.KL", "Satu", "Bursa Malaysia", "Property", "Main", True, None), ("2.KL", "Dua", "Bursa Malaysia", "Property", "Main", False, None)]),
    }
    con = duckdb.connect()
    tables_out = {}
    for name, (columns, rows) in tables.items():
        con.execute(f"CREATE TABLE {name}({columns})")
        con.executemany(f"INSERT INTO {name} VALUES({','.join('?' * len(rows[0]))})", rows)
    con.execute(f"CREATE TABLE snapshot({known}, day DATE, easy_to_trade BOOLEAN, stale BOOLEAN, {', '.join(f'{n} DOUBLE' for n in numbers)})")
    for symbol, name, m, sector, industry, shariah, _ in tables["instruments"][1]:
        values = dict.fromkeys(numbers, 1.0) | {"pe": {"AAA": 10.0, "AAB": 10.0, "BBB": float("nan"), "CCC": 40.0}.get(symbol), "market_value": {"AAA": 3e9, "AAB": 3e9, "BBB": 2e9, "CCC": 1e9}.get(symbol)}
        con.execute(f"INSERT INTO snapshot VALUES(?,?,?,?,?,?,?,?,?,{','.join('?' * len(numbers))})", [symbol, name, m, sector, industry, shariah, D("2024-06-03"), True, False, *values.values()])
    con.execute("CREATE TABLE economy AS SELECT 'Malaysia' AS country, 'inflation' AS indicator, 'percent' AS unit, current_date - 40 AS period, 2.5 AS value")
    con.execute("CREATE TABLE rates AS SELECT current_date - 3 AS day, 4.0 AS us_3m, 4.1 AS us_2y, 4.5 AS us_10y, 4.8 AS us_30y")
    con.execute("CREATE TABLE futures_positions AS SELECT 'Gold' AS name, 'GC=F' AS symbol, current_date - 5 AS day, 100 AS open_interest, 20.0 AS net_percent, 80.0 AS crowding")
    for name in ("fundamentals", "instruments", "snapshot", "economy", "rates", "futures_positions"):
        con.execute(f"COPY {name} TO '{(folder / f'{name}.parquet').as_posix()}'")
        tables_out[name] = {"about": "", "rows": 1, "updated": 1, "columns": [], "bytes": 1}
    (folder / "manifest.json").write_text(json.dumps({"tables": tables_out, "last_run": {"time": 1}}))
    company._cache.clear()


def daily(monkeypatch, closes, start, dividend_factor=1.0, splits=()):
    """Prices as charts see them, and the same without the dividend adjustment."""
    frame = bars([(c * dividend_factor,) * 4 for c in closes], start, tz="America/New_York")
    raw = pd.DataFrame({"close": closes, "split": 0.0}, index=frame.index, dtype=float)
    for day, ratio in splits:
        raw.loc[pd.Timestamp(day, tz="America/New_York"), "split"] = ratio
    monkeypatch.setattr(market, "candles", lambda s, i: (frame, market.Instrument(s, s, "USD", "America/New_York", "stock", "Test", "")))
    monkeypatch.setattr(market, "unadjusted", lambda s: raw)
    return frame


def test_figures_are_only_known_the_day_after_they_are_published(small_brain):
    f = company.filings("AAA")
    assert f.before(D("2023-02-11"))["revenue"] == 300
    assert f.before(D("2024-02-10"))["revenue"] == 300  # the 2023 report came out that day, so it counts from the next
    assert f.before(D("2024-02-11"))["revenue"] == 400
    assert f.before(D("2024-05-02"))["revenue"] == 430  # 400 for the year, plus 120, minus 90 a year earlier
    assert f.before(D("2023-02-10")) == {}


def test_two_share_classes_use_one_set_of_accounts(small_brain):
    assert company.filings("AAB").before(D("2024-02-11"))["revenue"] == 400
    assert company.filings("CCC") is None and company.filings("NONE") is None


def test_valuation_ignores_dividend_adjustment_and_counts_later_splits(small_brain, monkeypatch):
    frame = daily(monkeypatch, [40.0] * 30, "2024-02-05", dividend_factor=0.5, splits=[("2024-02-20", 2.0)])
    pe = company.attach(frame, "AAA", "1d", ["pe"])["company_pe"]
    # 40 a share, 10 shares filed that became 20, profit of 40. Before the report, last year's profit of 30.
    assert pe.loc["2024-02-12"] == pytest.approx(20) and pe.loc["2024-02-09"] == pytest.approx(800 / 30)


def test_shorter_bars_use_the_price_of_the_day_before(small_brain, monkeypatch):
    daily(monkeypatch, [40.0] * 10 + [80.0], "2024-02-12")
    hours = bars([(1, 1, 1, 1)] * 3, "2024-02-22 10:00", "h", "America/New_York")
    assert company.attach(hours, "AAA", "1h", ["pe"])["company_pe"].tolist() == [10, 10, 10]  # 80 is the close of that same day


def rules(op="below", value=15, name="pe"):
    figure = {"kind": "company", "name": name}
    return strategies.parse({"kind": "rules", "entry": {"conditions": [{"left": figure, "op": op, "right": {"kind": "number", "value": value}}]}, "stop": {"type": "percent", "value": 50}})


def test_backtest_on_company_figures_starts_when_they_do(small_brain, monkeypatch):
    daily(monkeypatch, [40.0] * 500, "2022-12-01")
    r = backtest.run(rules(value=12), "AAA", "1d")
    assert "Tested from 11 February 2023" in r["warnings"][0]
    first = pd.Timestamp(r["trades"][0]["entry_time"], unit="s").date()
    assert first == D("2024-02-12")  # known on the 11th, so bought at the next open. Until then price to earnings was 13.3

def test_python_strategies_can_name_company_figures(small_brain, monkeypatch):
    daily(monkeypatch, [40.0] * 500, "2022-12-01")
    code = 'def signals(df, ta):\n    return df["company_revenue_growth"] > 30, df["company_revenue_growth"] < 0\n'
    r = backtest.run(strategies.parse({"kind": "python", "code": code}), "AAA", "1d")
    assert pd.Timestamp(r["trades"][0]["entry_time"], unit="s").date() == D("2024-02-12") and not any("future" in w for w in r["warnings"])


def test_company_rules_explain_when_they_cannot_work(small_brain, monkeypatch):
    daily(monkeypatch, [40.0] * 100, "2024-03-01")
    with pytest.raises(TraderError, match="publication dates for CCC"):
        backtest.run(rules(), "CCC", "1d")
    with pytest.raises(TraderError, match="free cash yield"):
        backtest.run(rules(name="free_cash_yield"), "AAA", "1d")
    with pytest.raises(TraderError, match="company figures are"):
        rules(name="made_up")


def test_company_page_and_its_short_form(small_brain, monkeypatch):
    daily(monkeypatch, [40.0] * 100, "2024-03-01")
    monkeypatch.setattr(company, "next_report", lambda s: {"day": "2024-08-01", "estimate": True})
    page = TestClient(app, base_url="http://localhost").get("/api/company?symbol=aaa").json()
    assert page["source"] == "sec" and [y["revenue"] for y in page["years"]] == [300, 400]
    assert page["quarters"][-1]["revenue"] == 120 and page["ratios"]["debt_to_equity"] == 0.5
    assert page["ratios"]["pe"] == pytest.approx(400 / 45) and page["reports"][0] == {"day": "2024-05-01", "kind": "quarterly"}
    answer, failed = tools.call("get_company", {"symbol": "AAA"}, None)
    assert not failed and answer["years"][-1]["revenue"] == 400 and len(json.dumps(answer)) < 6000


def test_company_page_works_offline_from_the_brain(small_brain, monkeypatch):
    def offline(symbol):
        raise TraderError("offline")
    monkeypatch.setattr(market, "unadjusted", offline)
    monkeypatch.setattr(company, "next_report", lambda s: None)
    page = company.overview("AAA")
    assert page["ratios"]["pe"] == 10 and page["value"] == [] and page["years"]


def test_quarters_come_from_the_year_so_far():
    p = {(D("2024-01-01"), D("2024-03-31")): (10, False), (D("2024-01-01"), D("2024-06-30")): (25, False), (D("2024-01-01"), D("2024-12-31")): (70, False)}
    assert company._quarters(p) == {D("2024-03-31"): 10, D("2024-06-30"): 15}  # nothing says how the second half split


def test_screener(small_brain):
    assert [r["symbol"] for r in research.screen("US", [("pe", "max", 20)])["rows"]] == ["AAA", "AAB"]
    assert [r["symbol"] for r in research.screen("US", [("pe", "min", 20)])["rows"]] == ["CCC"]  # an unknown figure isn't a high one
    assert research.screen("Bursa Malaysia", [], shariah=True)["total"] == 1
    assert research.options()["markets"][0] == {"name": "US", "sectors": ["Tech"], "day": "2024-06-03"}
    with pytest.raises(TraderError):
        research.screen("US", [("pe; DROP TABLE x", "max", 1)])
    client = TestClient(app, base_url="http://localhost")
    assert client.post("/api/screen", json={"market": "US", "rules": [{"field": "pe", "side": "max", "value": 20}]}).json()["total"] == 2


def test_market_map_counts_a_company_once(small_brain):
    m = research.market_map("US")
    assert sorted(s["name"][:4] for s in m["shares"]) == ["Alph", "Beta", "Gamm"]
    assert research.economy()["futures"][0]["crowding"] == 80


def test_swings(small_brain, tmp_path):
    with pytest.raises(TraderError, match="next nightly"):  # a Brain from before the scores
        research.swings()
    folder, con = tmp_path / "brain", duckdb.connect()
    con.execute("CREATE TABLE swings(symbol VARCHAR, name VARCHAR, market VARCHAR, sector VARCHAR, easy_to_trade BOOLEAN, stale BOOLEAN, day DATE, chance DOUBLE, times_usual DOUBLE, expected_move DOUBLE, big_move DOUBLE, results_day DATE, why VARCHAR)")
    rows = [(f"T{i}", f"Tech {i}", "US", "Tech", i < 5, False, D("2024-06-03"), 5.0 + i, 1.0 + i / 5, 3.0, 9.0, D("2024-06-06") if i == 4 else None, "nothing unusual") for i in range(6)]
    rows += [("XLE", "XLE", "Funds", None, True, False, D("2024-06-03"), 4.0, 0.8, 2.0, 6.0, None, "nothing unusual"), ("MYR=X", "US dollar in ringgit", "Forex", None, True, False, D("2024-06-03"), 8.0, 1.5, 0.5, 1.6, None, "markets are nervous")]
    con.executemany(f"INSERT INTO swings VALUES({','.join('?' * 13)})", rows)
    con.execute("CREATE TABLE swings_test AS SELECT * FROM (VALUES ('US', 2023, 100, 4.0, 10.0), ('US', 2024, 300, 8.0, 14.0)) t(market, year, days, any_time, flagged)")
    manifest = json.loads((folder / "manifest.json").read_text())
    for name in ("swings", "swings_test"):
        con.execute(f"COPY {name} TO '{(folder / f'{name}.parquet').as_posix()}'")
        manifest["tables"][name] = {"about": "", "rows": 1, "updated": 1, "columns": [], "bytes": 1}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    tech = research.swings()["rows"]
    assert len(tech) == 1 and (tech[0]["shares"], tech[0]["top"], tech[0]["results"]) == (5, ["T4", "T3", "T2"], 1)  # T5 hardly trades
    us = research.swings("US shares")
    assert [r["symbol"] for r in us["rows"]][:2] == ["T4", "T3"] and us["rows"][0]["results_day"] == "2024-06-06"
    assert us["test"] == {"any_time": 7, "flagged": 13, "since": 2023, "until": 2024}  # weighted by days
    assert research.swings("Indices and funds")["rows"][0]["name"] == "Energy, US fund"
    client = TestClient(app, base_url="http://localhost")
    money = client.get("/api/swings", params={"group": "Currencies"}).json()
    assert money["rows"][0]["symbol"] == "MYR=X" and money["test"] is None
    assert client.get("/api/swings", params={"group": "Reddit"}).status_code == 400


def test_pages_say_so_without_the_brain():
    assert research.options()["ready"] is False
    with pytest.raises(TraderError, match="no data"):
        research.market_map("US")


def test_world_prices_survive_a_failed_refresh(monkeypatch):
    world._last.clear()
    quote = {"price": 5.0, "change": 1.0, "change_percent": 25.0, "day": "2024-01-02", "spark": [4, 5]}
    monkeypatch.setattr(world, "_fetch", lambda: {"^GSPC": quote})
    assert world.overview()["groups"][0]["items"][0]["price"] == 5
    world._last["tried"] = 0

    def broken():
        raise OSError
    monkeypatch.setattr(world, "_fetch", broken)
    assert world.overview()["groups"][0]["items"][0]["price"] == 5
    world._last.clear()
    with pytest.raises(TraderError):
        world.overview()
