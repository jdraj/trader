"""Options on US shares and funds: the contracts on offer, what they cost, and estimates worked out from their prices.

A contract is named the way Yahoo names it: AAPL270108C00300000 is Apple, 8 January 2027, a call at 300.
Only buying calls and puts, and selling the ones you hold, is supported. The most a buyer can lose is what they paid.
"""
import logging
import math
import re
import threading
import time

import pandas as pd

from . import db, market
from .errors import TraderError

log = logging.getLogger("trader.options")
SIZE = 100  # shares behind one contract
CONTRACT = re.compile(r"([A-Z]{1,5})(\d{6})([CP])(\d{8})")
CODE = re.compile(r"([A-Z.]{1,6})(\d{6})([CP])(\d{1,8})")
SHARE = re.compile(r"[A-Z]{1,5}(-[A-Z])?")
TWO_CLASSES = {"BRKB": "BRK-B", "BFB": "BF-B"}  # contracts leave the dash out of the share's symbol
NEW_YORK = "America/New_York"
WARN_DAYS = 3


# ---- Names ----

def parse(symbol: str) -> dict | None:
    m = CONTRACT.fullmatch(symbol)
    if not m:
        return None
    try:
        expiry = pd.to_datetime(m[2], format="%y%m%d").date()
    except ValueError:
        return None
    return {"underlying": TWO_CLASSES.get(m[1], m[1]), "expiry": expiry.isoformat(), "kind": "call" if m[3] == "C" else "put", "strike": int(m[4]) / 1000}


def label(symbol: str) -> str:
    o = parse(symbol)
    if not o:
        return symbol
    d = pd.Timestamp(o["expiry"])
    return f"{o['underlying']} {o['strike']:g} {o['kind']}, {d.day} {d:%b %Y}"


def described(symbol: str, qty: float) -> str:
    """How an amount of something is said in messages."""
    return f"{qty:g} {'contract' if qty == 1 else 'contracts'} of {label(symbol)}" if parse(symbol) else f"{qty:g} {symbol}"


def code_for(symbol: str) -> str:
    """AAPL270108C00300000 -> US.AAPL270108C300000"""
    m = CONTRACT.fullmatch(symbol)
    return f"US.{m[1]}{m[2]}{m[3]}{int(m[4])}"


def symbol_for(base: str) -> str | None:
    m = CODE.fullmatch(base)
    return f"{m[1].replace('.', '')}{m[2]}{m[3]}{int(m[4]):08d}" if m else None


# ---- Time and value ----

def _ends(expiry: str) -> float:
    return pd.Timestamp(f"{expiry} 16:00", tz=NEW_YORK).timestamp()


def years_left(expiry: str) -> float:
    return max(_ends(expiry) - db.now(), 0) / (365 * 86400)


def days_left(expiry: str) -> int:
    today = pd.Timestamp(db.now(), unit="s", tz="UTC").tz_convert(NEW_YORK).date()
    return (pd.Timestamp(expiry).date() - today).days


def expired(symbol: str) -> bool:
    return db.now() >= _ends(parse(symbol)["expiry"])


def _below(x: float) -> float:
    """Share of a normal distribution below x."""
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _d1(spot, strike, years, rate, iv):
    return (math.log(spot / strike) + (rate + iv * iv / 2) * years) / (iv * math.sqrt(years))


def value(kind: str, spot: float, strike: float, years: float, rate: float, iv: float) -> float:
    """The Black-Scholes value. It leaves out dividends and the right to exercise early, so it's an estimate."""
    sign = 1 if kind == "call" else -1
    if years <= 0 or iv <= 0:
        return max(0.0, sign * (spot - strike))
    d1 = _d1(spot, strike, years, rate, iv)
    return sign * (spot * _below(sign * d1) - strike * math.exp(-rate * years) * _below(sign * (d1 - iv * math.sqrt(years))))


def implied(kind: str, price: float, spot: float, strike: float, years: float, rate: float) -> float | None:
    """The yearly volatility at which the estimate matches the price, or nothing when no volatility does."""
    low, high = 0.01, 5.0
    if years <= 0 or not value(kind, spot, strike, years, rate, low) < price < value(kind, spot, strike, years, rate, high):
        return None
    for _ in range(50):
        mid = (low + high) / 2
        low, high = (mid, high) if value(kind, spot, strike, years, rate, mid) < price else (low, mid)
    return (low + high) / 2


def estimates(kind: str, price: float, spot: float, strike: float, years: float, rate: float) -> dict:
    """What a price implies: volatility, how the option moves with the share, what a day costs, and the chance of ending in profit."""
    sign = 1 if kind == "call" else -1
    breakeven = strike + sign * price
    out = {"breakeven": breakeven, "iv": None, "delta": None, "theta": None, "chance": None}
    iv = implied(kind, price, spot, strike, years, rate)
    if iv is None or breakeven <= 0:
        return out
    d1 = _d1(spot, strike, years, rate, iv)
    tomorrow = value(kind, spot, strike, max(years - 1 / 365, 0), rate, iv)
    return {**out, "iv": iv, "delta": sign * _below(sign * d1), "theta": tomorrow - value(kind, spot, strike, years, rate, iv),
            "chance": _below(sign * (_d1(spot, breakeven, years, rate, iv) - iv * math.sqrt(years)))}


