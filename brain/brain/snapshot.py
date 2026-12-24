"""One row per symbol with everything worked out, so nobody has to send raw prices to an AI to learn how a share is doing."""
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import store

LIQUID = {"US": 20e6, "Bursa Malaysia": 1e6}  # average value traded a day, in local currency
FLOWS = ("revenue", "net_income", "operating_income", "operating_cash", "capital_spending")
LEVELS = ("assets", "liabilities", "equity", "long_term_debt", "cash")


def _rsi(close: pd.Series, length=14) -> float:
    move = close.diff()
    up = move.clip(lower=0).ewm(alpha=1 / length, adjust=False).mean().iloc[-1]
    down = (-move.clip(upper=0)).ewm(alpha=1 / length, adjust=False).mean().iloc[-1]
    return 100.0 if down == 0 else 100 - 100 / (1 + up / down)


def price_row(p: pd.DataFrame) -> dict:
    """p: one symbol's daily bars, oldest first, without a bar that is still trading."""
    c, n = p["close"].astype(float).reset_index(drop=True), len(p)
    last = c.iloc[-1]

    def ret(days):
        return 100 * (last / c.iloc[-1 - days] - 1) if n > days else None

    daily = c.pct_change()
    usual = daily.iloc[-61:-1].std() if n > 61 else None
    value = (p["close"].astype(float) * p["volume"]).iloc[-20:].mean()
    volume = p["volume"].reset_index(drop=True)
    average = volume.iloc[-21:-1].mean() if n > 21 else 0
    year = p.iloc[-252:]
    return {"day": p["day"].iloc[-1], "price": last, "change_1d": ret(1), "change_1w": ret(5), "change_1m": ret(21), "change_3m": ret(63), "change_6m": ret(126),
            "change_1y": ret(252), "momentum_12_1": 100 * (c.iloc[-22] / c.iloc[-253] - 1) if n > 252 else None,
            "volatility": 100 * daily.iloc[-60:].std() * 252 ** 0.5 if n > 60 else None, "move_size": daily.iloc[-1] / usual if usual else None,
            "rsi_14": _rsi(c) if n > 30 else None, "above_200_day": 100 * (last / c.iloc[-200:].mean() - 1) if n >= 200 else None,
            "from_1y_high": 100 * (last / year["high"].astype(float).max() - 1), "from_1y_low": 100 * (last / year["low"].astype(float).min() - 1),
            "volume_vs_usual": volume.iloc[-1] / average if average else None, "value_traded": value}


def _known(facts: pd.DataFrame, metric: str, asof: date) -> pd.DataFrame:
    """The figures for one metric as they were known on a day: the latest version of each period, from the label with the newest figures."""
    f = facts[(facts["metric"] == metric) & (facts["filed"] < asof)]
    if f.empty:
        return f
    f = f.sort_values("filed")
    versions = f.groupby(["label_rank", "period_start", "period_end"], dropna=False)["value"]
    f = f.assign(changed=versions.transform("max") - versions.transform("min") > 0.05 * versions.transform("max").abs())
    f = f.drop_duplicates(["label_rank", "period_start", "period_end"], keep="last")
    latest = f[f["period_end"] == f["period_end"].max()]
    # The first label is best, except that total revenue is the largest: some labels cover only part of it, such as an insurer's fees.
    label = latest.loc[latest["value"].idxmax(), "label_rank"] if metric == "revenue" else latest["label_rank"].min()
    main = f[f["label_rank"] == label]
    # Some companies use one label in quarterly reports and another in yearly ones. Fill gaps from another label only if the two agree where both exist.
    for _, other in f[~f.index.isin(main.index)].groupby("label_rank"):
        both = main.merge(other, on=["period_start", "period_end"]).sort_values("period_end").tail(6)
        if len(both) and ((both["value_x"] - both["value_y"]).abs() <= 0.02 * both["value_x"].abs()).all():
            main = pd.concat([main, other]).drop_duplicates(["period_start", "period_end"], keep="first")
    return main.sort_values("filed")


def level(facts: pd.DataFrame, metric: str, asof: date):
    f = _known(facts, metric, asof)
    return (f.sort_values("period_end")["value"].iloc[-1], f["period_end"].max()) if len(f) else (None, None)


def last_year(facts: pd.DataFrame, metric: str, asof: date, back: int = 0):
    """The last twelve months of a flow such as revenue, and when they ended. back=1 gives the twelve months before those."""
    f = _known(facts, metric, asof).dropna(subset=["period_start"])
    if f.empty:
        return None, None
    f = f.assign(days=[(e - s).days for s, e in zip(f["period_start"], f["period_end"])])

    def find(end, days, slack=12):
        near = f[np.array([abs((e - end).days) <= slack and abs(d - days) <= slack for e, d in zip(f["period_end"], f["days"])], bool)]
        return near.iloc[-1] if len(near) else None

    end = f["period_end"].max() - timedelta(days=round(365.25 * back))
    here = f[np.array([abs((e - end).days) <= 12 for e in f["period_end"]], bool) & (f["days"] <= 380)]
    if here.empty:
        return None, None
    year = here[here["days"] >= 350]
    if len(year):
        return year["value"].iloc[-1], year["period_end"].iloc[-1]
    # Companies publish the year so far, so: that, plus the last full year, minus the same stretch a year earlier.
    so_far = here.sort_values("days").iloc[-1]
    full = find(so_far["period_start"] - timedelta(days=1), 364)
    before = find(so_far["period_end"] - timedelta(days=365), so_far["days"])
    # After selling or splitting off a business, a company restates only some periods. Adding old and new versions together would be wrong.
    if full is None or before is None or so_far["changed"] or full["changed"] or before["changed"]:
        return None, None
    return so_far["value"] + full["value"] - before["value"], so_far["period_end"]


