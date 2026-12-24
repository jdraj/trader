"""Runs Python strategies in a separate process with a time limit and without the app's environment.

This contains mistakes such as endless loops and crashes. It is not a security sandbox: the code
runs as you, so the app only runs code you have approved.
"""
import json
import os
import pickle
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from .errors import TraderError

TIMEOUT = 45
ROOT = Path(__file__).resolve().parent.parent


def run_code(code: str, df: pd.DataFrame) -> tuple[pd.Series, pd.Series, list[str]]:
    keep = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG") if k in os.environ}
    with tempfile.TemporaryDirectory() as folder:
        data, out = Path(folder, "in.pkl"), Path(folder, "out.json")
        data.write_bytes(pickle.dumps({"code": code, "df": df}))
        try:
            done = subprocess.run([sys.executable, "-m", "trader.pyworker", str(data), str(out)], cwd=ROOT,
                                  env={**keep, "PYTHONIOENCODING": "utf-8"}, capture_output=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired as e:
            raise TraderError(f"The strategy code ran for more than {TIMEOUT} seconds and was stopped.") from e
        if not out.exists():
            tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no output"]
            raise TraderError(f"The strategy code crashed: {tail[0]}")
        result = json.loads(out.read_text("utf-8"))
    if "error" in result:
        raise TraderError(result["error"])
    return (pd.Series(result["entry"], index=df.index, dtype=bool),
            pd.Series(result["exit"], index=df.index, dtype=bool), result["warnings"])
