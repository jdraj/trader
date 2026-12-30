"""What the AI can do. Each tool's input is checked against its model before it runs."""
from typing import Literal

from pydantic import Field, ValidationError

from .. import alerts, automation, backtest, brain, broker, company, filings, ideas, indicators, journal, lessons, market, news, notes, odds, options, paper, plans, portfolio, runs, strategies, study, suggestions
from ..errors import TraderError
from ..strategy import Group, Sizing, Stop, Strategy, Strict, Target

Interval = Literal["1m", "5m", "15m", "30m", "1h", "1d", "1wk"]


class IndicatorRequest(Strict):
    name: str = Field(description="One of: " + ", ".join(indicators.CATALOG))
    params: dict[str, int | float | str] = Field(default_factory=dict, description="e.g. {\"length\": 50}")


class SearchSymbols(Strict):
    """Find the exact symbol for a company, fund, currency pair or coin."""
    query: str


class GetPrices(Strict):
    """Get recent price bars and, optionally, indicator values for a symbol. The last bar may still be forming."""
    symbol: str = Field(description="Yahoo-style symbol: AAPL, 1155.KL (Bursa), 0700.HK, BTC-USD, MYR=X")
    interval: Interval = "1d"
    bars: int = Field(60, ge=1, le=300)
    indicators: list[IndicatorRequest] = Field(default_factory=list, max_length=8)


class UpdateChart(Strict):
    """Change what the user's chart shows. Fields left out stay as they are; the list of indicators replaces what was there."""
    symbol: str | None = None
    interval: Interval | None = None
    indicators: list[IndicatorRequest] | None = Field(None, max_length=8)


class StudyChart(Strict):
    """Measure a chart: its turning points, support and resistance levels, trend lines, channels, Fibonacci retracements, trend and momentum.
    Each find has an id that draw_on_chart can draw. Use it before judging or drawing on a chart, instead of get_prices."""
    symbol: str
    interval: Interval = "1d"
    bars: int = Field(200, ge=study.MIN_BARS, le=study.MAX_BARS, description="How far back to look")


class DrawPoint(Strict):
    time: str | None = Field(None, description="Time of the bar: 2026-01-31, or 2026-01-31 14:30 in the exchange's time. Not needed for a level")
    price: float | None = Field(None, description="Not needed for a vertical line")


class Drawing(Strict):
    id: str | None = Field(None, description="Something the study found, such as F1, L2, T1 or C1. Prefer this")
    kind: Literal[tuple(study.POINTS)] | None = Field(None, description="Only without an id, for a drawing of your own")
    points: list[DrawPoint] | None = Field(None, max_length=3, description="Only with kind. level, vertical, text: 1. trend, ray: 2. box: 2 opposite corners. "
                                           "fib: where the move started, then where it ended. channel: 2 on the first line, 1 on the second")
    label: str = Field("", max_length=32, description="Two to four words shown on the chart, such as: Support, tested 3 times. Leave out prices, the chart shows them")


class DrawOnChart(Strict):
    """Draw on a symbol's chart. The user can move or delete what you draw. Replaces your earlier drawings on that symbol, never the user's own.
    It doesn't switch charts: if the user's chart shows something else, call update_chart too."""
    symbol: str
    interval: Interval = "1d"
    study: str | None = Field(None, description="The study the ids come from")
    drawings: list[Drawing] = Field(max_length=10, description="An empty list only removes yours")
    keep_earlier: bool = Field(False, description="True adds to your earlier drawings")
    add_indicators: list[IndicatorRequest] = Field(default_factory=list, max_length=2, description="Shown next to the ones already there. Only if your reading rests on them")


class ListStrategies(Strict):
    """List the saved strategies with their full rules."""


class SaveRuleStrategy(Strict):
    """Save a strategy built from rules, new or replacing an existing one. Prefer this over Python when rules can express it."""
    name: str
    strategy_id: int | None = Field(None, description="Set to replace an existing strategy")
    direction: Literal["long", "short"] = "long"
    entry: Group
    exit: Group = Field(default_factory=Group)
    stop: Stop | None = None
    target: Target | None = None
    sizing: Sizing = Field(default_factory=Sizing)


