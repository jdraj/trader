"""Collectors. Each one fetches from a single source and replaces its own table, so one failing never spoils another."""
import csv
import io
import json
import os
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx
import pandas as pd

from . import store
from .store import BrainError

GITHUB = "https://raw.githubusercontent.com"
CARDS = Path(__file__).resolve().parent.parent / "strategies"

# Beyond the S&P 500 and Bursa Malaysia, which come from lists that are fetched.
EXTRA = {
    "Hong Kong": ["0700.HK", "9988.HK", "3690.HK", "1810.HK", "1211.HK", "9618.HK", "0005.HK", "1299.HK", "0388.HK", "0941.HK"],
    "Singapore": ["D05.SI", "O39.SI", "U11.SI", "Z74.SI", "C6L.SI", "S63.SI", "BN4.SI", "F34.SI", "C38U.SI"],
    "Funds": ["SPY", "QQQ", "VT", "DIA", "IWM", "SMH", "EEM", "TLT", "GLD", "XLE", "XLF", "XLV", "XLK", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC"],
    "Forex": ["MYR=X", "SGDMYR=X", "EURMYR=X", "GBPMYR=X", "EURUSD=X", "GBPUSD=X", "JPY=X", "AUDUSD=X", "CHF=X", "CAD=X", "SGD=X", "CNY=X"],
    "Crypto": ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "BNB-USD", "ADA-USD", "DOGE-USD", "LINK-USD", "LTC-USD", "AVAX-USD"],
    "Commodities": ["GC=F", "SI=F", "HG=F", "PL=F", "CL=F", "BZ=F", "NG=F", "ZC=F", "ZW=F", "ZS=F", "KC=F"],
    "Indices": ["^GSPC", "^IXIC", "^DJI", "^VIX", "^KLSE", "^HSI", "^STI", "^N225", "^FTSE", "^GDAXI"],
}
NAMES = {"MYR=X": "US dollar in ringgit", "SGDMYR=X": "Singapore dollar in ringgit", "EURMYR=X": "Euro in ringgit", "GBPMYR=X": "Pound in ringgit",
         "EURUSD=X": "Euro in US dollars", "GBPUSD=X": "Pound in US dollars", "JPY=X": "US dollar in yen", "AUDUSD=X": "Australian dollar in US dollars",
         "CHF=X": "US dollar in Swiss francs", "CAD=X": "US dollar in Canadian dollars", "SGD=X": "US dollar in Singapore dollars", "CNY=X": "US dollar in yuan",
         "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper", "PL=F": "Platinum", "CL=F": "US crude oil", "BZ=F": "Brent crude oil", "NG=F": "Natural gas",
         "ZC=F": "Corn", "ZW=F": "Wheat", "ZS=F": "Soybeans", "KC=F": "Coffee", "^GSPC": "S&P 500", "^IXIC": "Nasdaq Composite", "^DJI": "Dow Jones",
         "^VIX": "VIX, expected US market swings", "^KLSE": "KLCI", "^HSI": "Hang Seng", "^STI": "Straits Times", "^N225": "Nikkei 225", "^FTSE": "FTSE 100", "^GDAXI": "DAX"}


def get(url: str, tries: int = 3) -> bytes:
    agent = "trader-brain personal research"
    if "sec.gov" in url and os.environ.get("SEC_CONTACT"):  # the SEC asks programs to say who runs them
        agent += " " + os.environ["SEC_CONTACT"]
    for attempt in range(tries):
        try:
            r = httpx.get(url, headers={"User-Agent": agent}, timeout=60, follow_redirects=True)
            if r.status_code < 500 and r.status_code != 429:
                r.raise_for_status()
                return r.content
            problem = f"HTTP {r.status_code}"
        except httpx.TransportError as e:
            problem = str(e) or type(e).__name__
        except httpx.HTTPStatusError as e:
            raise BrainError(f"{url} answered HTTP {e.response.status_code}.") from e
        time.sleep(2 ** attempt)
    raise BrainError(f"{url} didn't answer: {problem}")


def _csv(url: str, **options) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(get(url)), **options)


