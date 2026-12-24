"""Starts Trader and opens it in your browser. Creates its own Python environment on first run."""
import hashlib
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PORT = int(os.environ.get("TRADER_PORT", "8787"))


def prepare():
    if sys.version_info < (3, 11):
        sys.exit("Trader needs Python 3.11 or newer. Get it from https://www.python.org/downloads/")
    if not PYTHON.exists():
        print("First run: setting things up. This takes a few minutes.")
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
    wanted = hashlib.sha256((ROOT / "requirements.txt").read_bytes()).hexdigest()
    stamp = VENV / "installed.txt"
    if not stamp.exists() or stamp.read_text() != wanted:
        subprocess.check_call([str(PYTHON), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                               "-r", str(ROOT / "requirements.txt")])
        stamp.write_text(wanted)


def serve():
    import uvicorn
    url = f"http://127.0.0.1:{PORT}"
    print(f"Trader is running at {url}\nKeep this window open. Press Ctrl+C to stop.")
    if not os.environ.get("TRADER_NO_BROWSER"):
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run("trader.app:app", host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    os.chdir(ROOT)
    if os.environ.get("TRADER_CHILD"):
        serve()
    else:
        prepare()
        try:
            sys.exit(subprocess.call([str(PYTHON), str(ROOT / "run.py")], env={**os.environ, "TRADER_CHILD": "1"}))
        except KeyboardInterrupt:
            pass
