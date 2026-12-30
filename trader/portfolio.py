"""Suggested portfolios: what to hold and how much to put in each, at a lower, medium and higher risk.

The assistant, or a short list of broad funds, only chooses the candidates. Everything with a number in it is worked out here from real
prices in the user's own currency. How much goes where follows from how much each holding swings, never from how well it did, because
past winners don't tell the future ones.
"""
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import Field

from . import broker, db, market, paper, wealth
from .errors import TraderError
from .strategy import Strict

MARKETS = ("US", "Bursa Malaysia", "Hong Kong", "Singapore", "Crypto")
CURRENCIES = ("MYR", "USD", "SGD", "HKD")
ROLES = {"world": "World shares", "country": "Shares of one country", "industry": "One industry", "bonds": "Bonds", "gold": "Gold", "company": "Single companies", "coin": "Coins"}
LEVELS = {  # mix: percent of the money for each role, and the rest is cash. each: the most in one holding. swing: the most the whole may swing in a year
    "low": {"mix": {"bonds": 50, "world": 15, "country": 8, "gold": 8, "company": 8}, "each": {"bonds": 40, "world": 25, "country": 15, "gold": 10, "company": 4}, "swing": 7},
    "medium": {"mix": {"bonds": 25, "world": 30, "country": 10, "gold": 7, "industry": 5, "company": 18, "coin": 3}, "each": {"bonds": 30, "world": 45, "country": 30, "gold": 10, "industry": 5, "company": 6, "coin": 3}, "swing": 12},
    "high": {"mix": {"world": 38, "country": 10, "gold": 4, "industry": 10, "company": 30, "coin": 6}, "each": {"world": 65, "country": 45, "gold": 10, "industry": 10, "company": 8, "coin": 5}, "swing": 18}}
FITS = {"short": "low", "middle": "medium", "long": "high"}
SMALLEST = 3  # percent. Smaller holdings only add work and fees
WORLD = "VT"  # what the portfolios are compared with
MONTHS_ASIDE = 6
YEARS, RISK_YEARS, LEAST_YEARS = 10, 5, 3
HK_LOTS = {"0005.HK": 400, "1299.HK": 200}  # used while Moomoo isn't connected. Every other share counts as 500 then
WILD = 130  # percent a year. Beyond this it's a leveraged product or broken data
# Broad funds to start from. They also are the whole choice when there's no AI key.
CORE = {"US": [("VT", "world", "Shares of about 10,000 companies around the world"), ("IEF", "bonds", "US government bonds of 7 to 10 years"),
               ("IAU", "gold", "Gold, which often moves differently from shares")],
        "Bursa Malaysia": [("0820EA.KL", "country", "Large Malaysian companies"), ("0800EA.KL", "bonds", "Malaysian government bonds, without currency risk for ringgit savings")],
        "Hong Kong": [("2800.HK", "country", "The largest companies in Hong Kong")],
        "Singapore": [("ES3.SI", "country", "The 30 largest companies in Singapore"), ("A35.SI", "bonds", "Singapore government bonds")],
        "Crypto": [("BTC-USD", "coin", "The largest coin. It can lose more than half in a year")]}


class Ask(Strict):
    amount: float = Field(gt=0, le=1e9, allow_inf_nan=False)
    currency: Literal[CURRENCIES] = "MYR"
    years: Literal["short", "middle", "long"] = "middle"
    spending: float | None = Field(None, ge=0, le=1e8, allow_inf_nan=False)
    most_loss: float | None = Field(None, gt=0, le=1e9, allow_inf_nan=False)
    markets: list[Literal[MARKETS]] = Field(min_length=1, max_length=5)
    wishes: str = Field("", max_length=500)
    count_owned: bool = True  # whether gold, EPF, income and the rest of trader/wealth.py play a part