def interest_rate() -> float:
    try:
        rate = float(market.candles("^IRX", "1d")[0]["close"].iloc[-1]) / 100
        return rate if 0 <= rate < 0.2 else 0.04
    except (TraderError, KeyError, IndexError):
        return 0.04


# ---- Contracts and prices ----

_cache: dict[tuple, tuple[float, object]] = {}
_lock = threading.Lock()
_moomoo_after = 0.0  # when Moomoo's option prices may be tried again, after it refused them


def _kept(key: tuple, seconds: float, load):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < seconds:
            return hit[1]
    found = load()
    with _lock:
        if len(_cache) > 200:
            _cache.clear()
        _cache[key] = (time.time(), found)
    return found


def _share(symbol: str) -> str:
    symbol = market.clean_symbol(symbol)
    o = parse(symbol)
    if o:
        return o["underlying"]
    if not SHARE.fullmatch(symbol):
        raise TraderError(f"Options here are for US shares and funds, such as AAPL or SPY, not {symbol}.")
    return symbol


def _yahoo_dates(symbol: str) -> list[str]:
    import yfinance as yf

    try:
        return list(yf.Ticker(symbol).options)
    except Exception as e:
        raise TraderError(f"Yahoo Finance didn't return options for {symbol}: {e}") from e


def _yahoo_chain(symbol: str, expiry: str) -> dict:
    import yfinance as yf

    try:
        found = yf.Ticker(symbol).option_chain(expiry)
    except Exception as e:
        raise TraderError(f"Yahoo Finance didn't return options for {symbol}: {e}") from e
    return {"share": found.underlying or {}, "rows": pd.concat([found.calls, found.puts]).to_dict("records")}


def dates(symbol: str) -> list[dict]:
    symbol = _share(symbol)
    found = [{"expiry": d, "days": days_left(d)} for d in _kept(("dates", symbol), 1800, lambda: _yahoo_dates(symbol)) if db.now() < _ends(d)]
    if not found:
        raise TraderError(f"{symbol} has no options on Yahoo Finance.")
    return found


def _number(v) -> float | None:
    from . import broker
    return broker.number(v)


def _moomoo_prices(symbols: list[str]) -> dict[str, dict]:
    """Live prices, if the user's Moomoo plan includes them for programs. Otherwise nothing."""
    global _moomoo_after
    from . import broker
    if not broker.config()["on"] or time.time() < _moomoo_after:
        return {}
    out = {}
    try:
        for i in range(0, len(symbols), 400):
            for s in broker.snapshot([code_for(x) for x in symbols[i:i + 400]]):
                out[broker.symbol_for(s["code"])] = {"bid": _number(s.get("bid_price")), "ask": _number(s.get("ask_price")), "last": _number(s.get("last_price")),
                                                     "volume": _number(s.get("volume")), "open_interest": _number(s.get("option_open_interest"))}
    except TraderError as e:
        log.info("No option prices from Moomoo: %s", e)
        _moomoo_after = time.time() + 300
        return {}
    return out


def _fair(bid, ask, last) -> float | None:
    """The middle of the bid and ask. Without both, as when the market is closed, the last trade."""
    return (bid + ask) / 2 if bid and ask and ask >= bid else last or None


def chain(symbol: str, expiry: str | None = None) -> dict:
    symbol = _share(symbol)
    ahead = dates(symbol)
    if expiry is None:  # the first one at least three weeks away: near ones lose their value fastest
        expiry = next((d["expiry"] for d in ahead if d["days"] >= 21), ahead[-1]["expiry"])
    if expiry not in [d["expiry"] for d in ahead]:
        raise TraderError(f"{symbol} has no options that end on {expiry}.")
    return {**_kept(("chain", symbol, expiry), 20, lambda: _chain(symbol, expiry)), "dates": ahead}


