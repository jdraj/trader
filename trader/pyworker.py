"""Child process for pyrunner: python -m trader.pyworker <input> <output>"""
import json
import os
import pickle
import sys
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

from . import indicators


def lock_down():
    """Strategy code only needs numbers in and signals out, so everything that could reach the app, the
    internet or other programs is refused. A second line of defence behind the user reading the code."""
    sys.dont_write_bytecode = True
    blocked = ("socket.", "subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.startfile", "os.remove",
               "os.rename", "os.rmdir", "os.chmod", "os.putenv", "shutil.", "sqlite3.", "ctypes.", "winreg.", "webbrowser.", "urllib.", "pty.")

    def check(event, args):
        writing = event == "open" and (args[1] and any(m in str(args[1]) for m in "wax+")
                                       or isinstance(args[2], int) and args[2] & (os.O_WRONLY | os.O_RDWR))
        if (writing and args[0] != TARGET) or event.startswith(blocked):
            raise PermissionError("Strategy code can't use files, the internet or other programs")
    sys.addaudithook(check)


TARGET = ""


class Ta:
    """Indicator helpers for strategy code: ta.rsi(df, 14), ta.macd(df)["signal"]."""

    def __getattr__(self, name):
        if name not in indicators.CATALOG:
            raise AttributeError(f"ta has no indicator called {name}. Available: {', '.join(indicators.CATALOG)}")
        fn = indicators.CATALOG[name][0]

        def call(df, *args, **kwargs):
            out = fn(df, *args, **kwargs)
            return out["value"] if list(out) == ["value"] else out
        return call

    @staticmethod
    def crosses_above(a, b):
        b = b if isinstance(b, pd.Series) else pd.Series(b, index=a.index)
        return (a > b) & (a.shift() <= b.shift())

    @staticmethod
    def crosses_below(a, b):
        b = b if isinstance(b, pd.Series) else pd.Series(b, index=a.index)
        return (a < b) & (a.shift() >= b.shift())


def flags(value, df, label):
    if isinstance(value, pd.Series):
        value = value.reindex(df.index)
    s = pd.Series(value, index=df.index) if not np.isscalar(value) else pd.Series(bool(value), index=df.index)
    if len(s) != len(df):
        raise ValueError(f"{label} must have one value per bar")
    return s.astype("boolean").fillna(False).astype(bool).to_numpy()


def evaluate(fn, df):
    result = fn(df.copy(), Ta())
    if not isinstance(result, tuple) or len(result) != 2:
        raise ValueError("signals(df, ta) must return two things: entry, exit")
    return flags(result[0], df, "entry"), flags(result[1], df, "exit")


def main(source: str, target: str):
    global TARGET
    TARGET = target
    try:
        job = pickle.loads(Path(source).read_bytes())
        lock_down()
        df, scope = job["df"], {"pd": pd, "np": np, "__name__": "strategy"}
        exec(compile(job["code"], "strategy.py", "exec"), scope)
        entry, exit_ = evaluate(scope["signals"], df)
        warnings = []
        # A signal that changes when later bars are hidden was using the future.
        for part in (0.5, 0.7, 0.9):
            cut = int(len(df) * part)
            if cut < 50:
                continue
            a, b = evaluate(scope["signals"], df.iloc[:cut])
            if (a != entry[:cut]).any() or (b != exit_[:cut]).any():
                warnings.append("This code uses future prices: its past signals change when later bars are hidden. "
                                "The results can't be trusted. Look for shift(-1), centred windows, or whole-history "
                                "averages, maximums or minimums.")
                break
        out = {"entry": entry.tolist(), "exit": exit_.tolist(), "warnings": warnings}
    except BaseException as e:
        line = next((f.lineno for f in reversed(traceback.extract_tb(e.__traceback__)) if f.filename == "strategy.py"),
                    getattr(e, "lineno", None))
        out = {"error": f"Strategy code error{f' on line {line}' if line else ''}: {type(e).__name__}: {e}"}
    with open(target, "w", encoding="utf-8") as f:
        json.dump(out, f)


if __name__ == "__main__":
    main(*sys.argv[1:3])
