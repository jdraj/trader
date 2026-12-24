# Trader

A personal trading workspace that runs on your own computer: charts, strategy testing, simulation accounts, and an AI
assistant that uses your own Anthropic or Gemini key.

**Everything it trades today is simulated.** It can't reach a broker or spend real money.

## Start it

1. Install [Python](https://www.python.org/downloads/) 3.11 or newer. On Windows, tick **Add Python to PATH** in the installer.
2. On this repository's page, choose **Code**, then **Download ZIP**, and unzip it.
3. Open a terminal in the unzipped folder and run:

   ```bash
   python run.py
   ```

   On a Mac or Linux, use `python3 run.py`.

The first start takes a few minutes while it installs what it needs. After that your browser opens at
`http://127.0.0.1:8787`. Keep the terminal window open while you use the app, and press Ctrl+C there to stop it.

To use the assistant, open **Settings** and add a key from [Claude Console](https://platform.claude.com/settings/keys) or
[Google AI Studio](https://aistudio.google.com/apikey). You pay the provider directly for what you use. Everything else
works without a key.

## What it does

- **Charts** with indicators, drawing tools, and stop loss and take profit lines you can drag.
- **Strategies** built from menus, written in Python, or described to the assistant.
- **Backtests** with fees and slippage, compared with buying and holding, and with the most recent 30% reported separately
  as unseen data.
- **Simulation accounts** with market, limit and stop orders. A strategy can trade one by itself while the app is open.
- **Ideas and news** from news, science, forum and official feeds, Polymarket odds, and US fund and insider filings. The
  assistant can turn them into trade ideas with evidence, a stop loss and a target. The app then tracks how each one did
  against the US market.
- **Assistant** that reads prices, marks up the chart, builds and tests strategies, and trades in simulation. Python code
  it writes can't run until you approve it.

Symbols follow Yahoo Finance: `AAPL`, `1155.KL` (Bursa Malaysia), `0700.HK`, `D05.SI`, `BTC-USD`, `MYR=X`. Symbols starting
with `DEMO:` are made-up prices for trying things out offline.

## Not built yet

- Moomoo quotes and live orders, each approved by you
- Options

## Good to know

- Prices come from Yahoo Finance through an unofficial library. They can be delayed, wrong or briefly unavailable, and are
  for personal use.
- News loads when you open the page or ask the assistant, at most every 15 minutes. You can add any RSS feed under
  **Ideas and news, News, Sources**. The assistant can't open Google News links or stories behind a paywall, so it only sees
  those headlines.
- The US regulator asks for a contact email before it shares filings. The app stores yours on your computer and sends it only to
  sec.gov.
- Ideas are the AI's opinion, drawn from sources that can be wrong or misleading. Give the track record time before you trust it.
- Backtests are estimates. Orders are assumed to fill in full, dividends are folded into past prices, and stocks that no
  longer trade are missing. A good past result doesn't mean a good future one.
- Hong Kong lot sizes differ by company and aren't checked, so round those orders yourself.
- Python strategies run with your user's permissions. Only run code you have read.
- Your accounts, strategies and chats stay in the `data` folder. API keys go in your computer's keychain, or in a private file
  in `data` if there isn't one. When you use the assistant, your messages and what it looks up go to the provider you chose.
- This is a tool, not financial advice.

## For developers

```bash
.venv/bin/pip install pytest httpx && .venv/bin/python -m pytest
```

```bash
cd web && npm install && npm run build
```

The built page is committed in `trader/static` so that running the app needs only Python.