def _chain(symbol: str, expiry: str) -> dict:
    raw, root = _yahoo_chain(symbol, expiry), symbol.replace("-", "")
    share, currency = raw["share"], raw["share"].get("currency") or "USD"
    spot = _number(share.get("regularMarketPrice"))
    if not spot:
        raise TraderError(f"There is no price for {symbol} right now.")
    rows = {r["contractSymbol"]: r for r in raw["rows"]
            if r.get("contractSize") == "REGULAR" and (m := CONTRACT.fullmatch(r["contractSymbol"])) and m[1] == root}  # others stand for an odd number of shares
    live = _moomoo_prices(sorted(rows))
    years, rate, strikes = years_left(expiry), interest_rate(), {}
    for name, r in rows.items():
        o = parse(name)
        q = live.get(name) or {"bid": _number(r["bid"]), "ask": _number(r["ask"]), "last": _number(r["lastPrice"]), "volume": _number(r["volume"]), "open_interest": _number(r["openInterest"])}
        price = _fair(q["bid"], q["ask"], q["last"])
        strikes.setdefault(o["strike"], {"strike": o["strike"], "call": None, "put": None})[o["kind"]] = {
            "symbol": name, **q, "bid": q["bid"] or None, "ask": q["ask"] or None, "price": price,
            **(estimates(o["kind"], price, spot, o["strike"], years, rate) if price else {"breakeven": None, "iv": None, "delta": None, "theta": None, "chance": None})}
    if not strikes:
        raise TraderError(f"{symbol} has no standard options that end on {expiry}.")
    quoted = any(c and c["bid"] and c["ask"] for r in strikes.values() for c in (r["call"], r["put"]))
    return {"symbol": symbol, "name": share.get("longName") or share.get("shortName") or symbol, "currency": currency, "price": spot, "expiry": expiry, "days": days_left(expiry), "years": years,
            "rate": rate, "size": SIZE, "source": "Moomoo, live" if live else "Yahoo Finance, may be delayed", "open": share.get("marketState") == "REGULAR", "quoted": quoted,
            "rows": [strikes[k] for k in sorted(strikes)]}


def contract(symbol: str) -> dict:
    """One contract with its prices, and the share behind it."""
    o = parse(symbol)
    if not o:
        raise TraderError(f"{symbol} isn't an option contract.")
    if expired(symbol):
        raise TraderError(f"{label(symbol)} has expired.")
    found = chain(o["underlying"], o["expiry"])
    side = next((r[o["kind"]] for r in found["rows"] if r["strike"] == o["strike"]), None)
    if not side or side["symbol"] != symbol:
        raise TraderError(f"There is no {label(symbol)}.")
    return {**o, **side, "label": label(symbol), "share": found["price"], "currency": found["currency"], "source": found["source"], "open": found["open"]}


def quote(symbol: str) -> dict:
    if live := _moomoo_prices([symbol]).get(symbol):
        price, source = _fair(live["bid"], live["ask"], live["last"]), "Moomoo, live"
        if price:
            return {"price": price, "bid": live["bid"] or None, "ask": live["ask"] or None, "source": source}
    c = contract(symbol)
    if not c["price"]:
        raise TraderError(f"{c['label']} has no price. It may never have traded.")
    return {k: c[k] for k in ("price", "bid", "ask", "source")}


def brief(symbol: str, expiry: str | None, kind: str | None, strikes: int) -> dict:
    """The contracts around the share's price, kept short for the assistant."""
    c = chain(symbol, expiry)
    near = sorted(sorted(c["rows"], key=lambda r: abs(r["strike"] - c["price"]))[:strikes], key=lambda r: r["strike"])
    short = lambda o: o and {k: round(v, 4) if isinstance(v, float) else v for k, v in o.items()}  # noqa: E731
    return {**{k: c[k] for k in ("symbol", "name", "currency", "price", "expiry", "days", "size", "source", "open")}, "expiries": [d["expiry"] for d in c["dates"]],
            "rows": [{"strike": r["strike"], **{k: short(r[k]) for k in ("call", "put") if kind in (None, k)}} for r in near],
            "note": "Prices are per share, and one contract is 100 shares. iv, delta, theta (per day) and chance (of ending above break-even for a buyer at this price) are estimates."}


# ---- Expiry reminders ----

_next_look = 0.0


def tick() -> None:
    """Reminds the user while an option they hold can still be sold. After its last day it's gone, or it turned into shares."""
    global _next_look
    from . import alerts, broker
    if not broker.config()["on"] or time.time() < _next_look:
        return
    _next_look = time.time() + 1800
    told = db.get_setting("option_reminders", {})
    try:
        for a in broker.accounts():
            if not a["options"]:
                continue
            for p in broker.positions(a):
                o = parse(p["symbol"])
                if not o or expired(p["symbol"]) or (days := days_left(o["expiry"])) > WARN_DAYS or told.get(f"{a['id']}|{p['symbol']}") == days:
                    continue
                told[f"{a['id']}|{p['symbol']}"] = days
                db.set_setting("option_reminders", told)
                turns = "buying" if (o["kind"] == "call") == (p["side"] != "SHORT") else "selling"
                alerts.tell(f"{label(p['symbol'])} ends {'today' if days == 0 else 'tomorrow' if days == 1 else f'in {days} days'}",
                            f"You hold {p['qty']:g} in {a['label']}. Decide before the US market closes that day. If it's worth nothing then, it's gone. "
                            f"If it's worth something, it can turn into {turns} {SIZE} shares at {o['strike']:g} for each contract.", "order", o["underlying"])
    except TraderError as e:
        log.info("Couldn't check for options that end soon: %s", e)
    ahead = {k: v for k, v in told.items() if (o := parse(k.partition("|")[2])) and days_left(o["expiry"]) >= 0}
    if ahead != told:
        db.set_setting("option_reminders", ahead)