class SavePythonStrategy(Strict):
    """Save a strategy written in Python. The user must read and approve the code before it can run.

    The code defines signals(df, ta) and returns two boolean Series: entry, exit. df has open, high, low, close and
    volume, indexed by time. For US S&P 500 companies it also has company figures as they were known on
    each day, if the code names them: df["company_pe"], df["company_revenue_growth"] and so on, with the same names as in rules. ta offers the indicators, e.g. ta.rsi(df, 14), ta.macd(df)["signal"], ta.crosses_above(a, b).
    pd and np are available. Never use later bars: no shift(-1), no whole-series max or mean."""
    name: str
    strategy_id: int | None = None
    direction: Literal["long", "short"] = "long"
    code: str
    stop: Stop | None = None
    target: Target | None = None
    sizing: Sizing = Field(default_factory=Sizing)


class RunBacktest(Strict):
    """Test a saved strategy on past prices. The last 30% is reported separately as unseen data."""
    strategy_id: int
    symbol: str
    interval: Interval = "1d"
    start: str | None = Field(None, description="YYYY-MM-DD")
    end: str | None = Field(None, description="YYYY-MM-DD")
    cash: float = Field(10_000, gt=0)


class ListAccounts(Strict):
    """List the simulation accounts with balances, positions, recent orders and running automations, and the user's step plans, which only the user can start or approve."""


class CreateAccount(Strict):
    """Create a simulation account with pretend money."""
    name: str
    currency: str = Field("USD", description="Must match the currency of the symbols it will trade")
    cash: float = Field(10_000, gt=0)


class PlaceOrder(Strict):
    """Place an order in a simulation account. No real money is involved."""
    account_id: int
    symbol: str
    side: Literal["buy", "sell"]
    type: Literal["market", "limit", "stop"] = "market"
    qty: float = Field(gt=0, description="US shares can be bought in parts of 0.0001, for at least 5 US dollars. Short sales need whole shares")
    price: float | None = Field(None, description="For limit and stop orders")
    stop_loss: float | None = Field(None, description="Price that closes the position at a loss")
    take_profit: float | None = Field(None, description="Price that closes the position at a profit")


class SuggestTrade(Strict):
    """Show a trade you suggest as a card under your reply, where the user can choose the account and size and place it with a click. Nothing is placed until they do.
    Use it every time you suggest a specific trade in a share, fund, coin or currency, for simulation and Moomoo alike. At most 3 per reply."""
    symbol: str
    side: Literal["buy", "sell"] = Field(description="sell closes a holding, or goes short in simulation")
    type: Literal["market", "limit", "stop"] = Field("market", description="stop enters once the price reaches a trigger, in simulation only")
    price: float | None = Field(None, description="For limit and stop orders")
    stop_loss: float | None = Field(None, description="Needed unless this sells something the user holds")
    take_profit: float | None = Field(None, description="Give one unless this sells something the user holds")
    risk_percent: float = Field(1, gt=0, le=100, description="Part of the account lost if the stop loss is hit. The app works out the quantity from it")
    qty: float | None = Field(None, gt=0, description="Only if the user named a quantity")
    simulation_account_id: int | None = Field(None, description="Only if the user named the account")
    moomoo_account_id: str | None = Field(None, description="Only if the user asked for Moomoo. From get_moomoo_accounts")
    reason: str = Field(max_length=300, description="Why, and what would prove it wrong, in one or two short sentences")


class SetProtection(Strict):
    """Replace the stop loss and take profit on an open simulated position. Leaving one out removes it."""
    account_id: int
    symbol: str
    stop_loss: float | None = None
    take_profit: float | None = None


class ClosePosition(Strict):
    """Close a whole simulated position at the market price."""
    account_id: int
    symbol: str


