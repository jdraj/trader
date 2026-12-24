"""Company accounts: what a company earned, owns and owes, and what its shares cost against that.

Two sources. The Brain has US companies' own filings with the day each figure was published, so those can be used in strategies and
backtests without knowing the future. For other shares the figures come from Yahoo when asked, for reading only.

Reading the filings follows the same rules as the Brain's own snapshot table (brain/snapshot.py in its repository), so the two agree.
"""
import bisect
import threading
import time
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import brain, market
from .errors import TraderError

FLOWS = ("revenue", "net_income", "operating_income", "operating_cash", "capital_spending")
LEVELS = ("assets", "liabilities", "equity", "long_term_debt", "cash")
# name: (label, unit, what it means). These can be used in screens, strategies and backtests.
RATIOS = {
    "market_value": ("Market value", "$", "Share price times the number of shares."),
    "pe": ("Price to earnings", "", "Market value divided by a year of profit. Empty when the company loses money."),
    "ps": ("Price to sales", "", "Market value divided by a year of revenue."),
    "pb": ("Price to book", "", "Market value divided by what the company owns after debts."),
    "free_cash_yield": ("Free cash yield", "%", "Cash left after running costs and investment in a year, against market value."),
    "revenue_growth": ("Revenue growth", "%", "The last twelve months against the twelve before."),
    "profit_growth": ("Profit growth", "%", "The last twelve months against the twelve before. Empty after a loss."),
    "net_margin": ("Profit margin", "%", "Profit kept from each 100 of revenue."),
    "operating_margin": ("Operating margin", "%", "Profit from the business itself, before interest and tax."),
    "return_on_equity": ("Return on equity", "%", "A year of profit against what shareholders own."),
    "debt_to_equity": ("Debt to equity", "", "Long-term debt divided by what shareholders own. 1 means equal amounts."),
}
PRICED = {"pe", "ps", "pb", "free_cash_yield", "market_value"}
PREFIX = "company_"  # how these columns are named next to prices

_cache: dict[str, tuple] = {}
_lock = threading.Lock()


def _remember(key: str, seconds: float, work):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < seconds:
            return hit[1]
    value = work()
    with _lock:
        if len(_cache) > 200:
            _cache.clear()
        _cache[key] = (time.time(), value)
    return value


# ---- Reading the filings ----

class _Metric:
    """One figure, such as revenue, as known so far. Filings are added in the order they were published."""

    def __init__(self, name: str):
        self.name = name
        self.seen: dict[tuple, list[float]] = {}  # (label, start, end): every version, oldest first
        self.filed: date | None = None

    def add(self, rank, start, end, value, filed):
        self.seen.setdefault((rank, start, end), []).append(value)
        self.filed = filed

    def periods(self) -> dict[tuple, tuple[float, bool]]:
        """(start, end): (value, restated), from the label with the newest figures."""
        if not self.seen:
            return {}
        now = {k: (v[-1], max(v) - min(v) > 0.05 * abs(max(v))) for k, v in self.seen.items()}
        end = max(k[2] for k in now)
        latest = [k for k in now if k[2] == end]
        # The first label is best, except that total revenue is the largest: some labels cover only part of it.
        label = max(latest, key=lambda k: now[k][0])[0] if self.name == "revenue" else min(latest, key=lambda k: k[0])[0]
        main = {k[1:]: v for k, v in now.items() if k[0] == label}
        for other in sorted({k[0] for k in now} - {label}):  # another label may fill gaps if the two agree where both exist
            theirs = {k[1:]: v for k, v in now.items() if k[0] == other}
            both = sorted((p for p in theirs if p in main), key=lambda p: p[1])[-6:]
            if both and all(abs(main[p][0] - theirs[p][0]) <= 0.02 * abs(main[p][0]) for p in both):
                main = theirs | main
        return main


