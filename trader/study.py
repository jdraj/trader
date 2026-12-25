"""Finds the turning points, levels, trend lines and Fibonacci retracements on a chart, and turns the chosen ones into drawings.

The app does the measuring, so the AI only has to choose. It gets each find with a short id and draws it by that id, which keeps
its lines on real highs and lows and costs few tokens.
"""
import itertools
import threading
import uuid
from collections import OrderedDict

import numpy as np
import pandas as pd

from . import indicators, market
from .errors import TraderError

FIB = (0, 0.236, 0.382, 0.5, 0.618, 0.786, 1)  # as in web/src/charts/drawings.ts
POINTS = {"level": 1, "trend": 2, "ray": 2, "channel": 3, "box": 2, "fib": 2, "vertical": 1, "text": 1}
LARGER = {"1m": "15m", "5m": "1h", "15m": "1d", "30m": "1d", "1h": "1d", "1d": "1wk"}
MIN_BARS, MAX_BARS, KEEP = 60, 400, 40

_studies: OrderedDict[str, dict] = OrderedDict()
_guard = threading.Lock()


def _num(v):
    return None if v is None or not np.isfinite(v) else float(f"{v:.6g}")


def _stamp(ts, interval: str) -> str:
    return ts.strftime("%Y-%m-%d" if interval in ("1d", "1wk") else "%Y-%m-%d %H:%M")


def turns(high: np.ndarray, low: np.ndarray, size: np.ndarray) -> list[tuple[int, float, str]]:
    """Highs and lows that price then moved away from by at least `size`. The last one is still open: price may go further."""
    top = bottom = 0
    found, way = [], None
    for i in range(1, len(high)):
        if way != "down" and high[i] > high[top]:
            top = i
        if way != "up" and low[i] < low[bottom]:
            bottom = i
        if way != "down" and top < i and high[top] - low[i] >= size[i]:
            found.append((top, float(high[top]), "high"))
            way, bottom = "down", i
        elif way != "up" and bottom < i and high[i] - low[bottom] >= size[i]:
            found.append((bottom, float(low[bottom]), "low"))
            way, top = "up", i
    if way:
        found.append((bottom, float(low[bottom]), "low") if way == "down" else (top, float(high[top]), "high"))
    return found


def _major(high, low, atr):
    for k in (2, 2.5, 3, 4, 5, 6.5, 8, 10, 13):
        found = turns(high, low, atr * k)
        if len(found) <= 13:
            break
    return found


def _levels(pivots, price, near):
    """Prices where the chart turned at least twice."""
    groups: list[list] = []
    for p in sorted(pivots, key=lambda x: x[1]):
        if groups and p[1] - groups[-1][0][1] <= 1.2 * near:
            groups[-1].append(p)
        else:
            groups.append([p])
    out = [{"price": float(np.mean([p[1] for p in g])), "turns": len(g), "last": max(p[0] for p in g)} for g in groups if len(g) > 1]
    last = max((p[0] for p in pivots), default=1) or 1
    out.sort(key=lambda x: -(x["turns"] + 1.5 * x["last"] / last))
    keep = out[:6]
    for above in (True, False):  # the nearest on either side matters most, however few turns it had
        side = [x for x in out if (x["price"] >= price) == above]
        nearest = min(side, key=lambda x: abs(x["price"] - price), default=None)
        if nearest and nearest not in keep:
            keep.append(nearest)
    return sorted(keep, key=lambda x: -x["price"])


def _fibs(major, high, low, close, near):
    """Moves worth measuring: the newest ones and the largest rise and fall, unless price has undone them completely."""
    legs = [(a, b) for a, b in itertools.pairwise(major)][-3:]
    for first, second, sign in (("low", "high", 1), ("high", "low", -1)):
        moves = [(sign * (b[1] - a[1]), a, b) for a, b in itertools.combinations(major, 2) if a[2] == first and b[2] == second]
        if moves:
            legs.append(max(moves, key=lambda x: x[0])[1:])
    out, seen = [], set()
    for a, b in legs:
        size = abs(b[1] - a[1])
        if (a[0], b[0]) in seen or size < 6 * near:
            continue
        seen.add((a[0], b[0]))
        up = b[1] > a[1]
        after_low, after_high = low[b[0]:].min(), high[b[0]:].max()
        deepest = (b[1] - after_low if up else after_high - b[1]) / size
        if deepest >= 1 or (after_high > b[1] + near if up else after_low < b[1] - near):  # undone, or no longer the end of the move
            continue
        out.append({"from": a, "to": b, "deepest": deepest, "now": (b[1] - close if up else close - b[1]) / size})
    return sorted(out, key=lambda x: -abs(x["to"][1] - x["from"][1]))[:4]