class CancelOrder(Strict):
    """Cancel an open simulated order."""
    order_id: int


class StartAutomation(Strict):
    """Let a saved strategy trade by itself in a simulation account. Only do this when the user asks for it."""
    strategy_id: int
    account_id: int
    symbol: str
    interval: Interval = "1d"


class StopAutomation(Strict):
    """Stop a running automation. Open positions stay open."""
    automation_id: int


class CreateAlert(Strict):
    """Set an alert that notifies the user, also when the app's window is closed. Only when they ask to be told about something. Alerts never trade.
    Give exactly one of price_above, price_below, day_move_percent, rules, news or filings."""
    symbol: str | None = Field(None, description="Needed for all but news and filings. For news, a watchlist symbol, or leave out. For filings, a US company, or leave out for all that the user holds or watches")
    price_above: float | None = Field(None, description="Tells once, when the price reaches this")
    price_below: float | None = None
    day_move_percent: float | None = Field(None, description="Moves this much in a day, up or down")
    rules: Group | None = Field(None, description="Chart rules, as in strategies. Tells each time they become true")
    interval: Interval = Field("1d", description="Bar size for rules")
    news: Literal["major", "about_symbol", "words"] | None = Field(None, description="major: anything several outlets report at once")
    news_words: str = Field("", max_length=100, description="Words that must all appear in the story")
    filings: list[Literal["results", "leaders", "deals", "shares", "trouble"]] | None = Field(None, min_length=1, description="SEC filings on these topics: results, changes at the top, big deals, new shares for sale, signs of trouble")


class ListAlerts(Strict):
    """List the user's alerts and what they reported lately."""


class DeleteAlert(Strict):
    """Delete an alert."""
    alert_id: int


class SearchNews(Strict):
    """Search headlines from news, science, official and forum feeds, newest first. Without a query it returns the latest."""
    query: str = Field("", max_length=100, description="Words that must all appear. Keep it to one or two.")
    kind: Literal["markets", "world", "science", "official", "forum", "company"] | None = Field(None, description="company means stories about the user's watchlist")
    symbol: str | None = Field(None, description="Only stories about this watchlist symbol")
    hours: float = Field(48, gt=0, le=720)
    limit: int = Field(40, ge=1, le=100)


class ReadStory(Strict):
    """Read the text of one story from search_news."""
    news_id: int


class GetOdds(Strict):
    """Get what Polymarket bettors think will happen in the economy, politics, world events, tech and crypto. Chances and one-day changes are in percentage points."""
    query: str = Field("", max_length=100, description="Words that must all appear, such as: fed. Empty for the most traded")


class GetFund(Strict):
    """See what a big fund bought and sold between its last two quarterly filings."""
    fund: Literal[tuple(filings.FUNDS.values())]


class GetInsiders(Strict):
    """See open-market trades by a US company's own directors and executives over the last 90 days."""
    symbol: str


class SaveIdea(Strict):
    """Save a trade idea for the user to review. The app records today's price and tracks how the idea turns out."""
    symbol: str
    direction: Literal["long", "short"]
    title: str = Field(max_length=90, description="The idea in one plain sentence")
    thesis: str = Field(max_length=700, description="Why the price should move, and why it may not have fully moved yet")
    risk: str = Field(max_length=400, description="What would prove the idea wrong")
    horizon: Literal["days", "weeks", "months"]
    strength: Literal["weak", "fair", "strong"] = Field(description="How good the evidence is, not how large the gain could be")
    stop: float
    target: float
    news_ids: list[int] = Field(default_factory=list, max_length=8, description="Stories that support it, from search_news")
    other_evidence: list[str] = Field(default_factory=list, max_length=5, description="Odds, filings or price facts, one short line each")


