"""Technical indicators. Every value at bar i uses only bars up to and including i."""
import numpy as np
import pandas as pd

from .errors import TraderError


def _src(df, source):
    if source == "hl2":
        return (df["high"] + df["low"]) / 2
    return df[source]


def _wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def sma(df, length=20, source="close"):
    return {"value": _src(df, source).rolling(length).mean()}


def ema(df, length=20, source="close"):
    return {"value": _src(df, source).ewm(span=length, adjust=False, min_periods=length).mean()}


def rsi(df, length=14, source="close"):
    d = _src(df, source).diff()
    up, down = _wilder(d.clip(lower=0), length), _wilder(-d.clip(upper=0), length)
    total = up + down
    return {"value": (100 * up / total.where(total > 0)).where((total > 0) | total.isna(), 50.0)}


def macd(df, fast=12, slow=26, signal=9, source="close"):
    s = _src(df, source)
    line = (s.ewm(span=fast, adjust=False).mean() - s.ewm(span=slow, adjust=False).mean())
    line = line.where(np.arange(len(s)) >= slow - 1)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return {"macd": line, "signal": sig, "histogram": line - sig}


def bbands(df, length=20, width=2.0, source="close"):
    s = _src(df, source)
    mid, sd = s.rolling(length).mean(), s.rolling(length).std(ddof=0)
    return {"middle": mid, "upper": mid + width * sd, "lower": mid - width * sd}


def _true_range(df):
    prev = df["close"].shift()
    return pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)


def atr(df, length=14):
    return {"value": _wilder(_true_range(df), length)}


def stoch(df, length=14, smooth=3):
    low, high = df["low"].rolling(length).min(), df["high"].rolling(length).max()
    span = high - low
    k = (100 * (df["close"] - low) / span.where(span > 0)).where((span > 0) | span.isna(), 50.0)
    return {"k": k, "d": k.rolling(smooth).mean()}


def adx(df, length=14):
    up, down = df["high"].diff(), -df["low"].diff()
    tr = _wilder(_true_range(df), length)
    tr = tr.where(tr > 0)
    plus = 100 * _wilder(up.where((up > down) & (up > 0), 0.0), length) / tr
    minus = 100 * _wilder(down.where((down > up) & (down > 0), 0.0), length) / tr
    total = plus + minus
    dx = 100 * (plus - minus).abs() / total.where(total > 0)
    return {"value": _wilder(dx.fillna(0).where(tr.notna()), length), "plus": plus, "minus": minus}


def vwap(df):
    """Resets each day, so it only means something on intraday bars."""
    day = pd.Series(df.index.normalize(), index=df.index)
    typical = (df["high"] + df["low"] + df["close"]) / 3
    volume = df["volume"].groupby(day).cumsum()
    return {"value": (typical * df["volume"]).groupby(day).cumsum() / volume.where(volume > 0)}


def highest(df, length=20):
    """Highest high of the previous `length` bars, not counting this one, so price can break above it."""
    return {"value": df["high"].rolling(length).max().shift()}


def lowest(df, length=20):
    return {"value": df["low"].rolling(length).min().shift()}


def change(df, length=10, source="close"):
    return {"value": _src(df, source).pct_change(length) * 100}


# name: (function, label, defaults, outputs, drawn over price?)
CATALOG = {
    "sma": (sma, "Simple moving average", {"length": 20, "source": "close"}, ["value"], True),
    "ema": (ema, "Exponential moving average", {"length": 20, "source": "close"}, ["value"], True),
    "bbands": (bbands, "Bollinger Bands", {"length": 20, "width": 2.0, "source": "close"},
               ["middle", "upper", "lower"], True),
    "vwap": (vwap, "VWAP (daily reset)", {}, ["value"], True),
    "highest": (highest, "Highest high, previous bars", {"length": 20}, ["value"], True),
    "lowest": (lowest, "Lowest low, previous bars", {"length": 20}, ["value"], True),
    "rsi": (rsi, "RSI", {"length": 14, "source": "close"}, ["value"], False),
    "macd": (macd, "MACD", {"fast": 12, "slow": 26, "signal": 9, "source": "close"},
             ["macd", "signal", "histogram"], False),
    "stoch": (stoch, "Stochastic", {"length": 14, "smooth": 3}, ["k", "d"], False),
    "adx": (adx, "ADX trend strength", {"length": 14}, ["value", "plus", "minus"], False),
    "atr": (atr, "ATR", {"length": 14}, ["value"], False),
    "change": (change, "Percent change", {"length": 10, "source": "close"}, ["value"], False),
}
SOURCES = ("open", "high", "low", "close", "hl2", "volume")


def clean_params(name: str, params: dict | None) -> dict:
    if name not in CATALOG:
        raise TraderError(f"Unknown indicator {name}. Available: {', '.join(CATALOG)}.")
    defaults, out = CATALOG[name][2], {}
    unknown = set(params or {}) - set(defaults)
    if unknown:
        raise TraderError(f"{name} has no setting called {', '.join(sorted(unknown))}. It takes: {', '.join(defaults) or 'none'}.")
    for key, default in defaults.items():
        value = (params or {}).get(key, default)
        if key == "source":
            if value not in SOURCES:
                raise TraderError(f"Source must be one of {', '.join(SOURCES)}.")
        else:
            try:
                value = float(value) if isinstance(default, float) else int(value)
            except (TypeError, ValueError) as e:
                raise TraderError(f"{name} {key} must be a number.") from e
            if not 0 < value <= 1000:
                raise TraderError(f"{name} {key} must be between 1 and 1000.")
        out[key] = value
    return out


def compute(df: pd.DataFrame, name: str, params: dict | None = None) -> dict[str, pd.Series]:
    settings = clean_params(name, params)
    return CATALOG[name][0](df, **settings)


def catalog() -> list[dict]:
    return [{"name": n, "label": c[1], "params": c[2], "outputs": c[3], "overlay": c[4]} for n, c in CATALOG.items()]