def instruments() -> None:
    us = _csv(f"{GITHUB}/datasets/s-and-p-500-companies/main/data/constituents.csv", dtype=str)
    us = pd.DataFrame({"symbol": us["Symbol"].str.replace(".", "-", regex=False), "name": us["Security"], "market": "US",
                       "sector": us["GICS Sector"], "industry": us["GICS Sub-Industry"], "cik": pd.to_numeric(us["CIK"]).astype("Int64")})
    my = _csv(f"{GITHUB}/ainunizhar/Bursa-Listed-Companies/HEAD/data/bursa_listed_companies.csv", dtype=str)
    my = my[my["Market"].isin(["Main Market", "ACE Market"])]  # LEAP is only open to sophisticated investors
    my = pd.DataFrame({"symbol": my["Stock Code"] + ".KL", "name": my["Company Name"].str.title(), "market": "Bursa Malaysia",
                       "sector": my["Sector"], "industry": my["Market"], "shariah": my["Shariah Compliant"].eq("Yes")})
    extra = pd.DataFrame([{"symbol": s, "name": NAMES.get(s, s), "market": market} for market, symbols in EXTRA.items() for s in symbols])
    frame = pd.concat([us, my, extra], ignore_index=True).drop_duplicates("symbol")
    frame["shariah"] = frame["shariah"].astype("boolean")
    store.save("instruments", frame, "Every symbol the Brain follows. shariah is only known for Bursa Malaysia.",
               "github.com/datasets/s-and-p-500-companies, github.com/ainunizhar/Bursa-Listed-Companies")


def index_members() -> None:
    frame = _csv(f"{GITHUB}/fja05680/sp500/HEAD/S%26P%20500%20Ticker%20Intervals.csv", parse_dates=["start_date", "end_date"])
    store.save("sp500_members", frame, "When each share joined and left the S&P 500 since 1996. No end_date means still in. Use it to avoid testing only on survivors.",
               "github.com/fja05680/sp500 (MIT)")


def signals() -> None:
    raw = _csv(f"{GITHUB}/OpenSourceAP/CrossSection/HEAD/SignalDoc.csv")
    raw = raw[raw["Cat.Signal"] == "Predictor"]
    frame = pd.DataFrame({"signal": raw["Acronym"], "about": raw["LongDescription"], "authors": raw["Authors"], "year": raw["Year"],
                          "data_needed": raw["Cat.Data"], "theme": raw["Cat.Economic"], "buy_when": raw["Sign"].map({1.0: "high", -1.0: "low"}),
                          "monthly_return_percent": pd.to_numeric(raw["Return"], errors="coerce"), "t_stat": pd.to_numeric(raw["T-Stat"], errors="coerce"),
                          "tested_from": raw["SampleStartYear"], "tested_to": raw["SampleEndYear"], "definition": raw["Detailed Definition"]})
    store.save("signals", frame, "Published signals that predicted US share returns, with the original paper's result. Most weakened after publication. definition is long, so select it for one signal at a time.",
               "Chen and Zimmermann (2022), github.com/OpenSourceAP/CrossSection")


CARD_FIELDS = ["name", "idea", "markets", "bar_size", "direction", "entry", "exit", "stop_loss", "data_needed", "tested_from", "tested_to",
               "claimed_result", "costs_included", "weaknesses", "source", "licence"]


def strategies() -> None:
    cards, bad = [], []
    for file in sorted(CARDS.glob("*.json")):
        try:
            found = json.loads(file.read_text(encoding="utf-8"))
            for card in found if isinstance(found, list) else [found]:
                missing = [f for f in ("name", "idea", "entry", "exit", "source") if not card.get(f)]
                if missing:
                    raise ValueError(f"no {', '.join(missing)}")
                cards.append({f: ", ".join(map(str, v)) if isinstance(v := card.get(f, ""), list) else str(v) for f in CARD_FIELDS})
        except (ValueError, AttributeError) as e:
            bad.append(f"{file.name}: {e}")
    if cards:
        store.save("strategies", pd.DataFrame(cards), "Strategy cards the user collected. claimed_result is the source's own claim, not checked here.", "The strategies folder")
    if bad:
        raise BrainError("Some strategy cards were skipped. " + "; ".join(bad))


BATCH = 100


def _bars(raw: pd.DataFrame, symbols: list[str]) -> list[pd.DataFrame]:
    out = []
    for symbol in symbols:
        if symbol not in raw.columns.get_level_values(0):
            continue
        one = raw[symbol].rename(columns={"Stock Splits": "split"}).rename(columns=str.lower)
        one = one.dropna(subset=["open", "high", "low", "close"])
        one = one[(one[["open", "high", "low", "close"]] > 0).all(axis=1)]
        if one.empty:
            continue
        if "split" not in one:
            one["split"] = 0.0
        one = one[["open", "high", "low", "close", "volume", "split"]].reset_index(names="day")
        one.insert(0, "symbol", symbol)
        out.append(one)
    return out