class Pick(Strict):
    symbol: str = Field(max_length=30)
    role: Literal[tuple(ROLES)] = Field(description="world: a broad fund of the whole world, the US or another large region. country: a broad fund of one smaller market, such as Malaysia. industry: a fund of one industry. gold: a gold fund. company: one company's shares. coin: a cryptocurrency")
    reason: str = Field(max_length=220, description="Why this one, in one plain sentence")


# ---- Prices ----

def place_of(symbol: str) -> str:
    return next((m for end, m in ((".KL", "Bursa Malaysia"), (".HK", "Hong Kong"), (".SI", "Singapore"), ("-USD", "Crypto")) if symbol.endswith(end)), "US")


def _days(series: pd.Series) -> pd.Series:
    """Indexed by plain dates, so exchanges in different time zones line up."""
    s = series.copy()
    s.index = pd.DatetimeIndex(s.index.tz_localize(None).normalize())
    return s[~s.index.duplicated(keep="last")]


def _clean(close: pd.Series) -> pd.Series:
    """Yahoo has single days at a wrong price, mostly for small Bursa funds. A price far from the days around it on both sides is one of those."""
    usual = close.rolling(5, center=True, min_periods=1).median()
    return close.where((close / usual - 1).abs() < 0.35, usual)


def _to(currency: str, base: str) -> pd.Series | None:
    """What one unit of a currency was worth in the user's own, by day. None when they are the same."""
    if currency == base:
        return None
    def ringgit(c):
        return _days(market.candles("MYR=X" if c == "USD" else f"{c}MYR=X", "1d")[0]["close"])
    if base == "MYR":
        return ringgit(currency)
    if currency == "MYR":
        return 1 / ringgit(base)
    both = pd.concat([ringgit(currency), ringgit(base)], axis=1).ffill().dropna()
    return both.iloc[:, 0] / both.iloc[:, 1]


def _lot(symbol: str, info: market.Instrument) -> tuple[float, bool]:
    """Smallest quantity, and whether that is certain. Lots differ by company in Hong Kong, and only Moomoo knows them."""
    if not symbol.endswith(".HK"):
        return info.lot, True
    try:
        return broker.lot_size(symbol, info), True
    except TraderError:
        return HK_LOTS.get(symbol, 500), False  # rather too large than an amount nobody can buy


def measure(symbol: str, base: str) -> dict:
    """One candidate in the user's currency: weekly prices, swings and the smallest amount one can buy."""
    symbol = market.clean_symbol(symbol)
    if symbol.startswith("DEMO:") or re.search(r"=[XF]$|^\^", symbol):
        raise TraderError(f"{symbol} can't be held in a portfolio. Use a share, a fund or a coin.")
    frame, info = market.candles(symbol, "1d")
    if info.currency not in CURRENCIES or info.kind not in ("stock", "etf", "crypto"):
        raise TraderError(f"{symbol} isn't a share, fund or coin that trades in US dollars, ringgit, Hong Kong or Singapore dollars.")
    close = _clean(_days(frame["close"]))
    rate = _to(info.currency, base)
    if rate is not None:
        close = pd.concat([close, rate], axis=1, sort=True).ffill().dropna().prod(axis=1)
    weekly = close.resample("W-FRI").last().ffill().iloc[-52 * YEARS - 1:]
    if len(weekly) < 52 * LEAST_YEARS:
        raise TraderError(f"{symbol} has less than {LEAST_YEARS} years of prices, too few to judge its risk.")
    moves = weekly.pct_change().dropna()
    swing = 100 * float(moves.iloc[-52 * RISK_YEARS:].std()) * 52**0.5
    if swing > WILD:
        raise TraderError(f"{symbol} swings {swing:.0f}% a year, which points to a leveraged product or faulty prices.")
    lot, sure = _lot(symbol, info)
    fund = info.kind == "etf" or bool(re.fullmatch(r"\d{4}E[A-Z]\.KL", symbol))  # Yahoo calls Bursa's funds shares
    return {"symbol": symbol, "name": info.name, "currency": info.currency, "kind": "fund" if fund else "coin" if info.kind == "crypto" else "company", "price": float(frame["close"].iloc[-1]),
            "own_price": float(close.iloc[-1]), "lot": lot, "lot_sure": sure, "smallest": lot * float(close.iloc[-1]), "swing": swing, "moves": moves, "market": place_of(symbol)}


