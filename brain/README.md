# Trader's Brain

Market data and strategy knowledge for Trader, kept apart so the app stays light and the AI reads little.

Keep this repository **private**. Yahoo, Binance and some other sources don't allow passing their data on.

## How it works

1. Every weekday night GitHub runs `python -m brain update`, which refreshes each table from its source.
2. The tables go into this repository's release called `data`, as Parquet files. They aren't committed, so the repository stays small.
3. `manifest.json` says what each table holds and when it was last refreshed. `brief.json` is a one-page summary of the market.
4. A reader downloads the files it needs and asks questions with SQL. Answers are limited to 100 rows and about 12,000 characters.

If a source fails, its previous data stays, the others still refresh, and GitHub emails you that the run failed.

## Use it on your computer

```bash
pip install -r requirements.txt
python -m brain update                 # everything, about five minutes the first time
python -m brain update prices snapshot brief   # only some tables
python -m brain brief                  # the one-page summary
python -m brain tables                 # what can be asked about
python -m brain ask "SELECT symbol, name, pe, revenue_growth FROM snapshot WHERE easy_to_trade AND pe < 15 AND revenue_growth > 10 ORDER BY pe"
```

## Tables

| Table | Holds |
| --- | --- |
| `snapshot` | One row per symbol with trends, strength, volatility and, for US shares, valuation and growth. Start here |
| `prices` | Ten years of daily prices |
| `fundamentals` | US company accounts, each figure with the day it became public |
| `sp500_members` | When each share joined and left the S&P 500 |
| `rates` | US Treasury yields |
| `economy` | Inflation, jobs, growth, exports and interest rates for Malaysia and the US |
| `futures_positions` | What large speculators hold in 19 futures markets, weekly since 2006 |
| `crypto_hours` | Hourly prices of five coins since 2020, to the end of last month |
| `signals` | 212 published signals with their original results |
| `strategies` | Your strategy cards from the `strategies` folder |
| `instruments` | The symbols followed |

## Good to know

- In a backtest, only use `fundamentals` rows whose `filed` date is before the trading day. Later corrections are separate rows.
- The followed US shares are today's S&P 500, so companies that failed or left are missing from `prices`. Results look better than they really were.
- Bursa Malaysia shares have prices but no company accounts, because no free source was found.
- Some US companies label their accounts in ways this can't match safely. Those figures are left empty instead of guessed.
- The SEC asks programs to give a contact email. To add yours, open this repository's **Settings, Secrets and variables, Actions** and save it as `SEC_CONTACT`. It is sent only to sec.gov.
- US inflation and jobs come from an office that limits requests. If that step often fails, get a [free key](https://data.bls.gov/registrationEngine/) and save it the same way as `BLS_KEY`.
- Everything here is for research, not financial advice.
