"""Backtester.

Rules that keep results honest:
- A signal is known at the bar's close, so the trade happens at the next bar's open.
- Stops and targets are checked inside each bar. If one bar touches both, the stop counts.
- If price jumps past a stop, the fill is the opening price, not the stop price.
- Fees and slippage apply to every fill. No borrowing: a position never exceeds equity.
"""
import math

import numpy as np
import pandas as pd

from . import company, indicators, market
from .errors import TraderError
from .strategy import Costs, Strategy, distances, quantity, signals, with_company

MIN_BARS = 60


def simulate(df: pd.DataFrame, entry, exit_, strategy: Strategy, cash: float, costs: Costs, lot: float, least: float = 0.0):
    """Returns the equity at each bar's close and the list of trades."""
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    entry, exit_ = np.asarray(entry, bool), np.asarray(exit_, bool)
    atr = indicators.atr(df)["value"].to_numpy()
    sign = 1 if strategy.direction == "long" else -1
    needs_atr = any(r and r.type == "atr" for r in (strategy.stop, strategy.target))
    equity, trades, pos = np.empty(len(df)), [], None

    def close(i, price, reason, slip=True):
        nonlocal cash, pos
        if slip:
            price = costs.slip(price, buying=sign < 0)
        fee = costs.fee(pos["qty"], price)
        gross = sign * pos["qty"] * (price - pos["price"])
        cash += gross - fee
        pnl = gross - fee - pos["fee"]
        trades.append({"entry_bar": pos["bar"], "exit_bar": i, "direction": strategy.direction, "qty": pos["qty"],
                       "entry_price": pos["price"], "exit_price": price, "fees": fee + pos["fee"], "pnl": pnl,
                       "return_percent": 100 * pnl / (pos["qty"] * pos["price"]), "reason": reason})
        pos = None

    # `cash` holds realised equity; an open position only adds its unrealised profit.
    for i in range(len(df)):
        if i:
            if pos and exit_[i - 1]:
                close(i, o[i], "exit signal")
            elif not pos and entry[i - 1] and not exit_[i - 1] and not (needs_atr and math.isnan(atr[i - 1])):
                price = costs.slip(o[i], buying=sign > 0)
                stop, target = distances(strategy, price, atr[i - 1])
                qty = quantity(strategy, cash, price, stop, lot, costs, least)
                if qty > 0:
                    fee = costs.fee(qty, price)
                    cash -= fee
                    pos = {"bar": i, "price": price, "qty": qty, "fee": fee,
                           "stop": price - sign * stop if stop else None,
                           "target": price + sign * target if target else None}
        if pos:
            worst, best = (l[i], h[i]) if sign > 0 else (h[i], l[i])
            if pos["stop"] is not None and sign * (worst - pos["stop"]) <= 0:
                gapped = sign * (o[i] - pos["stop"]) < 0
                close(i, o[i] if gapped else pos["stop"], "stop loss")
            elif pos["target"] is not None and sign * (best - pos["target"]) >= 0:
                gapped = sign * (o[i] - pos["target"]) > 0
                close(i, o[i] if gapped else pos["target"], "take profit", slip=False)
        if pos and i == len(df) - 1:
            close(i, c[i], "end of test")
        equity[i] = cash + (sign * pos["qty"] * (c[i] - pos["price"]) if pos else 0)
    return equity, trades


def metrics(equity: np.ndarray, index: pd.DatetimeIndex, trades: list[dict], start_equity: float) -> dict:
    curve = np.concatenate([[start_equity], equity])
    peak = np.maximum.accumulate(curve)
    years = max((index[-1] - index[0]).total_seconds() / (365.25 * 86400), 1e-9)
    total = curve[-1] / start_equity - 1
    daily = pd.Series(equity, index=index).groupby(index.normalize()).last()
    returns = daily.pct_change().dropna()
    # Trading days a year, measured from the data: about 252 for stocks, 365 for crypto.
    per_year = min(len(daily) / years, 366) if years > 0.1 else 252
    spread = returns.std()
    downside = math.sqrt((returns.clip(upper=0) ** 2).mean()) if len(returns) else 0
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] <= 0]
    held = sum(t["exit_bar"] - t["entry_bar"] + 1 for t in trades)
    return {
        "final_equity": curve[-1],
        "total_return": 100 * total,
        "annual_return": 100 * ((1 + total) ** (1 / years) - 1) if years >= 1 and total > -1 else None,
        "max_drawdown": 100 * float((1 - curve / peak).max()),
        "sharpe": float(returns.mean() / spread * math.sqrt(per_year)) if len(returns) > 20 and spread > 1e-12 else None,
        "sortino": float(returns.mean() / downside * math.sqrt(per_year)) if len(returns) > 20 and downside > 1e-12 else None,
        "trades": len(trades),
        "win_rate": 100 * len(wins) / len(trades) if trades else None,
        "profit_factor": sum(wins) / -sum(losses) if losses and sum(losses) < 0 else None,
        "average_win": sum(wins) / len(wins) if wins else None,
        "average_loss": sum(losses) / len(losses) if losses else None,
        "average_trade": sum(t["pnl"] for t in trades) / len(trades) if trades else None,
        "fees": sum(t["fees"] for t in trades),
        "time_in_market": min(100.0, 100 * held / len(index)),
    }


