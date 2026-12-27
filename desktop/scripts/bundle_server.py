"""Builds desktop/build/server: Python itself, the libraries and Trader, so the installed app needs nothing else.

Run on Windows with the same Python version that should go in the app.
"""
import io
import platform
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "desktop" / "build" / "server"


def main():
    if sys.platform != "win32":
        sys.exit("The bundled server can only be built on Windows.")
    version = platform.python_version()
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    url = f"https://www.python.org/ftp/python/{version}/python-{version}-embed-amd64.zip"
    with urllib.request.urlopen(url, timeout=120) as r:
        zipfile.ZipFile(io.BytesIO(r.read())).extractall(OUT)
    short = "".join(version.split(".")[:2])
    # This file is the whole search path: Python ignores the computer's own Python settings and folders.
    (OUT / f"python{short}._pth").write_text(f"python{short}.zip\n.\nLib\\site-packages\napp\n", "utf-8")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target",
                           str(OUT / "Lib" / "site-packages"), "-r", str(ROOT / "requirements.txt")])
    shutil.copytree(ROOT / "trader", OUT / "app" / "trader", ignore=shutil.ignore_patterns("__pycache__"))
    # Fails the build here, rather than on someone's computer, if a library is missing.
    subprocess.check_call([str(OUT / "python.exe"), "-c", "import trader.app, trader.pyworker, moomoo, anthropic, openai, google.genai, yfinance, duckdb; duckdb.sql('SELECT 1').fetchall()"])


if __name__ == "__main__":
    main()