class SaveNote(Strict):
    """Save a short note on what news means for one investment, so the user can follow it over time."""
    name: str = Field(max_length=80, description="Company, fund, currency, commodity, coin or sector")
    symbol: str | None = Field(None, description="Yahoo-style symbol, such as NVDA, 1155.KL or GC=F. Leave out if it has none")
    view: Literal["good", "avoid", "watch"] = Field(description="good: more attractive to own. avoid: less so. watch: matters, but unclear which way")
    reason: str = Field(max_length=500, description="How the news reaches the price, and what is still uncertain")
    news_ids: list[int] = Field(default_factory=list, max_length=8)
    other_evidence: list[str] = Field(default_factory=list, max_length=5)


class ListNotes(Strict):
    """List the current note on each investment and how its price moved since."""


class GetMoomoo(Strict):
    """See the user's Moomoo accounts, real and Paper Trading, with balances, positions and orders. Only when they ask about them or want a trade there."""


class ProposeOrder(Strict):
    """Write an order for the user's Moomoo account. It is NOT sent: the user must approve it in the app first. Only when they ask for a trade there.
    Moomoo takes no real orders for Malaysian (.KL) shares from this app: tell the user to place those in the Moomoo app."""
    account_id: str = Field(description="From get_moomoo_accounts")
    symbol: str
    side: Literal["buy", "sell"]
    type: Literal["market", "limit"] = "limit"
    qty: int = Field(gt=0)
    price: float | None = Field(None, description="For limit orders")
    stop_loss: float | None = Field(None, description="For buys in a real account. Placed at Moomoo after the buy fills")
    reason: str = Field(max_length=400, description="Why, and what would prove it wrong")


class GetOptions(Strict):
    """See calls and puts on a US share or fund for one expiry date, nearest to the share's price, with their cost, break-even price and estimates."""
    symbol: str = Field(description="The share, e.g. AAPL")
    expiry: str | None = Field(None, description="YYYY-MM-DD, one of the expiries this tool lists. Left out, about a month ahead")
    kind: Literal["call", "put"] | None = None
    strikes: int = Field(10, ge=1, le=40)


class ProposeOption(Strict):
    """Write an order to buy a call or put, or to sell one the user holds, in their Moomoo account. It is NOT sent: the user must approve it in the app first.
    Only when they ask for or want a suggestion of an options trade. It shows as a card under your reply."""
    account_id: str = Field(description="One from get_moomoo_accounts whose `options` is true")
    contract: str = Field(description="The contract's symbol from get_options, e.g. AAPL270108C00300000")
    side: Literal["buy", "sell"]
    contracts: int = Field(gt=0, description="One contract is 100 shares")
    price: float = Field(gt=0, description="Limit price per share. The ask to buy now, the bid to sell now")
    reason: str = Field(max_length=400, description="Why, and what would prove it wrong")


class GetJournal(Strict):
    """See how the user's own finished trades did, in total and by setup, market, time of day, weekday, holding time and symbol. Only when they ask about
    their own trading. Say so when a group has too few trades to judge."""
    kind: Literal["real", "paper", "sim"] | None = Field(None, description="Real money, Moomoo Paper Trading or simulation. Leave out for the one that has trades")
    days: int | None = Field(None, ge=1, le=3650, description="Only trades finished in this many days. Leave out for all")


class CheckMyHistory(Strict):
    """How the user did with trades like the one you are about to suggest: same market, time of day, symbol and kind of entry, plus the lessons from
    their own trades. Call it before you suggest a trade."""
    symbol: str
    direction: Literal["long", "short"]


class GetPortfolio(Strict):
    """See the newest portfolios Trader suggested on the Portfolio page: what to hold at lower, medium and higher risk, how much in each, and why.
    Also what the user holds outside Trader, such as gold and EPF, and their monthly income. Use it when they ask about any of these."""


class ListMoomooStrategies(Strict):
    """List the strategies that watch the user's Moomoo accounts, what they hold, how they did, and today's result against the daily loss limit."""


