"""What the AI can do. Each tool's input is checked against its model before it runs."""
from typing import Literal

from pydantic import Field, ValidationError

from .. import automation, backtest, indicators, market, paper, strategies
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
    """Change what the user's chart shows. Fields left out stay as they are; lists replace what was there."""
    symbol: str | None = None
    interval: Interval | None = None
    indicators: list[IndicatorRequest] | None = Field(None, max_length=8)
    lines: list["ChartLine"] | None = Field(None, max_length=12, description="Horizontal price levels to draw")


class ChartLine(Strict):
    price: float
    label: str = Field(max_length=40)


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
    volume, indexed by time. ta offers the indicators, e.g. ta.rsi(df, 14), ta.macd(df)["signal"], ta.crosses_above(a, b).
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
    """List the simulation accounts with balances, positions, recent orders and running automations."""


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
    qty: float = Field(gt=0)
    price: float | None = Field(None, description="For limit and stop orders")
    stop_loss: float | None = Field(None, description="Price that closes the position at a loss")
    take_profit: float | None = Field(None, description="Price that closes the position at a profit")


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


UpdateChart.model_rebuild()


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
            "automations": automation.listing()}


def _changed(result, emit):
    emit({"type": "refresh", "what": "accounts"})
    return result


TOOLS = {
    "search_symbols": (SearchSymbols, lambda a, e: market.search(a.query)),
    "get_prices": (GetPrices, get_prices),
    "update_chart": (UpdateChart, update_chart),
    "list_strategies": (ListStrategies, lambda a, e: strategies.all_strategies()),
    "save_rule_strategy": (SaveRuleStrategy, lambda a, e: _save(a, "rules", e)),
    "save_python_strategy": (SavePythonStrategy, lambda a, e: _save(a, "python", e)),
    "run_backtest": (RunBacktest, run_backtest),
    "list_simulation_accounts": (ListAccounts, list_accounts),
    "create_simulation_account": (CreateAccount, lambda a, e: _changed(paper.create_account(a.name, a.currency, a.cash), e)),
    "place_simulated_order": (PlaceOrder, lambda a, e: _changed(paper.place(
        a.account_id, a.symbol, a.side, a.type, a.qty, a.price, a.stop_loss, a.take_profit, source="ai"), e)),
    "set_simulated_protection": (SetProtection, lambda a, e: _changed(paper.protect(
        a.account_id, a.symbol, a.stop_loss, a.take_profit, source="ai"), e)),
    "close_simulated_position": (ClosePosition, lambda a, e: _changed(paper.close_position(a.account_id, a.symbol, "ai"), e)),
    "cancel_simulated_order": (CancelOrder, lambda a, e: _changed(paper.cancel(a.order_id), e)),
    "start_automation": (StartAutomation, lambda a, e: _changed(automation.start(
        a.strategy_id, a.account_id, a.symbol, a.interval), e)),
    "stop_automation": (StopAutomation, lambda a, e: _changed({"stopped": automation.stop(a.automation_id)}, e)),
}


def definitions() -> list[dict]:
    return [{"name": n, "description": m.__doc__, "schema": m.model_json_schema()} for n, (m, _) in TOOLS.items()]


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