def _year(periods: dict, back: int = 0) -> tuple[float | None, date | None]:
    """Twelve months of a flow such as revenue, and when they ended. back=1 gives the twelve months before those."""
    flows = [(s, e, (e - s).days, v, c) for (s, e), (v, c) in periods.items() if s]
    if not flows:
        return None, None

    def find(end, days):
        return next((f for f in flows if abs((f[1] - end).days) <= 12 and abs(f[2] - days) <= 12), None)

    end = max(f[1] for f in flows) - timedelta(days=round(365.25 * back))
    here = [f for f in flows if abs((f[1] - end).days) <= 12 and f[2] <= 380]
    if not here:
        return None, None
    full_year = next((f for f in here if f[2] >= 350), None)
    if full_year:
        return full_year[3], full_year[1]
    # Companies publish the year so far, so: that, plus the last full year, minus the same stretch a year earlier.
    so_far = max(here, key=lambda f: f[2])
    full, before = find(so_far[0] - timedelta(days=1), 364), find(so_far[1] - timedelta(days=365), so_far[2])
    # After selling a business, a company restates only some periods. Adding old and new versions together would be wrong.
    if not full or not before or so_far[4] or full[4] or before[4]:
        return None, None
    return so_far[3] + full[3] - before[3], so_far[1]


def _over(a, b, scale=1.0):
    return scale * a / b if a is not None and b is not None and b > 0 else None


def _known(metrics: dict[str, _Metric]) -> dict:
    """Everything that can be worked out without a price, from what has been published so far."""
    periods = {m: x.periods() for m, x in metrics.items()}
    now = {m: _year(periods[m]) for m in FLOWS}
    ends = [e for _, e in now.values() if e]
    if not ends:
        return {}
    newest = max(ends)
    v = {m: x if e and (newest - e).days < 100 else None for m, (x, e) in now.items()}  # a label no longer in use isn't today's figure
    for m in (*LEVELS, "diluted_shares"):
        at = max(periods[m], key=lambda p: (p[1], p[0] or p[1]), default=None)
        v[m] = periods[m][at][0] if at and (newest - at[1]).days < 100 else None
    before = {m: _year(periods[m], back=1)[0] for m in ("revenue", "net_income")}
    free = v["operating_cash"] - v["capital_spending"] if v["operating_cash"] is not None and v["capital_spending"] is not None else None

    def growth(m):
        return 100 * (v[m] / before[m] - 1) if v[m] is not None and before[m] and before[m] > 0 else None
    return {**v, "to": newest, "free_cash": free, "shares_filed": metrics["diluted_shares"].filed,
            "revenue_growth": growth("revenue"), "profit_growth": growth("net_income"), "net_margin": _over(v["net_income"], v["revenue"], 100),
            "operating_margin": _over(v["operating_income"], v["revenue"], 100), "return_on_equity": _over(v["net_income"], v["equity"], 100),
            "debt_to_equity": _over(v["long_term_debt"], v["equity"])}


def _priced(k: dict, price: float | None, splits: list[tuple[date, float]]) -> dict:
    """Valuation at a price. The price must be adjusted for the same splits that are listed, and not for dividends."""
    cap, revenue = None, k.get("revenue")
    if price and k.get("diluted_shares"):
        cap = price * k["diluted_shares"]
        for day, ratio in splits:
            if day > k["shares_filed"]:
                cap *= ratio
    if cap and revenue and cap < revenue / 100:  # some companies publish their share count in thousands or millions
        cap = None
    if cap and revenue and cap > 200 * revenue:  # a label that covers a sliver of revenue, common for property trusts
        k, revenue = {**k, "revenue": None, "revenue_growth": None, "net_margin": None, "operating_margin": None}, None
    return {**k, "market_value": cap, "pe": _over(cap, k.get("net_income")), "ps": _over(cap, revenue), "pb": _over(cap, k.get("equity")),
            "free_cash_yield": _over(k.get("free_cash"), cap, 100)}


def _twins(symbol: str) -> list[str]:
    """Two share classes, such as GOOG and GOOGL, share one set of accounts."""
    _, rows = brain.query("SELECT symbol FROM instruments WHERE cik = (SELECT cik FROM instruments WHERE symbol=$s) AND cik IS NOT NULL", {"s": symbol})
    return [r[0] for r in rows]


