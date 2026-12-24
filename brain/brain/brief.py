"""The one-page brief the AI starts from. Kept small on purpose: everything else is one question away."""
import json

import pandas as pd

from . import store

LIMIT = 9_000  # characters


def _n(v, digits=1):
    if v is None or pd.isna(v):
        return None
    return round(float(v), digits) if digits else round(float(v))


def _table(frame: pd.DataFrame, columns: dict[str, int | None]) -> dict:
    return {"columns": list(columns), "rows": [[(v if d is None else _n(v, d)) for v, d in zip(row, columns.values())] for row in frame[list(columns)].itertuples(index=False)]}


def build() -> dict:
    s = store.load("snapshot")
    if s is None:
        raise store.BrainError("There's no snapshot to make a brief from yet.")
    s = s[~s["stale"]]
    m = store.manifest()
    out = {"units": "percent unless a column says price", "note": "A one-day move above 40 percent is often a share split or consolidation that Yahoo has not adjusted yet", "last_day": {k: str(v)[:10] for k, v in s.groupby("market")["day"].max().items()}}
    if problems := m.get("last_run", {}).get("problems"):
        out["data_problems"] = {k: v[:160] for k, v in problems.items()}
    moves = {"name": None, "price": 2, "change_1d": 1, "change_1m": 1, "change_1y": 1, "above_200_day": 1}
    for title, market in (("indices", "Indices"), ("commodities", "Commodities"), ("forex", "Forex"), ("crypto", "Crypto")):
        part = s[s["market"] == market].copy()
        if market == "Crypto":
            part = part.sort_values("value_traded", ascending=False).head(5)
        out[title] = _table(part, moves | ({"price": 4} if market == "Forex" else {}))

    r = store.load("rates")
    if r is not None:
        r = r.dropna(subset=["us_2y", "us_10y"])
        now, month = r.iloc[-1], r.iloc[-22]
        out["us_rates"] = {"day": str(now["day"])[:10], **{k: _n(now[k], 2) for k in ("us_3m", "us_2y", "us_10y", "us_30y")},
                           "10y_minus_2y": _n(now["us_10y"] - now["us_2y"], 2), "10y_change_1m": _n(now["us_10y"] - month["us_10y"], 2)}
    e = store.load("economy")
    if e is not None:
        e = e.sort_values("period")
        latest = e.groupby(["country", "indicator"]).tail(1).assign(before=e.groupby(["country", "indicator"])["value"].shift())
        latest["period"] = latest["period"].astype(str).str[:7]
        out["economy"] = _table(latest.sort_values(["country", "indicator"]), {"country": None, "indicator": None, "unit": None, "period": None, "value": 2, "before": 2})
    f = store.load("futures_positions")
    if f is not None:
        f = f.sort_values("day").groupby("name").tail(1)
        f = f[(f["crowding"] >= 90) | (f["crowding"] <= 10)].sort_values("crowding")
        out["crowded_futures_bets"] = {"meaning": "0 is the most bearish and 100 the most bullish in three years", **_table(f, {"name": None, "crowding": 0, "net_percent": 1})}
    for market, title in (("US", "us_shares"), ("Bursa Malaysia", "bursa_shares")):
        part = s[(s["market"] == market) & s["easy_to_trade"]]
        if part.empty:
            continue
        sectors = part.groupby("sector").agg(shares=("symbol", "size"), change_1d=("change_1d", "median"), change_1m=("change_1m", "median"), change_1y=("change_1y", "median")).reset_index()
        sectors = sectors[sectors["shares"] >= 5].sort_values("change_1m", ascending=False)
        unusual = part[(part["move_size"].abs() >= 3) & (part["volume_vs_usual"] >= 1.5)]
        unusual = unusual.reindex(unusual["move_size"].abs().sort_values(ascending=False).index).head(8)
        strong = part[(part["above_200_day"] > 0)].sort_values("strength_rank", ascending=False).head(8)
        weak = part.sort_values("strength_rank").head(5)
        short = {"symbol": None, "name": None, "change_1m": 1, "change_1y": 1, "rsi_14": 0} | ({"pe": 1} if market == "US" else {})
        out[title] = {"followed": len(part), "above_200_day_average": _n(100 * (part["above_200_day"] > 0).mean(), 0), "rose_last_day": _n(100 * (part["change_1d"] > 0).mean(), 0),
                      "within_2_of_1y_high": int((part["from_1y_high"] > -2).sum()), "within_2_of_1y_low": int((part["from_1y_low"] < 2).sum()),
                      "typical_share_by_sector": _table(sectors, {"sector": None, "shares": 0, "change_1d": 1, "change_1m": 1, "change_1y": 1}),
                      "unusual_moves": _table(unusual, {"symbol": None, "name": None, "change_1d": 1, "move_size": 1, "volume_vs_usual": 1}),
                      "strongest": _table(strong, short), "weakest": _table(weak, short)}
    store._write_json(store.DATA / "brief.json", out)
    size = len(text(out))
    if size > LIMIT:
        raise store.BrainError(f"The brief grew to {size} characters. The limit is {LIMIT}, to keep AI use low.")
    return out


def text(brief: dict | None = None) -> str:
    brief = brief or json.loads((store.DATA / "brief.json").read_text())
    return json.dumps(brief, separators=(",", ":"), ensure_ascii=False)
