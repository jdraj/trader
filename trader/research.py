"""Looking across many shares at once: the screener, the market map and the economy. All of it reads the Brain's last nightly copy."""
from datetime import date

from . import brain, company
from .errors import TraderError

# name: (label, unit, group, what it means). The unit "bn" means the figure is entered in billions.
FIELDS = {
    **{k: (label, "bn" if k == "market_value" else unit, "Company", about) for k, (label, unit, about) in company.RATIOS.items()},
    "change_1d": ("Change, 1 day", "%", "Price", "The last day's move."),
    "change_1w": ("Change, 1 week", "%", "Price", ""),
    "change_1m": ("Change, 1 month", "%", "Price", ""),
    "change_3m": ("Change, 3 months", "%", "Price", ""),
    "change_6m": ("Change, 6 months", "%", "Price", ""),
    "change_1y": ("Change, 1 year", "%", "Price", ""),
    "above_200_day": ("Above its 200-day average", "%", "Price", "How far the price is above its average of the last 200 days. Below zero means a falling trend."),
    "from_1y_high": ("From its 1-year high", "%", "Price", "Zero at the high, -30 when it has dropped 30% from it."),
    "strength_rank": ("Strength rank", "", "Price", "0 to 100 within its market, by how much it rose over the last year. 90 means stronger than nine in ten."),
    "rsi_14": ("RSI 14", "", "Price", "Under 30 has fallen fast lately, over 70 has risen fast."),
    "volatility": ("Volatility", "%", "Price", "How much the price swings in a year. 20 is calm, 50 is wild."),
    "volume_vs_usual": ("Volume against usual", "×", "Price", "The last day's volume divided by its usual volume."),
    "price": ("Price", "", "Price", "In the share's own currency."),
}
PERIODS = ("change_1d", "change_1w", "change_1m", "change_3m", "change_6m", "change_1y")
MARKETS = ("US", "Bursa Malaysia", "Hong Kong", "Singapore", "Funds", "Crypto", "Forex", "Commodities")


def _rows(sql: str, values: dict | None = None, limit: int = 2000) -> list[dict]:
    columns, found = brain.query(sql, values, limit=limit)
    return [{c: v.isoformat() if isinstance(v, date) else company._num(v) if isinstance(v, float) else v for c, v in zip(columns, r)} for r in found]


def fields() -> list[dict]:
    return [{"name": k, "label": v[0], "unit": v[1], "group": v[2], "about": v[3]} for k, v in FIELDS.items()]


def options() -> dict:
    """What the screener can choose from."""
    if not brain.ready():
        return {"ready": False, "markets": [], "fields": fields()}
    found = _rows("SELECT market, list(DISTINCT sector ORDER BY sector) FILTER (WHERE sector IS NOT NULL) AS sectors, max(day) AS day FROM snapshot GROUP BY market")
    by = {r["market"]: r for r in found}
    return {"ready": True, "markets": [{"name": m, "sectors": by[m]["sectors"] or [], "day": by[m]["day"]} for m in MARKETS if m in by], "fields": fields()}


def screen(market: str, rules: list[tuple[str, str, float]], sector: str | None = None, shariah: bool = False, all_shares: bool = False,
           sort: str = "market_value", descending: bool = True, limit: int = 200) -> dict:
    """Shares that pass every rule. A rule is (field, "min" or "max", value). A share without the figure doesn't pass."""
    unknown = {f for f, _, _ in rules} | {sort}
    if unknown - set(FIELDS):
        raise TraderError(f"There is no figure called {', '.join(sorted(unknown - set(FIELDS)))}.")
    where, values = ["market = $market"], {"market": market}
    if sector:
        where.append("sector = $sector")
        values["sector"] = sector
    if shariah:
        where.append("shariah")
    if not all_shares:
        where.append("easy_to_trade AND NOT stale")
    for i, (field, side, value) in enumerate(rules):
        where.append(f"isfinite({field}) AND {field} {'>=' if side == 'min' else '<='} $v{i}")
        values[f"v{i}"] = float(value)
    condition = " AND ".join(where)
    total = _rows(f"SELECT count(*) AS n FROM snapshot WHERE {condition}", values)[0]["n"]
    rows = _rows(f"SELECT symbol, name, sector, {', '.join(FIELDS)} FROM snapshot WHERE {condition} "
                 f"ORDER BY {sort} IS NULL OR NOT isfinite({sort}), {sort} {'DESC' if descending else 'ASC'}, symbol LIMIT $limit", values | {"limit": limit})
    return {"total": total, "rows": rows}


