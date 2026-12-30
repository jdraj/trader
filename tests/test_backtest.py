import numpy as np
import pandas as pd
import pytest
from conftest import bars

from trader import backtest, indicators, market
from trader.errors import TraderError
from trader.strategies import parse
from trader.strategy import Costs, signals

FREE = Costs(per_order=0, percent=0, per_unit=0, slippage_bps=0)
RULE = {"conditions": [{"left": {"kind": "price", "field": "close"}, "op": "above", "right": {"kind": "number", "value": 0}}]}


def play(rows, entry, exit_=(), lot=1, cash=1000, costs=FREE, least=0.0, **spec):
    df = bars(rows)
    flags = lambda on: [i in on for i in range(len(df))]
    s = parse({"entry": RULE, "exit": RULE, **spec})
    return backtest.simulate(df, flags(entry), flags(exit_), s, cash, costs, lot, least)


def test_signal_trades_at_next_open_not_signal_close():
    _, trades = play([(10, 10, 10, 10), (12, 12, 12, 12), (13, 13, 13, 13), (15, 15, 15, 15)], {0}, {2})
    assert (trades[0]["entry_price"], trades[0]["exit_price"]) == (12, 15)


def test_signal_on_last_bar_does_not_trade():
    assert play([(10, 10, 10, 10)] * 3, {2})[1] == []


def test_stop_counts_when_one_bar_touches_stop_and_target():
    _, t = play([(100,) * 4, (100, 120, 80, 100)], {0}, stop={"type": "percent", "value": 10}, target={"type": "percent", "value": 10})
    assert (t[0]["reason"], t[0]["exit_price"]) == ("stop loss", 90)


def test_gap_through_stop_fills_at_open():
    _, t = play([(100,) * 4, (100, 101, 99, 100), (70, 75, 65, 72)], {0}, stop={"type": "percent", "value": 10})
    assert t[0]["exit_price"] == 70


def test_short_profits_when_price_falls_and_stop_is_above():
    _, t = play([(100,) * 4, (100, 100, 100, 100), (80,) * 4, (80,) * 4], {0}, {1}, direction="short")
    assert t[0]["pnl"] == pytest.approx(200)
    _, t = play([(100,) * 4, (100, 115, 99, 100)], {0}, direction="short", stop={"type": "percent", "value": 10})
    assert t[0]["exit_price"] == pytest.approx(110)


def test_risk_sizing_loses_the_chosen_share():
    equity, t = play([(100,) * 4, (100, 100, 85, 90)], {0}, cash=10_000, stop={"type": "percent", "value": 10}, sizing={"type": "risk_percent", "value": 1})
    assert t[0]["qty"] == 10 and equity[-1] == pytest.approx(9900)


def test_never_spends_more_than_it_has_and_respects_lots():
    costs = Costs(per_order=3, percent=0.2, per_unit=0, slippage_bps=50)
    _, t = play([(1.5,) * 4] * 3, {0}, lot=100, cash=1000, costs=costs)
    q, p = t[0]["qty"], t[0]["entry_price"]
    assert q % 100 == 0 and q * p + costs.fee(q, p) <= 1000


def test_equity_matches_sum_of_trades():
    rng = np.random.default_rng(1)
    c = 100 * np.exp(np.cumsum(rng.normal(0, .02, 400)))
    o = np.r_[100, c[:-1]] * (1 + rng.normal(0, .004, 400))
    rows = np.c_[o, np.maximum(o, c) * 1.01, np.minimum(o, c) * .99, c]
    equity, t = play(rows, set(range(20, 400, 7)), set(range(25, 400, 11)), costs=Costs(), cash=10_000, stop={"type": "atr", "value": 1}, target={"type": "risk_multiple", "value": 2})
    assert len(t) > 20 and equity[-1] == pytest.approx(10_000 + sum(x["pnl"] for x in t))


@pytest.mark.parametrize("name", indicators.CATALOG)
def test_indicators_never_use_later_bars(name):
    df, _ = market.candles("DEMO:WILD", "1h")
    df = df.iloc[:400]
    full, cut = indicators.compute(df, name), indicators.compute(df.iloc[:250], name)
    for k in full:
        pd.testing.assert_series_equal(full[k].iloc[:250], cut[k], check_freq=False)


def test_rsi_and_atr_known_values():
    up = bars([(i, i + 1, i, i + 1) for i in range(1, 40)])
    assert indicators.compute(up, "rsi")["value"].iloc[-1] == 100
    assert indicators.compute(up, "atr")["value"].iloc[-1] == pytest.approx(1)
    flat = bars([(5, 5, 5, 5)] * 40)
    assert indicators.compute(flat, "rsi")["value"].iloc[-1] == 50


def test_crossing_needs_an_actual_cross():
    df = bars([(p,) * 4 for p in (1, 3, 4, 2, 5)])
    s = parse({"entry": {"conditions": [{"left": {"kind": "price", "field": "close"}, "op": "crosses_above", "right": {"kind": "number", "value": 2.5}}]}, "stop": {"type": "percent", "value": 5}})
    assert signals(s, df)[0].tolist() == [False, True, False, False, True]


