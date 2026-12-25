import json

import numpy as np
import pandas as pd
import pytest

from tests.conftest import bars
from trader import market, study
from trader.ai import tools
from trader.errors import TraderError


def path(*corners, wiggle=0.3):
    """Bars that go in straight lines through (bar, price) corners."""
    p = np.interp(np.arange(corners[-1][0] + 1), *zip(*corners))
    return bars([(x, x + wiggle, x - wiggle, x) for x in p])


def on(monkeypatch, frame):
    monkeypatch.setattr(market, "candles", lambda s, i: (frame, market.Instrument(s, s, "USD", "UTC", "stock", "Test", "")))


def chart_time(frame, i):
    return int(frame.index[i].timestamp())


def test_turns_are_the_real_highs_and_lows():
    f = path((0, 100), (20, 120), (30, 110), (50, 140))
    found = study.turns(f["high"].to_numpy(), f["low"].to_numpy(), np.full(len(f), 5.0))
    assert found == [(0, 99.7, "low"), (20, 120.3, "high"), (30, 109.7, "low"), (50, 140.3, "high")]
    flat = np.full(80, 10.0)
    assert study.turns(flat, flat, np.full(80, 0.001)) == []


def test_fibonacci_runs_from_the_start_to_the_end_of_the_move(monkeypatch):
    f = path((0, 120), (30, 100), (80, 200), (100, 150))
    on(monkeypatch, f)
    r = study.make("X", "1d")
    fib = next(x for x in r["fibonacci"] if x["from"][1] == 99.7 and x["to"][1] == 200.3)
    assert fib["levels"]["50%"] == pytest.approx(150) and fib["levels"]["23.6%"] == pytest.approx(200.3 - 0.236 * 100.6, abs=0.01)
    assert fib["retraced_now_%"] == 50
    shape, = study.shapes("x", "1d", r["study"], [{"id": fib["id"], "label": "Rise", "kind": None, "points": None}])
    assert shape["kind"] == "fib" and shape["by"] == "ai" and shape["text"] == "Rise"
    assert shape["points"] == [{"t": chart_time(f, 30), "p": 99.7}, {"t": chart_time(f, 80), "p": 200.3}]


def test_a_move_that_was_undone_has_no_fibonacci(monkeypatch):
    on(monkeypatch, path((0, 100), (40, 150), (80, 80), (90, 85)))
    assert not any(x["from"][1] < 101 and x["to"][1] > 149 for x in study.make("X", "1d")["fibonacci"])


def test_trend_line_holds_and_a_broken_one_is_left_out(monkeypatch):
    rising = [(0, 112), (10, 100), (20, 120), (40, 115), (55, 140), (70, 130), (85, 155), (100, 145), (108, 153)]  # lows rise by half a point a bar
    on(monkeypatch, path(*rising))
    lines = [x for x in study.make("X", "1d")["trend_lines"] if x["is"] == "support"]
    assert lines[0]["touches"] == 4 and lines[0]["price_now"] == pytest.approx(148.7, abs=0.5)
    on(monkeypatch, path(*rising[:-1], (130, 90)))
    assert not any(x["is"] == "support" and x["from"][1] == 99.7 for x in study.make("X", "1d")["trend_lines"])


def test_level_where_price_turned_three_times(monkeypatch):
    on(monkeypatch, path((0, 110), (15, 100), (30, 120), (45, 100), (60, 120), (75, 100), (90, 111)))
    rows = study.make("X", "1d")["levels"]["rows"]
    assert {(round(x[1], 1), x[3]) for x in rows} >= {(99.7, 3), (120.3, 2)}


@pytest.mark.parametrize("symbol", list(market.DemoProvider.SYMBOLS))
@pytest.mark.parametrize("interval", list(market.INTERVALS))
def test_every_find_can_be_drawn_and_stays_short(symbol, interval):
    r = study.make(symbol, interval, 400)
    assert len(json.dumps(r, separators=(",", ":"))) < 8000
    ids = [x[0] for x in r["levels"]["rows"]] + [x["id"] for k in ("trend_lines", "channels", "fibonacci") for x in r[k]]
    made = study.shapes(symbol, interval, r["study"], [{"id": i, "label": "", "kind": None, "points": None} for i in ids])
    frame = market.candles(symbol, interval)[0]
    times = set(market.chart_times(frame.index).tolist())
    for s in made:
        assert len(s["points"]) == study.POINTS[s["kind"]]
        assert all(p["t"] in times and p["p"] > 0 for p in s["points"])


def test_flat_or_short_charts_dont_fail(monkeypatch):
    on(monkeypatch, bars([(10, 10, 10, 10)] * 90))
    r = study.make("X", "1d")
    json.dumps(r, allow_nan=False)
    assert r["fibonacci"] == r["trend_lines"] == []
    on(monkeypatch, bars([(10, 10, 10, 10)] * 20))
    with pytest.raises(TraderError, match="only 20 bars"):
        study.make("X", "1d")


def test_assistant_draws_its_own_points(monkeypatch):
    f = path((0, 100), (99, 200))
    on(monkeypatch, f)
    events = []

    def draw(*drawings, **more):
        return tools.call("draw_on_chart", {"symbol": "x", "drawings": list(drawings), **more}, events.append)
    saturday = {"kind": "trend", "points": [{"time": "2024-01-05 13:00", "price": 104}, {"time": "2024-02-01", "price": 131}], "label": "Mine"}
    assert draw(saturday, {"kind": "level", "points": [{"price": 150}]}, {"kind": "vertical", "points": [{"time": "2024-05-01"}], "label": "Results"},
                add_indicators=[{"name": "ema", "params": {"length": 50}}]) == ({"drawn": 3}, False)
    e = events[0]
    assert e["symbol"] == "X" and not e["keep"] and e["indicators"] == [{"name": "ema", "params": {"length": 50, "source": "close"}}]
    assert e["shapes"][0]["points"][0] == {"t": chart_time(f, 4), "p": 104}
    assert e["shapes"][2]["points"][0]["t"] == pd.Timestamp("2024-05-01").timestamp()
    for bad in ({"kind": "fib", "points": [{"time": "2024-01-05", "price": 104}]}, {"kind": "level", "points": [{"price": 1}]}, {"label": "x"},
                {"kind": "trend", "points": [{"time": "2020-01-05", "price": 104}, {"time": "2024-02-01", "price": 131}]},
                {"kind": "ray", "points": [{"time": "soon", "price": 104}, {"time": "2024-02-01", "price": 131}]}, {"id": "F1"},
                {"kind": "text", "points": [{"time": "2024-02-01", "price": 131}]}):
        result, failed = draw(bad)
        assert failed and result["error"], bad
    assert len(events) == 1


def test_ids_only_work_on_the_chart_they_came_from():
    r = study.make("DEMO:TREND", "1d")
    asked = [{"id": r["levels"]["rows"][0][0], "label": "", "kind": None, "points": None}]
    assert study.shapes("DEMO:TREND", "1d", r["study"], asked)
    for symbol, interval, key in (("DEMO:CHOP", "1d", r["study"]), ("DEMO:TREND", "1h", r["study"]), ("DEMO:TREND", "1d", "gone")):
        with pytest.raises(TraderError):
            study.shapes(symbol, interval, key, asked)
