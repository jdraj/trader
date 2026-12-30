"""What the user holds outside Trader, such as gold at Maybank and EPF, and what comes in and goes out each month.

The user types the figures in, in ringgit, and they stay on this computer. Only the price of gold is looked up.
"""
import math
from typing import Annotated, Literal

from pydantic import Field

from . import db, market
from .errors import TraderError
from .strategy import Strict

OWNED = {"cash": "Savings in the bank", "gold": "Gold", "epf": "EPF", "deposits": "Fixed deposits", "asb": "ASB and other fixed-price funds", "shares": "Shares and funds elsewhere",
         "coins": "Coins", "prs": "Private retirement scheme", "property": "Property", "other": "Something else"}
DEBTS = {"home_loan": "Home loan", "loans": "Car, study and other loans", "cards": "Credit cards"}
INCOME = {"salary": "Salary", "rental": "Rent from property", "dividends": "Dividends and interest", "business": "Business or side work", "other_income": "Other income"}
PASSIVE = ("rental", "dividends")
OUNCE = 31.1034768  # grams in a troy ounce
EPF_YEAR, EPF_RATE = 2025, 6.15  # percent, both kinds of savings. Declared 28 February 2026. Update once a year

Amount = Annotated[float, Field(gt=0, le=1e9, allow_inf_nan=False)]


class Wealth(Strict):
    owned: dict[Literal[tuple(OWNED)], Amount] = {}
    gold_in: Literal["grams", "ringgit"] = "grams"
    debts: dict[Literal[tuple(DEBTS)], Amount] = {}
    income: dict[Literal[tuple(INCOME)], Amount] = {}
    spending: Amount | None = None


def get() -> Wealth:
    return Wealth(**(db.get_setting("wealth") or {}))


def save(w: Wealth) -> None:
    db.set_setting("wealth", w.model_dump())


def gold_gram() -> tuple[float, float] | None:
    """The world price of a gram of gold in ringgit, and since when that is known. The last known one while prices can't be loaded."""
    try:
        price = float(market.candles("GC=F", "1d")[0]["close"].iloc[-1]) * float(market.candles("MYR=X", "1d")[0]["close"].iloc[-1]) / OUNCE
        if not math.isfinite(price):
            raise TraderError("No gold price.")
        known = [price, db.now()]
        db.set_setting("gold_gram", known)
    except TraderError:
        known = db.get_setting("gold_gram")
    return tuple(known) if known else None


def values(w: Wealth) -> dict[str, float | None]:
    """Each holding in ringgit. Gold is None if it was entered in grams and no price was ever loaded."""
    out = dict(w.owned)
    if "gold" in out and w.gold_in == "grams":
        gram = gold_gram()
        out["gold"] = out["gold"] * gram[0] if gram else None
    return {k: out[k] for k in OWNED if k in out}


def month(w: Wealth, spending: float | None = None) -> dict:
    income, spending = sum(w.income.values()), spending or w.spending
    return {"income": income, "passive": sum(w.income.get(k, 0) for k in PASSIVE), "spending": spending, "left": income - spending if income and spending else None}


def page() -> dict:
    w = get()
    held = values(w)
    total, debts = sum(v or 0 for v in held.values()), sum(w.debts.values())
    gram = gold_gram() if w.owned.get("gold") and w.gold_in == "grams" else None
    return {"entered": w.model_dump(), "values": held, "total": total, "debts": debts, "net": total - debts, "month": month(w), "gold_gram": gram and {"price": gram[0], "time": gram[1]},
            "epf": {"year": EPF_YEAR, "rate": EPF_RATE}}


def standing(rate: float, years: str, spending: float | None) -> dict | None:
    """What a suggested portfolio has to take into account, with one unit of its currency worth `rate` ringgit. The savings in the bank are left out, because they are what gets invested."""
    w = get()
    if not (set(w.owned) - {"cash"} or w.debts or w.income):
        return None
    held = values(w)
    if held.get("gold", 0) is None:
        raise TraderError("The price of gold couldn't be loaded, so your gold can't be counted. Try again later, or enter your gold in ringgit.")
    v = {k: x / rate for k, x in held.items() if k != "cash"}
    m = month(w, spending * rate if spending else None)
    ready = v.get("deposits", 0) + v.get("asb", 0)
    return {"values": v, "debts": {k: x / rate for k, x in w.debts.items()}, "month": {k: x / rate if x is not None else None for k, x in m.items()}, "ready": ready,
            "steady_later": v.get("epf", 0) if years == "long" else 0, "gold": v.get("gold", 0), "coin": v.get("coins", 0), "shares": v.get("shares", 0)}


def brief() -> dict | None:
    """For the assistant's chat, in ringgit."""
    p = page()
    e = p["entered"]
    if not (e["owned"] or e["debts"] or e["income"]):
        return None
    return {"currency": "MYR", "owned": {OWNED[k]: v and round(v) for k, v in p["values"].items()}, "debts": {DEBTS[k]: v for k, v in e["debts"].items()}, "net_worth": round(p["net"]),
            "monthly_income": {INCOME[k]: v for k, v in e["income"].items()}, "monthly_spending": e["spending"], "note": "Typed in by the user. They may have changed since"}