class Filings:
    """One company's filings, and what was known after each."""

    def __init__(self, symbol: str, rows: list[tuple]):
        self.symbol = symbol
        self.metrics = {m: _Metric(m) for m in (*FLOWS, *LEVELS, "diluted_shares")}
        self.days: list[date] = []
        self.states: list[dict] = []
        self.reports: dict[date, str] = {}
        day = None
        for metric, rank, start, end, value, filed, form in rows:  # ordered by filed
            if day and filed != day:
                self._close(day)
            day = filed
            self.metrics[metric].add(rank, start, end, value, filed)
            if form.split("/")[0] in ("10-K", "10-Q", "20-F", "40-F") and "/" not in form:
                self.reports[filed] = "yearly" if form in ("10-K", "20-F", "40-F") else "quarterly"
        if day:
            self._close(day)

    def _close(self, day):
        k = _known(self.metrics)
        if k:
            self.days.append(day)
            self.states.append(k)

    def before(self, day: date) -> dict:
        """What was public before that day. Figures published during a day count from the next one."""
        i = bisect.bisect_left(self.days, day)
        return self.states[i - 1] if i else {}


def filings(symbol: str) -> Filings | None:
    """None when the Brain has no accounts for this symbol."""
    if not brain.ready():
        return None

    def read():
        names = _twins(symbol)
        if not names:
            return None
        _, rows = brain.query("SELECT metric,label_rank,period_start,period_end,value,filed,form FROM fundamentals WHERE symbol IN (SELECT unnest($names)) "
                              "ORDER BY filed, metric, label_rank, period_end, period_start, value", {"names": names}, limit=100_000)
        known = {*FLOWS, *LEVELS, "diluted_shares"}
        found = Filings(symbol, [r for r in rows if r[0] in known])
        return found if found.days else None
    return _remember(f"filings {symbol} {brain.version()}", 86400, read)


# ---- For strategies and backtests ----

def _num(v):
    return None if v is None or v != v or abs(v) == float("inf") else float(v)


def _raw(symbol: str) -> tuple[pd.Series, list[tuple[date, float]]]:
    """Daily closing prices without the dividend adjustment that charts use, which would make shares look cheaper in the past than they were."""
    frame = market.unadjusted(symbol)
    return pd.Series(frame["close"].to_numpy(), index=[d.date() for d in frame.index]), [(d.date(), float(r)) for d, r in frame["split"].items() if r > 0]


def attach(df: pd.DataFrame, symbol: str, interval: str, fields: list[str]) -> pd.DataFrame:
    """Adds company figures next to prices, each bar with only what was public before that day."""
    found = filings(symbol)
    if not found:
        raise TraderError(f"There are no company accounts with publication dates for {symbol}. Rules on company figures work for US companies in the S&P 500"
                          + ("." if brain.ready() else ", once the Brain is connected in Settings."))
    days = [d.date() for d in df.index]
    prices, splits = [None] * len(days), []
    if PRICED & set(fields):
        closes, splits = _raw(symbol)
        # The price at the bar's close: the same day for daily bars, the end of the week for weekly ones, and the day before for shorter ones.
        shift = timedelta(days={"1d": 0, "1wk": 6}.get(interval, -1))
        known = closes.index.tolist()
        for i, d in enumerate(days):
            at = bisect.bisect_right(known, d + shift)
            prices[i] = float(closes.iloc[at - 1]) if at else None
    out = {f: np.full(len(df), np.nan) for f in fields}
    for i, d in enumerate(days):
        k = found.before(d)
        if not k or (d - k["to"]).days > 500:  # stopped reporting
            continue
        k = _priced(k, prices[i], splits)
        for f in fields:
            if k[f] is not None:
                out[f][i] = k[f]
    return df.assign(**{PREFIX + f: v for f, v in out.items()})


def first_day(df: pd.DataFrame) -> pd.Timestamp | None:
    """The first bar where every attached company figure had been known. None if none are attached."""
    columns = [c for c in df if str(c).startswith(PREFIX)]
    if not columns:
        return None
    firsts = {c: df[c].first_valid_index() for c in columns}
    empty = [RATIOS[c.removeprefix(PREFIX)][0].lower() for c, at in firsts.items() if at is None]
    if empty:
        raise TraderError(f"This company's filings don't give a usable figure for {' or '.join(empty)}.")
    return max(firsts.values())