def _lines(pivots, kind, close, near):
    """Straight lines along rising or falling turns that no close has broken since."""
    points, n, found = [p for p in pivots if p[2] == kind], len(close), []
    side = 1 if kind == "low" else -1
    at = np.arange(n)
    for a, b in itertools.combinations(points, 2):
        if b[0] - a[0] < 8:
            continue
        slope = (b[1] - a[1]) / (b[0] - a[0])
        line = a[1] + slope * (at - a[0])
        if line[-1] <= 0 or (side * (close - line))[a[0]:].min() < -near:
            continue
        touched = [p for p in points if p[0] >= a[0] and abs(p[1] - line[p[0]]) <= near]
        far = abs(close[-1] - line[-1]) / near
        if far > 12:  # too far from the price to matter now
            continue
        found.append({"a": a, "b": max(touched, key=lambda p: p[0]), "slope": slope, "touches": len(touched), "now": float(line[-1]),
                      "score": 2 * len(touched) + 2 * (touched[-1][0] - a[0]) / n - far / 8})
    out = []
    for x in sorted(found, key=lambda x: -x["score"]):
        if all(abs(x["now"] - y["now"]) > 2 * near and x["a"] != y["a"] for y in out):
            out.append(x)
    return out[:2]


def _channel(line, pivots, kind, high, low, near):
    """The parallel on the other side of a trend line, if price turned there at least twice."""
    a, n = line["a"], len(high)
    base = a[1] + line["slope"] * (np.arange(n) - a[0])
    side = 1 if kind == "low" else -1
    other = [(side * (p[1] - base[p[0]]), p) for p in pivots if p[2] != kind and p[0] >= a[0]]
    if len(other) < 2:
        return None
    gap, far = max(other, key=lambda x: x[0])
    touches = len([g for g, _ in other if gap - g <= 1.5 * near])
    if touches < 2 or gap < 4 * near or (side * ((high if side > 0 else low) - base))[a[0]:].max() > gap + 1.5 * near:
        return None
    return {"far": far, "touches": touches, "other_now": float(base[-1] + side * gap)}


def _state(frame, interval) -> dict:
    """Where the price is, in a few numbers."""
    close = frame["close"]
    last = float(close.iloc[-1])

    def value(name, **p):
        return indicators.compute(frame, name, p)
    out = {}
    for n in (20, 50, 200):
        s = value("sma", length=n)["value"]
        if len(s) > n + 10:
            out[f"average_{n}"] = {"value": _num(s.iloc[-1]), "price_vs_it_%": round(100 * (last / s.iloc[-1] - 1), 1),
                                   "its_change_10_bars_%": round(100 * (s.iloc[-1] / s.iloc[-11] - 1), 1)}
    macd, adx = value("macd"), value("adx")
    out |= {"rsi_14": _num(round(value("rsi")["value"].iloc[-1], 1)), "adx_14": _num(round(adx["value"].iloc[-1], 1)),
            "macd_histogram": [_num(v) for v in macd["histogram"].iloc[-3:]], "change_20_bars_%": round(100 * (last / close.iloc[-21] - 1), 1)}
    if frame["volume"].iloc[-60:].sum() > 0:
        out["volume_last_5_closed_vs_50_average"] = _num(round(frame["volume"].iloc[-6:-1].mean() / max(frame["volume"].iloc[-51:-1].mean(), 1e-9), 2))
    if interval == "1d" and len(close) >= 252:
        out["52_week_high_low"] = [_num(frame["high"].iloc[-252:].max()), _num(frame["low"].iloc[-252:].min())]
    return out