def measure_all(symbols: list[str], base: str) -> tuple[dict[str, dict], dict[str, str]]:
    """The candidates that can be used, and why the others can't."""
    names = list(dict.fromkeys(market.clean_symbol(s) for s in symbols))
    def one(s):
        try:
            return s, measure(s, base), None
        except TraderError as e:
            return s, None, str(e)
    with ThreadPoolExecutor(6) as pool:
        done = list(pool.map(one, names))
    return {s: m for s, m, _ in done if m}, {s: why for s, _, why in done if why}


def figures(m: dict) -> dict:
    """A candidate for the assistant, in few tokens."""
    past = _past(m["moves"])
    return {"symbol": m["symbol"], "name": m["name"], "kind": m["kind"], "swing_a_year": round(m["swing"], 1), "return_a_year": round(past["annual"], 1), "worst_fall": round(past["worst_fall"], 1),
            "years": round(len(m["moves"]) / 52, 1), "smallest_buy": round(m["smallest"], 2)}


# ---- Weights ----

def _share_out(picks: list[dict], level: dict) -> dict[str, float]:
    """Percent of the money for each symbol. Within a role the calmer ones get more. What finds no place stays cash."""
    mix, each = level["mix"], level["each"]
    by = {r: sorted((p for p in picks if p["role"] == r), key=lambda p: p["swing"]) for r in mix}
    by = {r: ps for r, ps in by.items() if ps}
    # Money meant for bonds is never moved to something wilder. The rest is spread over the other roles that are filled.
    growth = [r for r in by if r != "bonds"]
    planned = level.get("planned", sum(v for r, v in mix.items() if r != "bonds"))
    want = {r: mix[r] * (planned / sum(mix[x] for x in growth) if r != "bonds" else 1) for r in by}
    out: dict[str, float] = {}
    spare = 0.0
    for r, ps in by.items():
        ps = ps[:max(1, int(want[r] / SMALLEST))]
        got, open_, left = {}, list(ps), want[r]
        while open_ and left > 1e-9:  # whatever is over the most for one goes to the others
            total = sum(1 / max(p["swing"], 1) for p in open_)
            over = [p for p in open_ if left / max(p["swing"], 1) / total > each[r]]
            for p in over or open_:
                got[p["symbol"]] = each[r] if over else left / max(p["swing"], 1) / total
            if not over:
                break
            left -= each[r] * len(over)
            open_ = [p for p in open_ if p not in over]
        out |= got
        spare += want[r] - sum(got.values()) if r != "bonds" else 0
    for r in ("world", "country"):  # what the other roles had no room for goes to broad funds
        for p in by.get(r, []):
            more = min(spare, each[r] - out.get(p["symbol"], each[r]))
            out[p["symbol"]] = out.get(p["symbol"], 0) + more
            spare -= more
    room = level.get("bonds_back", 0)  # bonds that steady savings stood in for come back, rather than leave the money idle
    for p in sorted((p for p in picks if p["role"] == "bonds"), key=lambda p: p["swing"]):
        more = max(0, min(spare, room, each.get("bonds", 0) - out.get(p["symbol"], 0)))
        if out.get(p["symbol"], 0) + more >= SMALLEST:
            out[p["symbol"]] = out.get(p["symbol"], 0) + more
            spare, room = spare - more, room - more
    return {s: w for s, w in out.items() if w > 0}


def _cov(table: pd.DataFrame) -> pd.DataFrame:
    """How the candidates move together, a year ahead. Pulled part of the way to the average correlation, because few years overstate the differences."""
    recent = table.iloc[-52 * RISK_YEARS:]
    sd, corr = recent.std() * 52**0.5 * 100, recent.corr().to_numpy().copy()
    n = len(sd)
    mean = (corr.sum() - n) / (n * (n - 1)) if n > 1 else 0
    corr = 0.7 * corr + 0.3 * mean
    np.fill_diagonal(corr, 1)
    return pd.DataFrame(corr * np.outer(sd, sd), index=sd.index, columns=sd.index)