def run(strategy: Strategy, symbol: str, interval: str, cash: float = 10_000, costs: Costs | None = None,
        start: str | None = None, end: str | None = None, holdout_percent: float = 30) -> dict:
    if not (math.isfinite(cash) and cash > 0):
        raise TraderError("Starting cash must be more than zero.")
    if not 0 <= holdout_percent <= 80:
        raise TraderError("The unseen period must be between 0% and 80%.")
    frame, info = market.candles(symbol, interval)
    from .strategy import costs_for, default_costs
    costs = costs or costs_for(info.symbol, default_costs(info.currency))
    full = with_company(strategy, market.closed_bars(frame, interval), info.symbol, interval)
    first = company.first_day(full)
    # Signals see all history, so indicators are warmed up before the chosen start date.
    entry, exit_, warnings = signals(strategy, full)
    df = market.slice_period(full, start, end)
    if first is not None and len(df) and df.index[0] < first:
        # Years without figures would only add idle time next to buying and holding.
        df = df[df.index >= first]
        warnings.append(f"Tested from {first:%d %B %Y}, because the company figures these rules use start then.")
    if len(df) < MIN_BARS:
        raise TraderError(f"Only {len(df)} bars in that period. Choose a longer period or a smaller bar size.")
    equity, trades = simulate(df, entry.reindex(df.index), exit_.reindex(df.index), strategy, cash, costs, *info.sizes(strategy.direction == "long"))

    hold = df["close"].to_numpy() / df["open"].iloc[0] * cash
    split = int(len(df) * (1 - holdout_percent / 100)) if holdout_percent else len(df)
    parts = {}
    if holdout_percent and split > 30 and len(df) - split > 10:
        for name, a, b in (("tuning", 0, split), ("unseen", split, len(df))):
            begin = cash if a == 0 else float(equity[a - 1])
            part = metrics(equity[a:b], df.index[a:b], [t for t in trades if a <= t["exit_bar"] < b], begin)
            part["buy_hold_return"] = 100 * (hold[b - 1] / (cash if a == 0 else hold[a - 1]) - 1)
            parts[name] = part
    summary = metrics(equity, df.index, trades, cash)
    summary["buy_hold_return"] = 100 * (hold[-1] / cash - 1)
    summary["buy_hold_drawdown"] = 100 * float((1 - hold / np.maximum.accumulate(hold)).max())

    if not trades:
        warnings.append("No trades. The entry conditions were never met, or the starting cash is too small for one order.")
    elif len(trades) < 30:
        warnings.append(f"Only {len(trades)} trades. That's too few to tell skill from luck; 30 or more is a better test.")
    if parts and parts["tuning"]["total_return"] > 0 > parts["unseen"]["total_return"]:
        warnings.append("It made money in the earlier period but lost money in the unseen one. That often means the "
                        "rules were fitted to the past.")
    if strategy.direction == "short":
        warnings.append("Stock borrowing costs for short positions are not included.")

    curve = pd.Series(equity, index=df.index)
    month_end = curve.groupby(df.index.strftime("%Y-%m")).last()
    monthly = 100 * (month_end / month_end.shift(fill_value=cash) - 1)
    drawdown = -100 * (1 - equity / np.maximum.accumulate(np.maximum(equity, cash)))
    times = market.chart_times(df.index).tolist()
    for t in trades:
        t["entry_time"], t["exit_time"] = times[t["entry_bar"]], times[t["exit_bar"]]
    step = max(1, math.ceil(len(df) / 1500))
    keep = sorted({*range(0, len(df), step), len(df) - 1})
    return {
        "symbol": info.symbol, "interval": interval, "instrument": info.as_dict(), "cash": cash,
        "costs": costs.model_dump(), "bars": len(df), "start_time": times[0], "end_time": times[-1],
        "split_time": times[split] if parts else None, "summary": summary, "parts": parts,
        "equity": [{"time": times[i], "value": round(float(equity[i]), 2)} for i in keep],
        "buy_hold": [{"time": times[i], "value": round(float(hold[i]), 2)} for i in keep],
        "drawdown": [{"time": times[i], "value": round(float(drawdown[i]), 3)} for i in keep],
        "monthly": [{"month": m, "value": round(float(v), 2)} for m, v in monthly.items()],
        "trades": trades, "warnings": warnings,
    }