@pytest.mark.parametrize("bad", [
    {}, {"entry": RULE}, {"entry": RULE, "exit": RULE, "sizing": {"type": "risk_percent", "value": 1}},
    {"kind": "python", "code": "x = 1"}, {"entry": RULE, "exit": RULE, "surprise": 1},
    {"entry": {"conditions": [{"left": {"kind": "indicator", "name": "nope"}, "op": "above", "right": {"kind": "number", "value": 1}}]}, "exit": RULE}])
def test_incomplete_strategies_are_refused(bad):
    with pytest.raises(TraderError):
        parse(bad)


def test_python_strategy_and_lookahead_warning():
    code = "def signals(df, ta):\n    return {}, ta.crosses_below(ta.ema(df, 5), ta.ema(df, 20))\n"
    good = parse({"kind": "python", "code": code.format("ta.crosses_above(ta.ema(df, 5), ta.ema(df, 20))")})
    r = backtest.run(good, "DEMO:TREND", "1d")
    assert r["summary"]["trades"] > 10 and not any("future" in w for w in r["warnings"])
    cheat = parse({"kind": "python", "code": code.format("df['close'].shift(-1) > df['close']")})
    assert any("future" in w for w in backtest.run(cheat, "DEMO:TREND", "1d")["warnings"])


def test_python_errors_name_the_line():
    with pytest.raises(TraderError, match="line 2.*NameError"):
        backtest.run(parse({"kind": "python", "code": "def signals(df, ta):\n    return oops, 1\n"}), "DEMO:TREND", "1d")


def test_python_strategy_cannot_see_the_app_environment(monkeypatch):
    monkeypatch.setenv("SECRET_TOKEN", "x")
    code = "import os\ndef signals(df, ta):\n    assert 'SECRET_TOKEN' not in os.environ\n    return df.close > 0, df.close < 0\n"
    backtest.run(parse({"kind": "python", "code": code}), "DEMO:TREND", "1d")


def test_report_parts_months_and_dates():
    s = parse({"entry": RULE, "exit": {"conditions": []}, "stop": {"type": "percent", "value": 5}})
    r = backtest.run(s, "DEMO:TREND", "1d", start="2023-01-01", end="2024-12-31")
    a, b = r["parts"]["tuning"]["total_return"], r["parts"]["unseen"]["total_return"]
    assert (1 + a / 100) * (1 + b / 100) == pytest.approx(1 + r["summary"]["total_return"] / 100)
    assert r["bars"] == 731 and len(r["monthly"]) == 24
    assert np.prod([1 + m["value"] / 100 for m in r["monthly"]]) == pytest.approx(1 + r["summary"]["total_return"] / 100, rel=.002)
    with pytest.raises(TraderError, match="bars"):
        backtest.run(s, "DEMO:TREND", "1d", start="2024-12-01", end="2024-12-10")


def test_forming_bar_is_dropped():
    df = bars([(1,) * 4] * 3, "2024-01-01", "D", "America/New_York")
    at = pd.Timestamp("2024-01-03 15:00", tz="America/New_York").timestamp()
    assert len(market.closed_bars(df, "1d", at)) == 2
    hourly = bars([(1,) * 4] * 3, "2024-01-01 09:30", "h")
    assert len(market.closed_bars(hourly, "1h", pd.Timestamp("2024-01-01 11:31", tz="UTC").timestamp())) == 2


def test_yahoo_data_is_normalised(monkeypatch):
    import yfinance

    class Ticker:
        history_metadata = {"currency": "MYR", "exchangeTimezoneName": "Asia/Kuala_Lumpur", "instrumentType": "EQUITY", "longName": "Maybank"}

        def __init__(self, symbol): pass

        def history(self, **kw):
            i = pd.date_range("2024-01-01", periods=3, tz="Asia/Kuala_Lumpur")
            return pd.DataFrame({"Open": [1, 2, np.nan], "High": [1, 1.9, 3], "Low": [1, 2, 3], "Close": [1, 2, 3], "Volume": [5, 5, 5], "Dividends": 0, "Stock Splits": 0}, index=i)
    monkeypatch.setattr(yfinance, "Ticker", Ticker)
    df, info = market.candles("1155.kl", "1d")
    assert (info.currency, info.kind, info.lot, len(df)) == ("MYR", "stock", 100, 2) and list(df) == market.COLUMNS
    assert df.high.iloc[1] == 2


def test_small_accounts_buy_parts_of_a_us_share():
    rows = [(200,) * 4, (200,) * 4, (220,) * 4]
    assert play(rows, {0}, cash=100)[1] == []
    equity, trades = play(rows, {0}, cash=100, lot=0.0001, least=5)
    assert trades[0]["qty"] == 0.5 and equity[-1] == pytest.approx(110)
    assert play(rows, {0}, cash=4, lot=0.0001, least=5)[1] == []
    assert play([(3,) * 4] * 3, {0}, cash=4.5, lot=0.0001, least=5)[1][0]["qty"] == 1  # too small for a part, but enough for a whole one
