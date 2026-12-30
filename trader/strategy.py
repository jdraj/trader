"""What a strategy is, and how it becomes entry and exit signals."""
import re
from typing import Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import company, indicators, market
from .errors import TraderError


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Operand(Strict):
    """A price field, a fixed number, an indicator output, or a company figure."""
    kind: Literal["price", "number", "indicator", "company"]
    field: Literal["open", "high", "low", "close", "volume"] | None = Field(None, description="For kind=price")
    value: float | None = Field(None, description="For kind=number")
    name: str | None = Field(None, description="For kind=indicator: " + ", ".join(indicators.CATALOG)
                             + ". For kind=company, US S&P 500 companies only: " + ", ".join(company.RATIOS))
    params: dict[str, int | float | str] = Field(default_factory=dict, description="Indicator settings, e.g. {\"length\": 14}")
    output: str | None = Field(None, description="Indicator output when it has several, e.g. signal, upper, k")
    bars_ago: int = Field(0, ge=0, le=500)

    @model_validator(mode="after")
    def check(self):
        if self.kind == "price" and not self.field:
            raise ValueError("a price needs a field such as close")
        if self.kind == "number" and self.value is None:
            raise ValueError("a number needs a value")
        if self.kind == "company" and self.name not in company.RATIOS:
            raise ValueError(f"company figures are {', '.join(company.RATIOS)}")
        if self.kind == "indicator":
            try:
                self.params = indicators.clean_params(self.name or "", self.params)
            except TraderError as e:
                raise ValueError(str(e)) from e
            outputs = indicators.CATALOG[self.name][3]
            self.output = self.output or outputs[0]
            if self.output not in outputs:
                raise ValueError(f"{self.name} outputs are {', '.join(outputs)}")
        return self

    def series(self, df: pd.DataFrame) -> pd.Series:
        if self.kind == "number":
            return pd.Series(float(self.value), index=df.index)
        if self.kind == "company":
            s = df[company.PREFIX + self.name]
        else:
            s = df[self.field] if self.kind == "price" else indicators.compute(df, self.name, self.params)[self.output]
        return s.shift(self.bars_ago) if self.bars_ago else s


class Condition(Strict):
    left: Operand
    op: Literal["above", "below", "crosses_above", "crosses_below"]
    right: Operand

    def test(self, df: pd.DataFrame) -> pd.Series:
        a, b = self.left.series(df), self.right.series(df)
        if self.op == "above":
            return a > b
        if self.op == "below":
            return a < b
        before_a, before_b = a.shift(), b.shift()
        if self.op == "crosses_above":
            return (a > b) & (before_a <= before_b)
        return (a < b) & (before_a >= before_b)


class Group(Strict):
    match: Literal["all", "any"] = "all"
    conditions: list[Condition] = Field(default_factory=list, max_length=20)

    def test(self, df: pd.DataFrame) -> pd.Series:
        if not self.conditions:
            return pd.Series(False, index=df.index)
        table = pd.concat([c.test(df) for c in self.conditions], axis=1)
        return table.all(axis=1) if self.match == "all" else table.any(axis=1)


class Stop(Strict):
    type: Literal["percent", "atr"]
    value: float = Field(gt=0, le=100, description="Percent from entry, or multiples of ATR(14)")


class Target(Strict):
    type: Literal["percent", "atr", "risk_multiple"]
    value: float = Field(gt=0, le=1000, description="Percent, ATR multiples, or multiples of the stop distance")


class Sizing(Strict):
    type: Literal["equity_percent", "risk_percent"] = "equity_percent"
    value: float = Field(100, gt=0, le=100, description="Percent of equity to invest, or to lose if the stop is hit")


class Strategy(Strict):
    kind: Literal["rules", "python"] = "rules"
    direction: Literal["long", "short"] = "long"
    entry: Group = Field(default_factory=Group)
    exit: Group = Field(default_factory=Group)
    code: str = Field("", max_length=50_000)
    stop: Stop | None = None
    target: Target | None = None
    sizing: Sizing = Field(default_factory=Sizing)

    @model_validator(mode="after")
    def check(self):
        if self.kind == "rules" and not self.entry.conditions:
            raise ValueError("add at least one entry condition")
        if self.kind == "python" and "def signals" not in self.code:
            raise ValueError("the code must define signals(df, ta)")
        if self.kind == "rules" and not (self.exit.conditions or self.stop or self.target):
            raise ValueError("add an exit condition, a stop loss or a take profit, or positions would never close")
        if self.sizing.type == "risk_percent" and not self.stop:
            raise ValueError("sizing by risk needs a stop loss")
        if self.target and self.target.type == "risk_multiple" and not self.stop:
            raise ValueError("a risk-multiple target needs a stop loss")
        return self