class StartMoomooStrategy(Strict):
    """Let a saved strategy watch a symbol for the user's Moomoo PAPER account. When its signal comes it writes an order, which the user must approve.
    Only when the user asks for it. For a real account the user starts it themselves, under Strategies, Run."""
    strategy_id: int
    account_id: str = Field(description="A Paper Trading account from get_moomoo_accounts")
    symbol: str
    interval: Literal["15m", "30m", "1h", "1d", "1wk"] = "1d"
    budget: float = Field(gt=0, description="Money it may use, in the symbol's currency")


class StopMoomooStrategy(Strict):
    """Stop a strategy that watches a Moomoo account. Shares it holds stay, with their stop loss."""
    run_id: int


class GetCompany(Strict):
    """Read a company's accounts: revenue, profit, cash, debt, margins, valuation against its sector and its own past, similar companies and the next results date.
    Works for any listed company. Use it before judging whether a share is cheap, growing or in debt."""
    symbol: str


class ListIdeas(Strict):
    """List saved ideas with how each has done and the overall record."""


class GetMarketBrief(Strict):
    """Get a one-page summary of the markets as of the last close: indices, sectors, strongest and weakest shares, unusual moves, currencies, commodities, crypto, rates,
    the Malaysian and US economy, and crowded futures bets. Start here for any broad question about the market, then look closer with ask_brain."""


class ListBrainTables(Strict):
    """List the Brain's tables and columns. Call it once before the first ask_brain in a conversation."""


class AskBrain(Strict):
    """Search about 1,700 US, Bursa Malaysia, Hong Kong and Singapore shares, funds, currencies, coins and commodities at once: screening, ranking, company accounts, ten years of daily prices,
    the economy, futures positions and published strategy signals. Much cheaper than get_prices for comparing many symbols. The data is from the last nightly refresh, so use get_prices for today's price."""
    sql: str = Field(max_length=4000, description="One DuckDB SELECT. Name only the columns you need, and let SQL do the averaging and ranking instead of fetching rows")
    limit: int = Field(30, ge=1, le=100)


def _num(v):
    return None if v is None or v != v else float(f"{v:.6g}")


def get_prices(a: GetPrices, emit):
    frame, info = market.candles(a.symbol, a.interval)
    columns = {k: frame[k] for k in market.COLUMNS}
    for item in a.indicators:
        for output, series in indicators.compute(frame, item.name, item.params).items():
            suffix = "_".join(str(v) for v in item.params.values())
            columns["_".join(x for x in (item.name, suffix, output if output != "value" else "") if x)] = series
    tail = {k: s.iloc[-a.bars:] for k, s in columns.items()}
    index = frame.index[-a.bars:]
    fmt = "%Y-%m-%d" if a.interval in ("1d", "1wk") else "%Y-%m-%d %H:%M"
    return {"instrument": info.as_dict(), "columns": ["time", *tail],
            "last_bar_is_forming": len(market.closed_bars(frame, a.interval)) < len(frame),
            "rows": [[ts.strftime(fmt), *(_num(s.iloc[i]) for s in tail.values())] for i, ts in enumerate(index)]}


def update_chart(a: UpdateChart, emit):
    change = a.model_dump(exclude_none=True)
    if a.symbol:
        change["symbol"] = market.clean_symbol(a.symbol)
        market.candles(change["symbol"], a.interval or "1d")
    for item in change.get("indicators", []):
        item["params"] = indicators.clean_params(item["name"], item["params"])
    emit({"type": "chart", "change": change})
    return {"ok": True}


def draw_on_chart(a: DrawOnChart, emit):
    made = study.shapes(a.symbol, a.interval, a.study, [d.model_dump() for d in a.drawings])
    extra = [{"name": i.name, "params": indicators.clean_params(i.name, i.params)} for i in a.add_indicators]
    emit({"type": "draw", "symbol": market.clean_symbol(a.symbol), "interval": a.interval, "shapes": made, "keep": a.keep_earlier, "indicators": extra})
    return {"drawn": len(made)}