# ---- The company page ----

def _quarters(periods: dict) -> dict[date, float]:
    """Three-month figures. Many reports only give the year so far, so a quarter is that minus the report before it."""
    flows = {(s, e): v for (s, e), (v, _) in periods.items() if s and (e - s).days <= 380}
    out = {}
    for (s, e), v in flows.items():
        if 80 <= (e - s).days <= 100:
            out[e] = v
    for (s, e), v in flows.items():
        if e not in out:
            earlier = next((w for (s2, e2), w in flows.items() if s2 == s and 80 <= (e - e2).days <= 100), None)
            if earlier is not None:
                out[e] = v - earlier
    return out


def _merge(parts: dict[str, dict[date, float]], keep: int) -> list[dict]:
    """One row per period end. Labels sometimes disagree on the last day by a few days, so near dates are the same period."""
    ends: list[date] = []
    for e in sorted({e for p in parts.values() for e in p}):
        if not ends or (e - ends[-1]).days > 12:
            ends.append(e)
    rows = [{"end": e.isoformat(), **{n: _num(next((v for d, v in p.items() if 0 <= (d - e).days <= 12), None)) for n, p in parts.items()}} for e in ends]
    return [r for r in rows if any(v is not None for k, v in r.items() if k != "end")][-keep:]


def _minus(a: dict, b: dict) -> dict:
    return {e: v - b[e] for e, v in a.items() if e in b}


def _from_filings(f: Filings) -> dict:
    p = {m: x.periods() for m, x in f.metrics.items()}
    def years(m): return {e: v for (s, e), (v, _) in sorted(p[m].items(), key=lambda x: x[0][1]) if s and 350 <= (e - s).days <= 380}
    def level(m): return {e: v for (_, e), (v, _) in p[m].items()}
    q = {m: _quarters(p[m]) for m in ("revenue", "net_income", "operating_cash", "capital_spending")}
    trailing = {k["to"]: k for k in f.states}  # the last word on each twelve months
    return {"source": "sec", "currency": "USD",
            "years": _merge({"revenue": years("revenue"), "net_income": years("net_income"), "free_cash": _minus(years("operating_cash"), years("capital_spending"))}, 12),
            "quarters": _merge({"revenue": q["revenue"], "net_income": q["net_income"], "free_cash": _minus(q["operating_cash"], q["capital_spending"])}, 12),
            "balance": _merge({"cash": level("cash"), "long_term_debt": level("long_term_debt"), "equity": level("equity")}, 24),
            "margins": [{"end": e.isoformat(), "net": _num(k["net_margin"]), "operating": _num(k["operating_margin"])} for e, k in sorted(trailing.items())][-40:],
            "reports": [{"day": d.isoformat(), "kind": k} for d, k in sorted(f.reports.items())[-8:]][::-1]}


def _table(frame, *names) -> dict[date, float]:
    """One line of a Yahoo statement by period end."""
    if frame is None or frame.empty:
        return {}
    for n in names:
        if n in frame.index:
            row = frame.loc[n]
            row = row.iloc[0] if isinstance(row, pd.DataFrame) else row
            return {pd.Timestamp(e).date(): float(v) for e, v in row.items() if v == v and v is not None}
    return {}


