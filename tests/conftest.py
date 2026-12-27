import keyring
import numpy as np
import pandas as pd
import pytest
from keyring.backends.fail import Keyring as NoKeyring

from trader import company, db, guard, market


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    keyring.set_keyring(NoKeyring())
    monkeypatch.setattr(company, "next_report", lambda symbol: None)
    market._cache.clear()
    guard._past.clear()
    guard._next = 0.0


def bars(rows, start="2024-01-01", freq="D", tz="UTC"):
    """rows of (open, high, low, close)"""
    a = np.array(rows, dtype=float)
    return pd.DataFrame({"open": a[:, 0], "high": a[:, 1], "low": a[:, 2], "close": a[:, 3], "volume": 1000.0},
                        index=pd.date_range(start, periods=len(a), freq=freq, tz=tz))


class FakeMarket:
    """One-minute prices and a clock that tests move by hand."""

    def __init__(self, monkeypatch, currency="USD", kind="stock"):
        self.t0 = pd.Timestamp("2024-03-04 15:00", tz="UTC").timestamp()
        self.now, self.rows = self.t0 + 30, [(100, 100, 100, 100)]
        self.currency, self.kind = currency, kind
        monkeypatch.setattr(db, "now", lambda: self.now)
        monkeypatch.setattr(market, "candles", self.candles)

    def candles(self, symbol, interval):
        frame = bars(self.rows, pd.Timestamp(self.t0, unit="s", tz="UTC"), "min")
        return frame, market.Instrument(symbol, symbol, self.currency, "UTC", self.kind, "Test", "")

    def bar(self, *ohlc):
        self.rows.append(ohlc)
        self.now += 60

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def fake_market(monkeypatch):
    return FakeMarket(monkeypatch)