def _save(a, kind, emit):
    body = a.model_dump(exclude={"name", "strategy_id"})
    saved = strategies.save(a.name, strategies.parse({"kind": kind, **body}), "ai", a.strategy_id)
    emit({"type": "refresh", "what": "strategies"})
    return {"strategy_id": saved["id"], "name": saved["name"], "needs_user_approval": saved["needs_approval"]}


def run_backtest(a: RunBacktest, emit):
    name, spec = strategies.runnable(a.strategy_id)
    r = backtest.run(spec, a.symbol, a.interval, cash=a.cash, start=a.start, end=a.end)
    emit({"type": "backtest", "strategy_id": a.strategy_id, "name": name, "result": r})
    keep = {k: r[k] for k in ("symbol", "interval", "bars", "cash", "costs", "summary", "parts", "warnings")}
    return {**keep, "instrument": r["instrument"], "last_trades": r["trades"][-10:]}


def list_accounts(a, emit):
    return {"accounts": [{**x, "recent_orders": paper.orders(x["id"], 15)} for x in paper.accounts()],
            "automations": automation.listing(), "step_plans": [{k: x[k] for k in ("symbol", "label", "plan", "active", "held", "done", "stop", "result", "message")} for x in plans.listing()[:10]]}


def search_news(a: SearchNews, emit):
    news.refresh_if_stale(wait=True)
    now = news.db.now()
    return [{"id": n["id"], "title": n["title"], "publisher": n["publisher"], "hours_ago": round((now - n["published"]) / 3600, 1),
             "symbols": n["symbols"], "summary": n["summary"][:220]}
            for n in news.search(a.query, a.kind, a.symbol and market.clean_symbol(a.symbol), a.hours, a.limit)]


def save_idea(a: SaveIdea, emit):
    saved = ideas.save(**a.model_dump())
    emit({"type": "refresh", "what": "ideas"})
    return {k: saved[k] for k in ("id", "symbol", "price", "stop", "target")}


def save_note(a: SaveNote, emit):
    saved = notes.save(**a.model_dump())
    emit({"type": "refresh", "what": "notes"})
    return saved


def _no_moomoo():
    raise TraderError(broker.status()["message"] or "Moomoo isn't connected. The user can switch it on in Settings.")


def list_notes(a, emit):
    return [{**{k: i[k] for k in ("symbol", "name", "view", "change")}, "reason": i["notes"][0]["reason"]} for i in notes.listing()["items"]]


def suggest_trade(a: SuggestTrade, emit):
    s = suggestions.save(**a.model_dump())
    emit({"type": "card", "card": {"suggestion": s["id"]}})
    entry = s["price"] or s["seen"]
    reward = abs(s["take_profit"] - entry) / abs(entry - s["stop_loss"]) if s["take_profit"] and s["stop_loss"] else None
    return {"status": "shown to the user as a card, not placed", "price_now": s["seen"], "entry": entry, "gain_at_target_per_1_risked": _num(reward)}


def propose_order(a: ProposeOrder, emit):
    t = broker.create(**a.model_dump(), source="ai")
    emit({"type": "card", "card": {"ticket": t["id"]}})
    emit({"type": "refresh", "what": "moomoo"})
    return {"status": "waiting for the user's approval, not sent", **{k: t[k] for k in ("id", "symbol", "side", "type", "qty", "price", "stop_loss", "env")}}


def propose_option(a: ProposeOption, emit):
    symbol = market.clean_symbol(a.contract)
    c = options.contract(symbol)
    t = broker.create(a.account_id, symbol, a.side, "limit", a.contracts, a.price, reason=a.reason, source="ai")
    emit({"type": "card", "card": {"ticket": t["id"]}})
    emit({"type": "refresh", "what": "moomoo"})
    return {"status": "waiting for the user's approval, not sent", "id": t["id"], "order": f"{a.side} {options.described(symbol, a.contracts)}", "price": t["price"], "env": t["env"],
            "total": t["price"] * t["qty"] * t["multiplier"], "currency": t["currency"], "bid": c["bid"], "ask": c["ask"]}