def _swing(weights: dict[str, float], cov: pd.DataFrame) -> float:
    w = np.array([weights.get(s, 0) / 100 for s in cov.index])
    return float(max(w @ cov.to_numpy() @ w, 0)) ** 0.5


def _calm(weights: dict[str, float], roles: dict[str, str], cov: pd.DataFrame, most: float) -> dict[str, float]:
    """Moves money to cash until the whole swings no more than it may, from everything but bonds first."""
    for bonds_too in (False, True):
        def scaled(k, both=bonds_too, now=weights):
            return {s: w * k if both or roles[s] != "bonds" else w for s, w in now.items()}
        if _swing(weights, cov) <= most:
            break
        low, high = 0.0, 1.0
        for _ in range(30):
            mid = (low + high) / 2
            low, high = (mid, high) if _swing(scaled(mid), cov) <= most else (low, mid)
        weights = scaled(low)
    return weights


def _path(weights: dict[str, float], table: pd.DataFrame) -> pd.Series:
    """Weekly moves of the whole, put back to its weights once a year. Cash earns nothing."""
    names = [s for s in weights if weights[s] > 0]
    w = np.array([weights[s] / 100 for s in names])
    out = []
    for i in range(0, len(table), 52):
        grown = (1 + table[names].iloc[i:i + 52]).cumprod().to_numpy() @ w + (1 - w.sum()) if names else np.ones(len(table.iloc[i:i + 52]))
        out.append(np.diff(np.concatenate([[1.0], grown])) / np.concatenate([[1.0], grown[:-1]]))
    return pd.Series(np.concatenate(out), index=table.index)


def _past(moves: pd.Series) -> dict:
    line = np.concatenate([[1.0], (1 + moves).cumprod().to_numpy()])
    year = line[52:] / line[:-52] - 1
    return {"annual": 100 * float(line[-1] ** (52 / len(moves)) - 1), "worst_fall": 100 * float((line / np.maximum.accumulate(line) - 1).min()), "worst_year": 100 * float(year.min())}


def _bad_year(swing: float, past: dict) -> float:
    """What to be ready to lose in a year: about one year in twenty by its swings, or the worst twelve months it had if those were worse."""
    return max(1.65 * swing, -past["worst_year"], 0.1)


def _buy(weights: dict[str, float], picks: dict[str, dict], amount: float) -> dict[str, float]:
    """Whole lots, as near to the plan as the money allows."""
    lots = {s: int(w / 100 * amount / picks[s]["smallest"] + 1e-9) for s, w in weights.items()}
    left = amount * sum(weights.values()) / 100 - sum(n * picks[s]["smallest"] for s, n in lots.items())
    for s in sorted(lots, key=lambda s: lots[s] + 1 - weights[s] / 100 * amount / picks[s]["smallest"]):  # nearest to its next lot first
        cost = picks[s]["smallest"]
        if cost <= left and weights[s] / 100 * amount / cost - lots[s] >= 0.5:
            lots[s] += 1
            left -= cost
    return {s: round(n * picks[s]["lot"], 8) for s, n in lots.items()}


def standing(ask: Ask) -> dict | None:
    """What the user holds elsewhere, in the currency of the question. None if there is nothing or it shouldn't count."""
    if not ask.count_owned:
        return None
    rate = _to(ask.currency, "MYR")
    return wealth.standing(1 if rate is None else float(rate.iloc[-1]), ask.years, ask.spending)


def _aside(ask: Ask, own: dict | None) -> tuple[float, float]:
    """Six months of spending: how much of it stays in the savings, and how much fixed deposits and the like already cover."""
    need = MONTHS_ASIDE * (ask.spending or 0)
    covered = min(need, own["ready"]) if own else 0
    return need - covered, covered