def with_company(strategy: Strategy, df: pd.DataFrame, symbol: str, interval: str) -> pd.DataFrame:
    """Adds the company figures a strategy uses, if any, so that signals() can read them."""
    if strategy.kind == "python":
        fields = [f for f in company.RATIOS if company.PREFIX + f in strategy.code]
    else:
        fields = _company_fields(strategy.entry, strategy.exit)
    return company.attach(df, symbol, interval, fields) if fields else df


def _company_fields(*groups: Group) -> list[str]:
    return sorted({o.name for g in groups for c in g.conditions for o in (c.left, c.right) if o.kind == "company"})


def with_group(group: Group, df: pd.DataFrame, symbol: str, interval: str) -> pd.DataFrame:
    """The same for a single group of rules."""
    fields = _company_fields(group)
    return company.attach(df, symbol, interval, fields) if fields else df


def signals(strategy: Strategy, df: pd.DataFrame) -> tuple[pd.Series, pd.Series, list[str]]:
    """Entry flags, exit flags and warnings, one flag per bar."""
    if strategy.kind == "rules":
        return strategy.entry.test(df), strategy.exit.test(df), []
    from .pyrunner import run_code
    return run_code(strategy.code, df)


def distances(strategy: Strategy, price: float, atr: float) -> tuple[float | None, float | None]:
    """Stop and target distance from the entry price. ATR is the one known when the signal fired."""
    def size(rule):
        return price * rule.value / 100 if rule.type == "percent" else rule.value * atr
    stop = size(strategy.stop) if strategy.stop else None
    if not strategy.target:
        return stop, None
    return stop, strategy.target.value * stop if strategy.target.type == "risk_multiple" else size(strategy.target)


def quantity(strategy: Strategy, equity: float, price: float, stop_distance: float | None, lot: float,
             costs: "Costs", least: float = 0.0) -> float:
    """Units to trade: never more than the account can pay for, rounded down to whole lots, or to a part of a US share in simulation."""
    if equity <= 0 or price <= 0:
        return 0.0
    if strategy.sizing.type == "risk_percent" and stop_distance:
        wanted = equity * strategy.sizing.value / 100 / stop_distance
    else:
        wanted = equity * strategy.sizing.value / 100 / price
    return market.round_down(min(wanted, costs.affordable(equity, price)), price, lot, least)


SMALL_FEE = 0.99  # percent. For less than one share, Moomoo Malaysia charges this instead of its fee per order when it is lower


class Costs(Strict):
    """Trading costs. Slippage is the price moving against you between decision and fill."""
    per_order: float = Field(0.99, ge=0)
    percent: float = Field(0.03, ge=0, le=10)
    per_unit: float = Field(0, ge=0)
    slippage_bps: float = Field(5, ge=0, le=1000)

    def fee(self, qty: float, price: float) -> float:
        value = abs(qty) * price
        flat = self.per_order if abs(qty) >= 1 else min(self.per_order, value * SMALL_FEE / 100)
        return flat + value * self.percent / 100 + abs(qty) * self.per_unit

    def affordable(self, cash: float, price: float) -> float:
        """The most that can be bought at this price, fees included."""
        most = (cash - self.per_order) / (price * (1 + self.percent / 100) + self.per_unit)
        if most < 1:
            most = max(most, min(0.9999, cash / (price * (1 + (self.percent + SMALL_FEE) / 100) + self.per_unit)))
        return max(0.0, most)

    def slip(self, price: float, buying: bool) -> float:
        return price * (1 + (1 if buying else -1) * self.slippage_bps / 10_000)


COST_PRESETS = {
    "USD": Costs(),
    # Commission, platform fee, clearing fee and stamp duty.
    "MYR": Costs(per_order=3, percent=0.16, per_unit=0, slippage_bps=10),
}


# Share fees don't apply to these. Rough figures: an exchange's trading fee, and a currency spread.
KIND_COSTS = {
    "crypto": Costs(per_order=0, percent=0.1, per_unit=0, slippage_bps=5),
    "forex": Costs(per_order=0, percent=0, per_unit=0, slippage_bps=2),
}


def default_costs(currency: str) -> Costs:
    return COST_PRESETS.get(currency, Costs(per_order=1, percent=0.1, per_unit=0, slippage_bps=10))


def costs_for(symbol: str, stock_costs: Costs) -> Costs:
    """An account's or a currency's costs are for shares; crypto (BTC-USD) and forex (MYR=X) have their own."""
    kind = "forex" if symbol.endswith("=X") else "crypto" if re.search(r"-[A-Z]{3,4}$", symbol) else None
    return KIND_COSTS.get(kind, stock_costs)