def start_moomoo_strategy(a: StartMoomooStrategy, emit):
    if any(x["id"] == a.account_id and x["real"] for x in broker.status()["accounts"]):
        raise TraderError("Only the user can start a strategy on a real account. They do that under Strategies, Run.")
    r = runs.start(a.strategy_id, a.account_id, a.symbol, a.interval, a.budget)
    emit({"type": "refresh", "what": "moomoo"})
    return {k: r[k] for k in ("id", "name", "symbol", "interval", "budget", "currency", "message")}


def stop_moomoo_strategy(a: StopMoomooStrategy, emit):
    stopped = runs.stop(a.run_id)
    emit({"type": "refresh", "what": "moomoo"})
    return {"stopped": stopped}


def create_alert(a: CreateAlert, emit):
    given = [k for k in ("price_above", "price_below", "day_move_percent", "rules", "news", "filings") if getattr(a, k) is not None]
    if len(given) != 1:
        raise TraderError("Give exactly one of price_above, price_below, day_move_percent, rules, news or filings.")
    if given[0] == "news":
        if (a.news == "words") != bool(a.news_words) and a.news != "about_symbol" or (a.news == "about_symbol") != bool(a.symbol):
            raise TraderError("news=words needs news_words, news=about_symbol needs a symbol, and news=major takes neither.")
        spec = {"kind": "news", "words": a.news_words}
    elif given[0] == "filings":
        spec = {"kind": "filing", "topics": a.filings}
    elif given[0] == "rules":
        spec = {"kind": "rules", "interval": a.interval, "rules": a.rules.model_dump()}
    elif given[0] == "day_move_percent":
        spec = {"kind": "move", "percent": a.day_move_percent}
    else:
        spec = {"kind": "price", "side": given[0].removeprefix("price_"), "value": getattr(a, given[0])}
    saved = alerts.save(spec, a.symbol)
    emit({"type": "refresh", "what": "alerts"})
    return {"alert_id": saved["id"], "tells_when": saved["text"]}


def delete_alert(a: DeleteAlert, emit):
    alerts.delete(a.alert_id)
    emit({"type": "refresh", "what": "alerts"})
    return {"ok": True}


def _changed(result, emit):
    emit({"type": "refresh", "what": "accounts"})
    return result