def make(symbol: str, interval: str, bars: int = 200) -> dict:
    """Measures the last `bars` bars. The result is short enough to send to an AI, and its ids work in `shapes`."""
    frame, info = market.candles(symbol, interval)
    if len(frame) < MIN_BARS:
        raise TraderError(f"{info.symbol} has only {len(frame)} bars at this size, too few to analyze. Try a smaller bar size.")
    atr_all = indicators.compute(frame, "atr")["value"].bfill()
    part = frame.iloc[-max(MIN_BARS, min(MAX_BARS, bars)):]
    high, low, close = (part[k].to_numpy() for k in ("high", "low", "close"))
    atr = np.maximum(atr_all.iloc[-len(part):].to_numpy(), close * 1e-5)
    near, price, times = float(atr[-1]) * 0.5, float(close[-1]), market.chart_times(part.index)
    day = lambda i: _stamp(part.index[i], interval)
    major, minor = _major(high, low, atr), turns(high, low, atr * 1.5)
    pivots = sorted({*major[:-1], *minor[:-1]})  # without the open ones, where price hasn't turned yet
    at = lambda p: {"t": int(times[p[0]]), "p": p[1]}
    on = lambda p: [day(p[0]), _num(p[1])]
    draw: dict[str, dict] = {}
    levels, fibs, lines, channels = [], [], [], []
    for n, x in enumerate(_levels(pivots, price, near), 1):
        draw[f"L{n}"] = {"kind": "level", "points": [{"t": int(times[x["last"]]), "p": _num(x["price"])}]}
        levels.append([f"L{n}", _num(x["price"]), round(100 * (x["price"] / price - 1), 1), x["turns"], day(x["last"])])
    for n, x in enumerate(_fibs(major, high, low, price, near), 1):
        a, b = x["from"], x["to"]
        draw[f"F{n}"] = {"kind": "fib", "points": [at(a), at(b)]}
        steps = {f"{f * 100:g}%": b[1] + (a[1] - b[1]) * f for f in FIB[1:-1]}
        fibs.append({"id": f"F{n}", "from": on(a), "to": on(b), "retraced_now_%": round(100 * x["now"]), "deepest_retrace_%": round(100 * x["deepest"]),
                     "levels": {k: _num(v) for k, v in steps.items()},
                     "price_turned_at": [k for k, v in steps.items() if any(p[0] > b[0] and abs(p[1] - v) <= near for p in pivots)]})
    for kind, name in (("low", "support"), ("high", "resistance")):
        for x in _lines(pivots, kind, close, near):
            n = len(lines) + 1
            draw[f"T{n}"] = {"kind": "ray", "points": [at(x["a"]), at(x["b"])]}
            lines.append({"id": f"T{n}", "is": name, "from": on(x["a"]), "through": on(x["b"]), "touches": x["touches"], "price_now": _num(x["now"])})
            c = _channel(x, pivots, kind, high, low, near)
            if c:
                m = len(channels) + 1
                draw[f"C{m}"] = {"kind": "channel", "points": [at(x["a"]), {"t": int(times[-1]), "p": x["now"]}, at(c["far"])]}
                channels.append({"id": f"C{m}", "along": f"T{n}", "other_side_touches": c["touches"], "bounds_now": sorted([_num(x["now"]), _num(c["other_now"])])})
    key = uuid.uuid4().hex[:6]
    with _guard:
        _studies[key] = {"symbol": info.symbol, "interval": interval, "draw": draw}
        while len(_studies) > KEEP:
            _studies.popitem(last=False)
    recent, older = part.iloc[-20:], part.iloc[:-20]
    step = max(1, len(older) // 20)
    chunks = [older.iloc[i:i + step] for i in range(0, len(older), step)]
    out = {
        "study": key, "symbol": info.symbol, "name": info.name, "currency": info.currency, "bar_size": interval, "source": info.source,
        "bars": len(part), "from": day(0), "last_bar": day(-1), "last_bar_is_forming": len(market.closed_bars(frame, interval)) < len(frame),
        "price": _num(price), "typical_bar_range": _num(atr[-1]), "now": _state(frame, interval),
        "turning_points": {"columns": ["time", "price", "is"], "rows": [[*on(p), p[2]] for p in major], "note": "The last one isn't confirmed yet"},
        "levels": {"columns": ["id", "price", "distance_%", "turns_there", "last_turn"], "rows": levels},
        "trend_lines": lines, "channels": channels, "fibonacci": fibs,
        "older_bars": {"columns": ["from", "high", "low", "close"], "bars_per_row": step, "rows": [[day(i * step), _num(c["high"].max()), _num(c["low"].min()), _num(c["close"].iloc[-1])] for i, c in enumerate(chunks)]},
        "last_20_bars": {"columns": ["time", "open", "high", "low", "close", "volume"], "rows": [[_stamp(ts, interval), *(_num(r[k]) for k in market.COLUMNS[:4]), int(r["volume"])] for ts, r in recent.iterrows()]},
    }
    if larger := LARGER.get(interval):
        try:
            big = market.candles(symbol, larger)[0]
            if len(big) >= MIN_BARS:
                out["larger_bars"] = {"bar_size": larger, **{k: v for k, v in _state(big, larger).items() if k.startswith(("average", "rsi", "adx", "52"))}}
        except TraderError:
            pass  # helpful, not needed
    return out


def _custom(d: dict, frame: pd.DataFrame, interval: str) -> list[dict]:
    need, points = POINTS[d["kind"]], d["points"] or []
    if len(points) != need:
        raise TraderError(f"A {d['kind']} needs {need} {'point' if need == 1 else 'points'}.")
    times, last, out = market.chart_times(frame.index), float(frame["close"].iloc[-1]), []
    for p in points:
        price = p["price"] if p["price"] is not None or d["kind"] != "vertical" else last
        if price is None or not last / 50 <= price <= last * 50:
            raise TraderError(f"Give a price near this chart's prices. The last one is {_num(last)}.")
        if p["time"] is None:
            if d["kind"] != "level":
                raise TraderError(f"Each point of a {d['kind']} needs a time.")
            t = int(times[-1])
        else:
            try:
                t = int(pd.Timestamp(p["time"]).tz_localize(None).timestamp())
            except ValueError as e:
                raise TraderError("Write times like 2026-01-31 or 2026-01-31 14:30, in the exchange's time.") from e
            if t < times[0]:
                raise TraderError(f"The chart starts at {_stamp(frame.index[0], interval)}.")
            if t <= times[-1]:
                t = int(times[np.searchsorted(times, t, side="right") - 1])
            elif t > times[-1] + 400 * market.INTERVALS[interval]:
                raise TraderError("That time is too far ahead for this chart.")
        out.append({"t": t, "p": price})
    if len(out) > 1 and out[0]["t"] == out[1]["t"]:
        raise TraderError(f"The first two points of a {d['kind']} need different times.")
    return out


def shapes(symbol: str, interval: str, study: str | None, drawings: list[dict]) -> list[dict]:
    """Drawings for the chart, from the ids of a study or from points of the caller's own."""
    symbol = market.clean_symbol(symbol)
    with _guard:
        known = _studies.get(study or "")
    out, frame = [], None
    for d in drawings:
        if d["id"]:
            if not known:
                raise TraderError("That study is no longer available. Call study_chart again and use its new ids.")
            if (known["symbol"], known["interval"]) != (symbol, interval):
                raise TraderError(f"That study is of {known['symbol']} at {known['interval']}, not {symbol} at {interval}.")
            if d["id"] not in known["draw"]:
                raise TraderError(f"The study has no {d['id']}. It has: {', '.join(known['draw']) or 'nothing to draw'}.")
            made = known["draw"][d["id"]]
        elif d["kind"]:
            frame = market.candles(symbol, interval)[0] if frame is None else frame
            made = {"kind": d["kind"], "points": _custom(d, frame, interval)}
        else:
            raise TraderError("Give each drawing the id of something the study found, or a kind with points.")
        if made["kind"] == "text" and not d["label"]:
            raise TraderError("A text needs a label.")
        out.append({"id": uuid.uuid4().hex[:12], "by": "ai", "text": d["label"], **made})
    return out