def _from_yahoo(symbol: str) -> dict:
    import yfinance as yf

    t = yf.Ticker(symbol)
    try:
        info = t.info or {}
        if info.get("quoteType") not in (None, "EQUITY"):
            raise TraderError(f"{symbol} isn't a company, so it has no accounts.")
        parts = {"income": t.income_stmt, "quarterly": t.quarterly_income_stmt, "balance": t.quarterly_balance_sheet, "yearly_balance": t.balance_sheet, "cash": t.cashflow, "quarterly_cash": t.quarterly_cashflow}
    except TraderError:
        raise
    except Exception as e:
        raise TraderError(f"Yahoo Finance didn't return company figures for {symbol}. Try again in a minute.") from e
    income, cash = parts["income"], parts["cash"]
    # Banks have a total and an operating revenue that differ a lot, so yearly and quarterly figures must use the same one.
    names = ("Operating Revenue", "Total Revenue") if parts["quarterly"] is not None and "Total Revenue" not in parts["quarterly"].index else ("Total Revenue", "Operating Revenue")
    revenue, profit, operating = _table(income, *names), _table(income, "Net Income Common Stockholders", "Net Income"), _table(income, "Operating Income")
    if not revenue and not profit:
        raise TraderError(f"Yahoo Finance has no company figures for {symbol}.")

    def level(*names): return _table(parts["yearly_balance"], *names) | _table(parts["balance"], *names)
    debt, equity = level("Long Term Debt And Capital Lease Obligation", "Long Term Debt"), level("Stockholders Equity", "Common Stock Equity")

    def growth(row):
        ends = sorted(row)
        return 100 * (row[ends[-1]] / row[ends[-2]] - 1) if len(ends) > 1 and row[ends[-2]] > 0 else None

    def percent(name): return 100 * info[name] if _num(info.get(name)) is not None else None
    same = info.get("financialCurrency") == info.get("currency")  # Yahoo divides prices by figures in another currency without converting them
    cap = _num(info.get("marketCap"))
    both = sorted(set(debt) & set(equity))
    return {"source": "yahoo", "currency": info.get("financialCurrency") or info.get("currency") or "", "name": info.get("longName") or symbol, "sector": info.get("sector"), "industry": info.get("industry"),
            "about": info.get("longBusinessSummary"), "price": _num(info.get("currentPrice")), "to": max([*revenue, *profit]).isoformat(),
            "ratios": {"market_value": cap, "pe": _num(info.get("trailingPE")), "ps": _num(info.get("priceToSalesTrailing12Months")) if same else None, "pb": _num(info.get("priceToBook")) if same else None,
                       "free_cash_yield": _over(_num(info.get("freeCashflow")), cap, 100) if same else None, "revenue_growth": growth(revenue), "profit_growth": growth(profit),
                       "net_margin": percent("profitMargins"), "operating_margin": percent("operatingMargins"), "return_on_equity": percent("returnOnEquity"),
                       "debt_to_equity": _over(debt[both[-1]], equity[both[-1]]) if both else None},
            "years": _merge({"revenue": revenue, "net_income": profit, "free_cash": _table(cash, "Free Cash Flow")}, 12),
            "quarters": _merge({"revenue": _table(parts["quarterly"], *names), "net_income": _table(parts["quarterly"], "Net Income Common Stockholders", "Net Income"), "free_cash": _table(parts["quarterly_cash"], "Free Cash Flow")}, 12),
            "balance": _merge({"cash": level("Cash And Cash Equivalents"), "long_term_debt": debt, "equity": equity}, 24),
            "margins": [{"end": e.isoformat(), "net": _over(profit.get(e), revenue[e], 100), "operating": _over(operating.get(e), revenue[e], 100)} for e in sorted(revenue)],
            "reports": [], "value": [], "peers": [], "sector_range": {}}


def next_report(symbol: str) -> dict | None:
    """When the next results are expected, according to Yahoo. None if unknown."""
    def ask():
        import yfinance as yf
        try:
            c = yf.Ticker(symbol).calendar or {}
        except Exception:
            return None
        coming = sorted(d for d in c.get("Earnings Date") or [] if d >= date.today())
        return {"day": coming[0].isoformat(), "estimate": bool(c.get("Is Earnings Date Estimate", True))} if coming else None
    return _remember(f"next {symbol}", 6 * 3600, ask)


def _value_history(f: Filings, closes: pd.Series, splits) -> list[dict]:
    """Price to earnings once a week over ten years, using only what was public at the time."""
    since, out = date.today() - timedelta(days=3653), []
    for d, price in list(closes.items())[::-5][::-1]:
        if d >= since:
            pe = _priced(f.before(d), float(price), splits)["pe"] if f.before(d) else None
            if pe is not None:
                out.append({"day": d.isoformat(), "pe": round(pe, 2)})
    return out


def _snapshot(symbol: str) -> dict:
    columns, rows = brain.query("SELECT * FROM snapshot WHERE symbol=$s", {"s": symbol})
    return dict(zip(columns, rows[0])) if rows else {}