def market_map(market: str) -> dict:
    """Every share that trades enough to matter, for the map, the sector table and the value chart."""
    if market not in ("US", "Bursa Malaysia"):
        raise TraderError("The market map covers the US and Bursa Malaysia.")
    size = "market_value" if market == "US" else "value_traded"
    # Two share classes of one company, such as GOOG and GOOGL, would count its whole value twice.
    shares = _rows(f"SELECT symbol, name, sector, {size} AS size, {', '.join(PERIODS)}, above_200_day, pe, revenue_growth, net_margin FROM snapshot "
                   f"WHERE market=$m AND easy_to_trade AND NOT stale AND sector IS NOT NULL AND {size} > 0 "
                   "QUALIFY row_number() OVER (PARTITION BY coalesce((SELECT any_value(cik) FROM instruments i WHERE i.symbol = snapshot.symbol)::VARCHAR, symbol) ORDER BY value_traded DESC) = 1 ORDER BY size DESC", {"m": market})
    picks = ", ".join(f"median({p}) FILTER (WHERE isfinite({p})) AS {p}" for p in PERIODS)
    sectors = _rows(f"SELECT sector, count(*) AS shares, {picks}, 100.0 * count(*) FILTER (WHERE above_200_day > 0) / count(above_200_day) AS rising, median(pe) FILTER (WHERE isfinite(pe)) AS pe "
                    "FROM snapshot WHERE market=$m AND easy_to_trade AND NOT stale AND sector IS NOT NULL GROUP BY sector HAVING count(*) > 2 ORDER BY change_1m DESC", {"m": market})
    day = _rows("SELECT max(day) AS day FROM snapshot WHERE market=$m", {"m": market})[0]["day"]
    return {"day": day, "size": "Market value" if market == "US" else "Value traded a day", "currency": "USD" if market == "US" else "MYR", "shares": shares, "sectors": sectors}


SWING_GROUPS = {"US shares": ("US",), "Bursa shares": ("Bursa Malaysia",), "Currencies": ("Forex",), "Commodities": ("Commodities",), "Crypto": ("Crypto",), "Indices and funds": ("Indices", "Funds")}
SECTOR_FUNDS = {"XLE": "Energy", "XLF": "Financials", "XLV": "Health care", "XLK": "Technology", "XLI": "Industrials", "XLY": "Consumer discretionary", "XLP": "Consumer staples",
                "XLU": "Utilities", "XLB": "Materials", "XLRE": "Real estate", "XLC": "Communication services", "SMH": "Chip makers"}


def swings(group: str = "Industries") -> dict:
    """What may move far more than usual in the next five trading days, and how that score did in past years. It never says which way."""
    if group != "Industries" and group not in SWING_GROUPS:
        raise TraderError(f"There is no group called {group}.")
    if brain.ready() and not {"swings", "swings_test"} <= {t["table"] for t in brain.tables()}:
        raise TraderError("The swing scores arrive with the Brain's next nightly refresh.")
    markets = ("US", "Bursa Malaysia") if group == "Industries" else SWING_GROUPS[group]
    values = {f"m{i}": m for i, m in enumerate(markets)}
    where = f"market IN ({', '.join('$' + k for k in values)})"
    if group == "Industries":
        rows = _rows("SELECT market, sector, count(*) AS shares, avg(chance) AS chance, avg(times_usual) AS times_usual, avg(expected_move) AS expected_move, list(symbol ORDER BY chance DESC)[1:3] AS top, "
                     f"count(results_day) AS results FROM swings WHERE {where} AND easy_to_trade AND NOT stale AND sector IS NOT NULL GROUP BY market, sector HAVING count(*) > 4 ORDER BY times_usual DESC", values)
    else:
        rows = _rows(f"SELECT symbol, name, sector, chance, times_usual, expected_move, big_move, results_day, why FROM swings WHERE {where} AND easy_to_trade AND NOT stale ORDER BY chance DESC, times_usual DESC, symbol LIMIT 60", values)
        for r in rows:
            if r["symbol"] in SECTOR_FUNDS:
                r["name"] = f"{SECTOR_FUNDS[r['symbol']]}, US fund"
    test = _rows(f"SELECT sum(any_time * days) / sum(days) AS any_time, sum(flagged * days) / sum(days) AS flagged, min(year) AS since, max(year) AS until FROM swings_test WHERE {where}", values)[0]
    return {"group": group, "day": _rows(f"SELECT max(day) AS day FROM swings WHERE {where}", values)[0]["day"], "rows": rows, "test": test if test["since"] else None}


def economy() -> dict:
    series: dict[str, dict] = {}
    for r in _rows("SELECT country, indicator, unit, period, value FROM economy WHERE period >= current_date - INTERVAL 11 YEAR ORDER BY period", limit=10_000):
        key = f"{r['country']} {r['indicator']}"
        series.setdefault(key, {"country": r["country"], "name": r["indicator"], "unit": r["unit"], "points": []})["points"].append([r["period"], r["value"]])
    # One value a week is enough for ten years of yields.
    yields = _rows("SELECT max(day) AS day, arg_max(us_3m, day) AS us_3m, arg_max(us_2y, day) AS us_2y, arg_max(us_10y, day) AS us_10y FROM rates "
                   "WHERE day >= current_date - INTERVAL 10 YEAR GROUP BY date_trunc('week', day) ORDER BY 1")
    futures = _rows("SELECT name, symbol, day, net_percent, crowding FROM futures_positions WHERE isfinite(crowding) QUALIFY row_number() OVER (PARTITION BY name ORDER BY day DESC) = 1 ORDER BY crowding DESC")
    return {"series": list(series.values()), "yields": yields, "futures": futures}
