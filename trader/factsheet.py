"""A few facts about a symbol for the news study and the chart analysis, gathered here so the AI doesn't spend tokens looking them up.

They say how risky the moment is, not where the price will go: none of them told up from down when the Brain tested them. Most come from
the Brain, so without it the sheet is short or empty. Old figures are left out, because a stale fact is worse than none.
"""
import logging
from datetime import UTC, date, datetime, timedelta

from . import brain, company, db, journal
from .errors import TraderError

log = logging.getLogger("trader.factsheet")
SHARES = ("US shares", "Hong Kong shares", "Bursa Malaysia", "Singapore shares")


def _today() -> date:
    return datetime.fromtimestamp(db.now(), UTC).date()


def _one(sql: str, **values) -> dict | None:
    columns, rows = brain.query(sql, values, limit=1)
    return dict(zip(columns, rows[0])) if rows else None


def _results(symbol: str) -> dict | None:
    if journal.market_name(symbol) not in SHARES:
        return None
    r = company.next_report(symbol)
    return r and {"day": r["day"], "in_days": (date.fromisoformat(r["day"]) - _today()).days, "is": "estimated" if r["estimate"] else "announced"}


def _swing(symbol: str) -> dict | None:
    r = _one("SELECT day, chance, times_usual, big_move, why FROM swings WHERE symbol=$s AND NOT stale AND day >= $since", s=symbol, since=_today() - timedelta(days=7))
    return r and {"as_of": str(r["day"]), "chance_of_big_move_%": round(r["chance"], 1), "times_the_usual_chance": round(r["times_usual"], 1),
                  "big_move_means_over_%": round(r["big_move"], 1), "why": r["why"]}


def _shorts(symbol: str) -> dict | None:
    r = _one("SELECT max(day) AS counted, arg_max_null(days_to_cover, day) AS now, median(days_to_cover) AS usual, "
             "arg_max_null(CASE WHEN split OR shares_short_before <= 0 THEN NULL ELSE 100.0 * shares_short / shares_short_before - 100 END, day) AS change "
             "FROM short_interest WHERE symbol=$s AND day > $year AND published <= $today", s=symbol, year=_today() - timedelta(days=365), today=_today())
    if not r or not r["counted"] or r["now"] is None or (_today() - r["counted"]).days > 45:
        return None
    return {"counted": str(r["counted"]), "days_to_cover": round(r["now"], 1), "usual_this_year": round(r["usual"], 1),
            **({"shares_short_change_%": round(r["change"], 1)} if r["change"] is not None else {})}


def _insiders(symbol: str) -> dict | None:
    """The last 90 days the Brain has. The SEC publishes a quarter at a time, so that is up to about five months ago."""
    end = (_one("SELECT max(filed) AS day FROM insider_trades") or {}).get("day")
    names = company.twins(symbol)  # for two share classes, the trades are under one of them
    if not end or not names or (_today() - end).days > 160:
        return None
    r = _one("SELECT count(DISTINCT insider_id) FILTER (WHERE side='buy') AS buyers, coalesce(sum(value) FILTER (WHERE side='buy'), 0) AS bought, "
             "count(DISTINCT insider_id) FILTER (WHERE side='sell') AS sellers, coalesce(sum(value) FILTER (WHERE side='sell'), 0) AS sold "
             "FROM insider_trades WHERE symbol IN (SELECT unnest($names)) AND filed > $since AND NOT coalesce(planned, false)", names=names, since=end - timedelta(days=90))
    return {"from": str(end - timedelta(days=90)), "to": str(end), "buyers": r["buyers"], "bought_usd": round(r["bought"]), "sellers": r["sellers"], "sold_usd": round(r["sold"])}


PARTS = {"next_results": _results, "swing": _swing, "short_interest": _shorts, "insider_trades_outside_preset_plans": _insiders}


def make(symbol: str) -> dict:
    """What is known, in few words. A part that can't be read is left out, because the analysis works without it."""
    out = {}
    for name, part in PARTS.items():
        if name != "next_results" and not brain.ready():
            continue
        try:
            found = part(symbol)
        except TraderError as e:  # such as a copy of the Brain from before it had this table
            log.info("No %s for %s: %s", name, symbol, e)
            continue
        if found:
            out[name] = found
    return out