def _levels(free: float, own: dict | None, covered: float) -> tuple[dict, dict]:
    """The mix of each level for the new money, given what the user has already, and what changed.

    Gold and coins they have make room for less of both. Steady savings stand in for up to half of the bonds, except at the lower risk, where
    the new money itself should stay calm. Nothing ever gets more than the plain mix gives it, apart from sharing out what was freed.
    """
    if not own:
        return LEVELS, {k: {} for k in LEVELS}
    steady = own["ready"] - covered + own["steady_later"]
    everything = free + steady + own["gold"] + own["coin"] + own["shares"]
    out, changed = {}, {}
    for k, level in LEVELS.items():
        has = {"gold": own["gold"], "coin": own["coin"], "bonds": steady if k != "low" else 0}
        mix, changed[k] = dict(level["mix"]), {}
        for r, held in has.items():
            if held <= 0 or r not in mix:
                continue
            want = min(mix[r], max(0.0, (mix[r] * everything / 100 - held) / free * 100))
            want = max(want, mix[r] / 2) if r == "bonds" else want if want >= min(SMALLEST, mix[r]) else 0.0
            if want < mix[r] - 0.05:
                changed[k][r] = [mix[r], round(want, 1)]
                mix[r] = want
        freed = level["mix"].get("bonds", 0) - mix.get("bonds", 0)
        planned = sum(v for r, v in level["mix"].items() if r != "bonds") + freed
        each = {**level["each"], "world": max(level["each"]["world"], min(LEVELS["high"]["each"]["world"], level["each"]["world"] + freed))}  # a world fund can take the place of bonds
        out[k] = {**level, "mix": {r: v for r, v in mix.items() if v > 0}, "each": each, "planned": planned, "bonds_back": freed}
    return out, changed


def _plan(level: dict, found: list[dict], table: pd.DataFrame, cov: pd.DataFrame, ask: Ask, free: float) -> dict:
    amount = free
    for _ in range(150):  # whole lots shift the weights a little, so the largest amount within a loss limit is found by trying
        p = _fill(level, found, table, cov, amount)
        if not ask.most_loss or p["bad_year_money"] <= ask.most_loss:
            break
        amount *= 0.97
    return {**p, "limited": amount < free}


def _fill(level: dict, found: list[dict], table: pd.DataFrame, cov: pd.DataFrame, amount: float) -> dict:
    roles, dropped, left = {p["symbol"]: p["role"] for p in found}, [], list(found)
    while True:
        weights = _calm(_share_out(left, level), roles, cov, level["swing"])
        weights = {s: w for s, w in weights.items() if w >= 0.5}
        by = {p["symbol"]: p for p in left}
        bought = _buy(weights, by, amount)
        dear = [s for s, q in bought.items() if not q]
        if not dear:
            break
        worst = max(dear, key=lambda s: by[s]["smallest"] / weights[s])  # one at a time, as the others then get more
        dropped.append(worst)
        left = [p for p in left if p["symbol"] != worst]
    held = {s: 100 * q / by[s]["lot"] * by[s]["smallest"] / amount for s, q in bought.items()}
    moves, swing = _path(held, table), _swing(held, cov)
    past = _past(moves)
    bad = _bad_year(swing, past)
    calm = {s: w for s, w in held.items() if roles[s] != "coin"}
    steady = _path(calm, table)  # the past rise of coins would drown out everything else
    line = np.concatenate([[100.0], 100 * (1 + steady).cumprod().to_numpy()])
    return {"amount": amount, "invested": sum(held.values()) * amount / 100, "swing": swing, "bad_year": bad, "bad_year_money": bad * amount / 100, **past, "annual_without_coins": _past(steady)["annual"] if calm != held else None, "too_dear": dropped, "line": [round(float(v), 2) for v in line],
            "holdings": sorted(({"symbol": s, "weight": held[s], "value": held[s] * amount / 100, "qty": q} for s, q in bought.items()), key=lambda h: -h["weight"])}