def _ratio(a, b, scale=1.0):
    return scale * a / b if a is not None and b is not None and b > 0 else None


def company_row(facts: pd.DataFrame, price: float | None, splits: pd.DataFrame, asof: date) -> dict:
    now = {m: last_year(facts, m, asof) for m in FLOWS}
    ends = [e for _, e in now.values() if e]
    if not ends:
        return {}
    newest = max(ends)
    v = {m: x if e and (newest - e).days < 100 else None for m, (x, e) in now.items()}  # a label a company stopped using is not today's figure
    for m in LEVELS:
        x, e = level(facts, m, asof)
        v[m] = x if e and (newest - e).days < 100 else None
    before = {m: last_year(facts, m, asof, back=1)[0] for m in ("revenue", "net_income")}
    shares, when = level(facts, "diluted_shares", asof)
    if shares and when and (newest - when).days < 100:
        filed = facts[(facts["metric"] == "diluted_shares") & (facts["filed"] < asof)]["filed"].max()
        for day, ratio in zip(splits["day"], splits["split"]):
            if day > filed:
                shares *= ratio
    else:
        shares = None
    cap = price * shares if price and shares else None
    if cap and v["revenue"] and cap < v["revenue"] / 100:  # some companies publish their share count in thousands or millions
        cap = None
    if cap and v["revenue"] and cap > 200 * v["revenue"]:  # a label that covers a sliver of revenue, common for property trusts
        v["revenue"] = before["revenue"] = None
    free = v["operating_cash"] - v["capital_spending"] if v["operating_cash"] is not None and v["capital_spending"] is not None else None
    growth = {m: 100 * (v[m] / before[m] - 1) if v[m] is not None and before[m] and before[m] > 0 else None for m in before}
    return {"accounts_to": newest, "market_value": cap, "revenue": v["revenue"], "net_income": v["net_income"], "free_cash": free,
            "revenue_growth": growth["revenue"], "profit_growth": growth["net_income"], "net_margin": _ratio(v["net_income"], v["revenue"], 100),
            "operating_margin": _ratio(v["operating_income"], v["revenue"], 100), "return_on_equity": _ratio(v["net_income"], v["equity"], 100),
            "debt_to_equity": _ratio(v["long_term_debt"], v["equity"]), "pe": _ratio(cap, v["net_income"]), "ps": _ratio(cap, v["revenue"]), "pb": _ratio(cap, v["equity"]),
            "free_cash_yield": _ratio(free, cap, 100)}


def finished(prices: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """Drops bars that may still be trading. Exchanges here have closed by 22:00 UTC on their own date; crypto days end at midnight UTC."""
    shut, crypto = (now - pd.Timedelta(hours=22)).date(), (now - pd.Timedelta(hours=24)).date()
    return prices[(prices["day"] <= crypto) | (prices["day"] <= shut) & ~prices["symbol"].str.endswith("-USD")]


def build(now: pd.Timestamp | None = None) -> None:
    now = now or pd.Timestamp.now(tz="UTC")
    info, prices, facts = store.load("instruments"), store.load("prices"), store.load("fundamentals")
    prices["day"] = pd.to_datetime(prices["day"]).dt.date
    prices = finished(prices, now)
    rows = {s: price_row(p) for s, p in prices.groupby("symbol", sort=False)}
    if facts is not None:
        for c in ("period_start", "period_end", "filed"):
            facts[c] = pd.to_datetime(facts[c]).dt.date
        splits = {s: g for s, g in prices[prices["split"] > 0].groupby("symbol")}
        none = prices.iloc[:0]
        asof = now.date() + timedelta(days=1)
        by_company = {c: g["symbol"].tolist() for c, g in info.dropna(subset=["cik"]).groupby("cik")}
        shares_accounts = {s: twins for twins in by_company.values() for s in twins}
        for s, f in facts.groupby("symbol"):
            for twin in shares_accounts.get(s, [s]):  # two share classes, such as GOOG and GOOGL, have one set of accounts
                if twin in rows:
                    rows[twin] |= company_row(f, rows[twin]["price"], splits.get(twin, none), asof)
    frame = info.drop(columns=["cik"]).merge(pd.DataFrame.from_dict(rows, orient="index").rename_axis("symbol").reset_index(), on="symbol")
    limit = frame["market"].map(LIQUID)
    frame["easy_to_trade"] = np.where(limit.isna(), True, frame["value_traded"] >= limit)
    # Shares whose last price is old are suspended or have left the market.
    newest = frame.groupby("market")["day"].transform("max")
    frame["stale"] = [(a - b).days > 7 for a, b in zip(newest, frame["day"])]
    frame["strength_rank"] = frame[frame["easy_to_trade"] & ~frame["stale"]].groupby("market")["momentum_12_1"].rank(pct=True) * 100
    store.save("snapshot", frame, "START HERE. One row per symbol with the latest numbers. Changes, margins, growth, volatility and yields are percentages. strength_rank is 0 to 100 within a market by 12-month momentum. "
               "move_size is the last day's move compared with a usual day. Company figures cover the last twelve months and exist for US shares only. Use easy_to_trade AND NOT stale when looking for ideas.", "Worked out from the other tables")