def _sector_range(sector: str) -> dict:
    """The low, middle and high of each ratio in a sector, leaving out the most extreme tenth at each end."""
    names = [r for r in RATIOS if r != "market_value"]
    picks = ", ".join(f"quantile_cont({n}, [0.1, 0.5, 0.9]) FILTER (WHERE isfinite({n}))" for n in names)
    _, rows = brain.query(f"SELECT {picks} FROM snapshot WHERE sector=$s AND market='US'", {"s": sector})
    return {n: v for n, v in zip(names, rows[0]) if v}


def _peers(row: dict) -> list[dict]:
    columns, rows = brain.query("SELECT symbol,name,market_value,pe,revenue_growth,net_margin,return_on_equity,debt_to_equity,change_1y FROM snapshot "
                                "WHERE sector=$sector AND market='US' AND market_value IS NOT NULL "
                                "ORDER BY industry=$industry OR symbol=$s DESC, abs(ln(market_value / $size)) LIMIT 7",
                                {"sector": row["sector"], "industry": row["industry"], "s": row["symbol"], "size": row["market_value"]})
    return [{c: _num(v) if c not in ("symbol", "name") else v for c, v in zip(columns, r)} for r in rows]


def overview(symbol: str) -> dict:
    symbol = market.clean_symbol(symbol)
    if symbol.startswith("DEMO:"):
        raise TraderError("Demo prices are made up, so there is no company behind them. Pick a real share.")

    def build():
        f = filings(symbol)
        if not f:
            row = _snapshot(symbol) if brain.ready() else {}
            page = _remember(f"yahoo {symbol}", 6 * 3600, lambda: _from_yahoo(symbol))
            return {**page, "symbol": symbol, "shariah": row.get("shariah"), "price_day": None}
        row = _snapshot(symbol)
        try:
            closes, splits = _raw(symbol)
            price, day = float(closes.iloc[-1]), closes.index[-1]
        except TraderError:  # offline: the Brain's last price, and no history of the valuation
            closes, splits, price, day = None, [], row.get("price"), row.get("day")
            f_now = {k: row.get(k) for k in RATIOS}
        now = f.before(date.today() + timedelta(days=1))
        known = _priced(now, price, splits) if closes is not None else {**now, **f_now}
        page = _from_filings(f)
        if known["revenue"] is None:  # the label found doesn't cover all of its revenue
            for part in ("years", "quarters"):
                page[part] = [{**r, "revenue": None} for r in page[part]]
        return {**page, "symbol": symbol, "name": row.get("name") or symbol, "sector": row.get("sector"), "industry": row.get("industry"), "about": None, "shariah": None,
                "price": price, "price_day": day.isoformat() if day else None, "to": now["to"].isoformat(), "ratios": {k: _num(known[k]) for k in RATIOS},
                "value": _value_history(f, closes, splits) if closes is not None else [],
                "sector_range": _sector_range(row["sector"]) if row.get("sector") else {}, "peers": _peers(row) if row.get("sector") and row.get("market_value") else []}
    return {**_remember(f"page {symbol} {brain.version()}", 1800, build), "next_report": next_report(symbol)}


def summary(symbol: str) -> dict:
    """The same page in few enough words for the assistant."""
    p = overview(symbol)
    def short(rows, n): return [{k: float(f"{v:.4g}") if isinstance(v, float) else v for k, v in r.items()} for r in rows[-n:]]
    history = sorted(x["pe"] for x in p["value"])
    return {**{k: p.get(k) for k in ("symbol", "name", "sector", "industry", "currency", "price", "next_report", "shariah")}, "figures_up_to": p["to"],
            "source": "SEC filings, usable in strategies and backtests" if p["source"] == "sec" else "Yahoo, for reading only. Not usable in backtests, because publication dates aren't known",
            "ratios": short([p["ratios"]], 1)[0], "sector_low_middle_high": {k: [float(f"{x:.3g}") for x in v] for k, v in p["sector_range"].items()},
            "pe_over_ten_years": {"low": history[0], "middle": history[len(history) // 2], "high": history[-1]} if history else None,
            "years": short(p["years"], 6), "quarters": short(p["quarters"], 5), "balance": short(p["balance"], 3),
            "peers": short(p["peers"], 7)}