def build(ask: Ask, picks: list[Pick], own: dict | None = None) -> dict:
    """The three portfolios from the chosen candidates. own comes from standing()."""
    symbols = [market.clean_symbol(p.symbol) for p in picks]
    if len(set(symbols)) != len(symbols):
        raise TraderError("Name each symbol once.")
    aside, covered = _aside(ask, own)
    free = ask.amount - aside
    if free <= 0:
        raise TraderError(f"Your savings cover less than {MONTHS_ASIDE} months of spending. Keep them where you can reach them, and invest once you have more than that.")
    found, wrong = measure_all([*symbols, WORLD], ask.currency)
    world = found.get(WORLD)
    problems = [wrong[s] for s in symbols if s in wrong]
    for p, s in zip(picks, symbols):
        if s in found:
            kind = found[s]["kind"]
            if (p.role if p.role in ("company", "coin") else "fund") != kind:
                problems.append(f"{s} is a {kind}, so its role can't be {p.role}.")
            if found[s]["market"] not in ask.markets:
                problems.append(f"{s} trades in {found[s]['market']}, which the user left out.")
    if world is None:
        problems.append(wrong[WORLD])
    if problems:
        raise TraderError(" ".join(problems))
    chosen = [{**found[s], "role": p.role, "reason": p.reason} for p, s in zip(picks, symbols)]
    table = pd.concat({p["symbol"]: p["moves"] for p in [world, *chosen]}, axis=1).dropna()
    if len(table) < 52 * LEAST_YEARS:
        raise TraderError(f"These have less than {LEAST_YEARS} years of prices in common.")
    cov = _cov(table[symbols])
    levels, changed = _levels(free, own, covered)
    plans = {k: _plan(levels[k], chosen, table, cov, ask, free) for k in LEVELS}
    if not any(p["holdings"] for p in plans.values()):
        raise TraderError("That amount is too small to buy any of these. Enter a larger amount, or allow a larger loss.")
    start = table.index[0] - pd.Timedelta(days=7)
    return {"plans": plans, "holdings": [{k: v for k, v in p.items() if k != "moves"} for p in chosen], "fits": FITS[ask.years], "free": free, "aside": aside,
            "own": own and {"values": own["values"], "debts": own["debts"], "month": own["month"], "covered": covered, "changed": changed, "total": ask.amount + sum(own["values"].values())},
            "times": [int(t.timestamp()) for t in [start, *table.index]], "world": {**_past(table[WORLD]), "line": [round(float(v), 2) for v in np.concatenate([[100.0], 100 * (1 + table[WORLD]).cumprod()])]}}


def from_funds(ask: Ask, own: dict | None = None) -> dict:
    """Without an AI: a few broad funds in the markets the user chose."""
    return build(ask, [Pick(symbol=s, role=r, reason=why) for m in MARKETS if m in ask.markets for s, r, why in CORE[m]], own)


# ---- Saved ----

_placing = threading.Lock()


def save(ask: Ask, made: dict, words: dict | None = None, model: str | None = None) -> int:
    return db.run("INSERT INTO portfolios(created,ask,data) VALUES(?,?,?)", (db.now(), ask.model_dump_json(), json.dumps({**made, "words": words, "model": model})))


def get(portfolio_id: int | None = None) -> dict | None:
    """One suggestion, or the newest."""
    r = db.row("SELECT * FROM portfolios WHERE id=?", (portfolio_id,)) if portfolio_id is not None else db.row("SELECT * FROM portfolios ORDER BY id DESC LIMIT 1")
    if not r:
        if portfolio_id is None:
            return None
        raise TraderError("That portfolio doesn't exist.")
    return {"id": r["id"], "created": r["created"], "ask": json.loads(r["ask"]), **json.loads(r["data"])}


def listing() -> list[dict]:
    return db.rows("SELECT id, created, json_extract(ask,'$.amount') AS amount, json_extract(ask,'$.currency') AS currency FROM portfolios ORDER BY id DESC LIMIT 50")