TOOLS = {
    "search_symbols": (SearchSymbols, lambda a, e: market.search(a.query)),
    "get_prices": (GetPrices, get_prices),
    "update_chart": (UpdateChart, update_chart),
    "study_chart": (StudyChart, lambda a, e: study.make(a.symbol, a.interval, a.bars)),
    "draw_on_chart": (DrawOnChart, draw_on_chart),
    "list_strategies": (ListStrategies, lambda a, e: strategies.all_strategies()),
    "save_rule_strategy": (SaveRuleStrategy, lambda a, e: _save(a, "rules", e)),
    "save_python_strategy": (SavePythonStrategy, lambda a, e: _save(a, "python", e)),
    "run_backtest": (RunBacktest, run_backtest),
    "list_simulation_accounts": (ListAccounts, list_accounts),
    "create_simulation_account": (CreateAccount, lambda a, e: _changed(paper.create_account(a.name, a.currency, a.cash), e)),
    "suggest_trade": (SuggestTrade, suggest_trade),
    "place_simulated_order": (PlaceOrder, lambda a, e: _changed(paper.place(
        a.account_id, a.symbol, a.side, a.type, a.qty, a.price, a.stop_loss, a.take_profit, source="ai"), e)),
    "set_simulated_protection": (SetProtection, lambda a, e: _changed(paper.protect(
        a.account_id, a.symbol, a.stop_loss, a.take_profit, source="ai"), e)),
    "close_simulated_position": (ClosePosition, lambda a, e: _changed(paper.close_position(a.account_id, a.symbol, "ai"), e)),
    "cancel_simulated_order": (CancelOrder, lambda a, e: _changed(paper.cancel(a.order_id), e)),
    "start_automation": (StartAutomation, lambda a, e: _changed(automation.start(
        a.strategy_id, a.account_id, a.symbol, a.interval), e)),
    "create_alert": (CreateAlert, create_alert),
    "list_alerts": (ListAlerts, lambda a, e: {"alerts": [{k: x[k] for k in ("id", "text", "active", "problem")} for x in alerts.listing()],
                                              "lately": [{k: x[k] for k in ("title", "text", "created")} for x in alerts.events(15)]}),
    "delete_alert": (DeleteAlert, delete_alert),
    "search_news": (SearchNews, search_news),
    "read_story": (ReadStory, lambda a, e: news.read(a.news_id)),
    "get_betting_odds": (GetOdds, lambda a, e: odds.markets(a.query)[:25]),
    "get_fund_moves": (GetFund, lambda a, e: filings.fund(next(k for k, v in filings.FUNDS.items() if v == a.fund))),
    "get_insider_trades": (GetInsiders, lambda a, e: filings.insiders(market.clean_symbol(a.symbol))),
    "save_idea": (SaveIdea, save_idea),
    "save_note": (SaveNote, save_note),
    "list_notes": (ListNotes, list_notes),
    "get_moomoo_accounts": (GetMoomoo, lambda a, e: [broker.account(x["id"]) for x in broker.status()["accounts"]] or _no_moomoo()),
    "get_journal": (GetJournal, lambda a, e: journal.brief(a.kind, a.days)),
    "check_my_history": (CheckMyHistory, lambda a, e: lessons.check(a.symbol, a.direction)),
    "get_suggested_portfolio": (GetPortfolio, lambda a, e: portfolio.brief()),
    "list_moomoo_strategies": (ListMoomooStrategies, lambda a, e: {"strategies": [{k: x[k] for k in ("id", "name", "symbol", "interval", "label", "budget", "currency", "active", "held", "result", "message")}
                                                                                  for x in runs.listing()[:30]], "today_in_ringgit": runs.day()}),
    "start_moomoo_strategy": (StartMoomooStrategy, start_moomoo_strategy),
    "stop_moomoo_strategy": (StopMoomooStrategy, stop_moomoo_strategy),
    "propose_moomoo_order": (ProposeOrder, propose_order),
    "get_options": (GetOptions, lambda a, e: options.brief(a.symbol, a.expiry, a.kind, a.strikes)),
    "propose_option_order": (ProposeOption, propose_option),
    "get_company": (GetCompany, lambda a, e: company.summary(a.symbol)),
    "list_ideas": (ListIdeas, lambda a, e: ideas.listing()),
    "get_market_brief": (GetMarketBrief, lambda a, e: brain.brief()),
    "list_brain_tables": (ListBrainTables, lambda a, e: brain.tables()),
    "ask_brain": (AskBrain, lambda a, e: brain.ask(a.sql, a.limit)),
    "stop_automation": (StopAutomation, lambda a, e: _changed({"stopped": automation.stop(a.automation_id)}, e)),
}


BRAIN = {"get_market_brief", "list_brain_tables", "ask_brain"}


def definitions() -> list[dict]:
    hidden = set() if brain.ready() else BRAIN  # tools that can't work would only cost tokens
    if not lessons.any_trades():
        hidden = hidden | {"check_my_history", "get_journal"}
    return [{"name": n, "description": m.__doc__, "schema": m.model_json_schema()} for n, (m, _) in TOOLS.items() if n not in hidden]


def call(name: str, args: dict, emit) -> tuple[object, bool]:
    """Runs a tool. Returns its result and whether it failed; failures go back to the AI to fix."""
    if name not in TOOLS:
        return {"error": f"There is no tool called {name}."}, True
    model, fn = TOOLS[name]
    try:
        return fn(model.model_validate(args), emit), False
    except ValidationError as e:
        return {"error": f"Invalid input. {strategies.explain(e)}"}, True
    except TraderError as e:
        return {"error": str(e)}, True