def prices(years: int = 10) -> None:
    """Fetches the whole history each time: dividends and splits rewrite past prices, so adding only new days would leave jumps."""
    import yfinance as yf

    symbols = store.load("instruments")["symbol"].tolist()

    def fetch(names):
        raw = yf.download(names, period=f"{years}y", interval="1d", auto_adjust=True, actions=True, group_by="ticker", progress=False, threads=8, timeout=30)
        return _bars(raw, names) if raw is not None and len(raw) else []

    frames, missing = [], symbols
    for _ in range(2):  # Yahoo drops some symbols under load, so ask once more for those
        todo, missing = missing, []
        for i in range(0, len(todo), BATCH):
            frames += fetch(todo[i:i + BATCH])
        have = {f["symbol"].iloc[0] for f in frames}
        missing = [s for s in symbols if s not in have]
        if not missing:
            break
    if len(missing) > len(symbols) * 0.2:
        raise BrainError(f"Yahoo returned prices for only {len(symbols) - len(missing)} of {len(symbols)} symbols, so the previous prices were kept.")
    frame = pd.concat(frames, ignore_index=True)
    frame["day"] = pd.to_datetime(frame["day"]).dt.tz_localize(None).astype("datetime64[s]").dt.date
    frame[["open", "high", "low", "close"]] = frame[["open", "high", "low", "close"]].astype("float32")
    store.save("prices", frame.sort_values(["symbol", "day"]), "Daily prices, adjusted for splits and dividends. split is the ratio on the day a split happened, otherwise 0. The newest day may still be trading.",
               "Yahoo Finance, personal use only")


def rates() -> None:
    series = "bf17364827e38702b42a58cf8eaa3f78"  # the Fed's own package of Treasury yields
    text = get(f"https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&series={series}&lastobs=&from=&to=&filetype=csv&label=include&layout=seriescolumn").decode()
    rows = list(csv.reader(io.StringIO(text)))
    start = next(i for i, r in enumerate(rows) if r and r[0] == "Time Period")
    names = {"RIFLGFCM03_N.B": "us_3m", "RIFLGFCY02_N.B": "us_2y", "RIFLGFCY10_N.B": "us_10y", "RIFLGFCY30_N.B": "us_30y"}
    frame = pd.DataFrame(rows[start + 1:], columns=rows[start])
    frame = frame.rename(columns=names | {"Time Period": "day"})[["day", *names.values()]]
    for c in names.values():
        frame[c] = pd.to_numeric(frame[c], errors="coerce")
    frame = frame.dropna(subset=list(names.values()), how="all")
    frame["day"] = pd.to_datetime(frame["day"]).dt.date
    store.save("rates", frame, "US Treasury yields in percent, daily.", "Federal Reserve H.15")