def delete(portfolio_id: int) -> None:
    db.run("DELETE FROM portfolios WHERE id=?", (portfolio_id,))


def since(portfolio_id: int) -> dict:
    """What each portfolio would have done since it was suggested, in percent, dividends included. None where a price is missing."""
    p = get(portfolio_id)
    def change(h):
        try:
            frame, info = market.candles(h["symbol"], "1d")
            rate = _to(info.currency, p["ask"]["currency"])
            return h["symbol"], float(frame["close"].iloc[-1]) * (float(rate.iloc[-1]) if rate is not None else 1) / h["own_price"] - 1
        except TraderError:
            return h["symbol"], None
    with ThreadPoolExecutor(6) as pool:
        moved = dict(pool.map(change, p["holdings"]))
    return {k: None if any(moved[h["symbol"]] is None for h in plan["holdings"]) else sum(h["weight"] * moved[h["symbol"]] for h in plan["holdings"]) for k, plan in p["plans"].items()}


NAMES = {"low": "Lower risk", "medium": "Medium risk", "high": "Higher risk"}


def simulate(portfolio_id: int, level: str) -> dict:
    """Buys one of them with pretend money. A simulation account holds one currency, so each currency gets its own."""
    with _placing:
        p = get(portfolio_id)
        if p.get("simulated", {}).get(level):
            raise TraderError("This one is already in simulation. See Accounts.")
        about = {h["symbol"]: h for h in p["holdings"]}
        by: dict[str, list[dict]] = {}
        for h in p["plans"][level]["holdings"]:
            by.setdefault(about[h["symbol"]]["currency"], []).append(h)
        if not by:
            raise TraderError("This portfolio holds only cash.")
        made, failed = [], {}
        for currency, items in by.items():
            cost = sum(h["qty"] * market.candles(h["symbol"], "1d")[0]["close"].iloc[-1] for h in items)
            a = paper.create_account(f"{NAMES[level]} portfolio, {currency}", currency, float(np.ceil(cost * 1.03 + 10 * len(items))))  # room for fees and for prices that move before the market opens
            done = 0
            for h in items:
                try:
                    paper.place(a["id"], h["symbol"], "buy", "market", h["qty"])
                    done += 1
                except TraderError as e:
                    failed[h["symbol"]] = str(e)
            if done:
                made.append(a["id"])
            else:
                paper.delete_account(a["id"])
        if made:
            data = db.row("SELECT data FROM portfolios WHERE id=?", (portfolio_id,))["data"]
            data = json.loads(data)
            data.setdefault("simulated", {})[level] = made
            db.run("UPDATE portfolios SET data=? WHERE id=?", (json.dumps(data), portfolio_id))
        return {"accounts": made, "failed": failed}


def brief() -> dict:
    """The newest suggestion for the assistant's chat, and what the user holds outside Trader."""
    p, own = get(), wealth.brief()
    if not p and own:
        return {"portfolios": None, "held_outside_trader": own, "note": "There is no suggested portfolio yet. The user can make one on the Portfolio page."}
    if not p:
        raise TraderError("There is no suggested portfolio yet. The user can make one on the Portfolio page.")
    about = {h["symbol"]: h for h in p["holdings"]}
    return {"made": pd.Timestamp(p["created"], unit="s").strftime("%Y-%m-%d"), "asked": p["ask"], "fits_their_time": p["fits"], "explained": p["words"], "held_outside_trader": own,
            "portfolios": {k: {**{n: round(plan[n], 1) for n in ("amount", "bad_year", "annual", "worst_fall", "swing")}, "cash_percent": round(100 - sum(h["weight"] for h in plan["holdings"]), 1),
                               "holdings": [{"symbol": h["symbol"], "name": about[h["symbol"]]["name"], "percent": round(h["weight"], 1), "qty": h["qty"]} for h in plan["holdings"]]} for k, plan in p["plans"].items()},
            "meaning": "bad_year is the loss in percent to be ready for in a year. annual, worst_fall and swing are from past prices, in the user's currency"}