# Companies label the same figure differently, so each metric takes the first label that has the newest figures.
METRICS = {
    "revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "RevenuesNetOfInterestExpense"],
    "net_income": ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"],
    "operating_income": ["OperatingIncomeLoss"],
    "operating_cash": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "capital_spending": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfShareOutstandingBasicAndDiluted"],
    "assets": ["Assets"],
    "liabilities": ["Liabilities"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "long_term_debt": ["LongTermDebtNoncurrent", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
}


# Companies that changed legal entity file under a new number, and their history stays under the old one.
PREVIOUS = {2115436: 34088}  # Exxon Mobil


def parse_facts(symbol: str, data: dict) -> list[dict]:
    """Each figure with the day it was first published. A later correction is its own row, so the past can be seen as it was known."""
    facts, out = data.get("facts", {}).get("us-gaap", {}), []
    for metric, tags in METRICS.items():
        for rank, tag in enumerate(tags):
            units = facts.get(tag, {}).get("units", {})
            seen = {}
            for f in units.get("shares" if metric == "diluted_shares" else "USD", []):
                if not f.get("filed") or f.get("form", "").split("/")[0] not in ("10-K", "10-Q", "20-F", "40-F", "10-KT", "8-K"):
                    continue
                key = (f.get("start"), f["end"], f["val"])
                if key not in seen or f["filed"] < seen[key]["filed"]:
                    seen[key] = f
            out += [{"symbol": symbol, "metric": metric, "label_rank": rank, "period_start": start, "period_end": end, "value": float(val),
                     "filed": f["filed"], "form": f["form"]} for (start, end, val), f in seen.items()]
    return out


def fundamentals(per_run: int = 600, max_age_days: float = 7) -> None:
    """Refreshes the companies that are oldest here first, a share of them each night."""
    known = store.load("instruments")
    companies = known.dropna(subset=["cik"]).drop_duplicates("cik")
    old = store.load("fundamentals")
    checked = store.manifest().get("fundamentals_checked", {})
    due = sorted((s for s in companies["symbol"] if time.time() - checked.get(s, 0) > max_age_days * 86400), key=lambda s: checked.get(s, 0))[:per_run]
    if not due:
        return
    ciks, pace, bad = dict(zip(companies["symbol"], companies["cik"])), threading.Lock(), []

    def one(symbol):
        with pace:  # the SEC allows 10 requests a second
            time.sleep(0.13)
        try:
            numbers = [int(ciks[symbol])]
            numbers += [PREVIOUS[n] for n in numbers if n in PREVIOUS]
            return symbol, [row for n in numbers for row in parse_facts(symbol, json.loads(get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{n:010d}.json")))]
        except BrainError as e:
            bad.append(f"{symbol}: {e}")
            return symbol, None

    with ThreadPoolExecutor(6) as pool:
        got = {s: rows for s, rows in pool.map(one, due) if rows is not None}
    frame = pd.DataFrame([r for rows in got.values() for r in rows])
    if frame.empty:
        raise BrainError(f"The SEC returned no company accounts. {'; '.join(bad[:3])}")
    for c in ("period_start", "period_end", "filed"):
        frame[c] = pd.to_datetime(frame[c]).dt.date
    if old is not None:
        for c in ("period_start", "period_end", "filed"):
            old[c] = pd.to_datetime(old[c]).dt.date
        frame = pd.concat([old[~old["symbol"].isin(got)], frame], ignore_index=True)
    store.save("fundamentals", frame.sort_values(["symbol", "metric", "period_end", "filed"]),
               "US company accounts, one row per published figure in US dollars. filed is the day it became public: in a backtest only use rows with filed before the trading day. label_rank 0 is the preferred label. Periods can be a quarter, the year so far or a full year.",
               "SEC EDGAR")
    m = store.manifest()
    m["fundamentals_checked"] = checked | {s: time.time() for s in got}
    store._write_json(store.DATA / "manifest.json", m)
    if bad:
        raise BrainError(f"{len(bad)} companies couldn't be refreshed: " + "; ".join(bad[:3]))


COINS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT"]
BINANCE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision/data/spot"  # the archive's own storage


def parse_klines(data: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        raw = pd.read_csv(z.open(z.namelist()[0]), header=None)
    if isinstance(raw.iloc[0, 0], str):
        raw = raw.iloc[1:].astype(float)
    t = raw[0].astype("int64")
    t = t.where(t < 10**14, t // 1000)  # microseconds since 2025, milliseconds before
    return pd.DataFrame({"hour": pd.to_datetime(t, unit="ms"), **{n: raw[i].astype(float) for i, n in enumerate(("open", "high", "low", "close", "volume"), 1)}})


def crypto_hours(first: str = "2020-01") -> None:
    old = store.load("crypto_hours")
    have = set(zip(old["symbol"], old["hour"].dt.strftime("%Y-%m"))) if old is not None else set()
    months = [str(p) for p in pd.period_range(first, pd.Timestamp(date.today()).to_period("M") - 1, freq="M")]
    todo = [(c, m) for c in COINS for m in months if (c, m) not in have]

    def one(item):
        coin, month = item
        try:
            return parse_klines(get(f"{BINANCE}/monthly/klines/{coin}/1h/{coin}-1h-{month}.zip")).assign(symbol=coin)
        except BrainError as e:
            if "HTTP 404" in str(e) or "HTTP 403" in str(e):  # not listed yet that month, or the month isn't published yet
                return None
            raise

    with ThreadPoolExecutor(12) as pool:
        new = [f for f in pool.map(one, todo) if f is not None]
    if not new:
        return
    frame = pd.concat(([old] if old is not None else []) + new, ignore_index=True)
    store.save("crypto_hours", frame[["symbol", "hour", "open", "high", "low", "close", "volume"]].sort_values(["symbol", "hour"]),
               "Hourly crypto prices in USDT up to the end of last month, UTC. For backtests, not for today's price.", "Binance archive, personal trading only")
