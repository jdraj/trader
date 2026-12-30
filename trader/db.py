"""SQLite storage. Everything the app remembers lives in one file under data/."""
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("TRADER_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))

# Serialises every read-modify-write on accounts, orders and automations.
LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS watchlist(symbol TEXT PRIMARY KEY, name TEXT, position INTEGER);
CREATE TABLE IF NOT EXISTS strategies(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, spec TEXT NOT NULL,
  author TEXT NOT NULL, approved_code TEXT, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, currency TEXT NOT NULL,
  starting_cash REAL NOT NULL, cash REAL NOT NULL, costs TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS positions(
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  symbol TEXT NOT NULL, qty REAL NOT NULL, avg_price REAL NOT NULL, last_price REAL NOT NULL,
  PRIMARY KEY(account_id, symbol));
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  symbol TEXT NOT NULL, side TEXT NOT NULL, type TEXT NOT NULL, qty REAL NOT NULL, price REAL,
  stop_loss REAL, take_profit REAL, stop_distance REAL, target_distance REAL,
  role TEXT NOT NULL DEFAULT 'entry', parent_id INTEGER, status TEXT NOT NULL DEFAULT 'open',
  reason TEXT, source TEXT NOT NULL, created REAL NOT NULL, checked_until REAL NOT NULL,
  filled_at REAL, fill_price REAL, fees REAL, realized REAL);
CREATE INDEX IF NOT EXISTS orders_open ON orders(status, account_id);
CREATE TABLE IF NOT EXISTS automations(
  id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  strategy_id INTEGER, name TEXT NOT NULL, spec TEXT NOT NULL, symbol TEXT NOT NULL,
  interval TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, last_bar REAL,
  message TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS equity_history(
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  time REAL NOT NULL, equity REAL NOT NULL, PRIMARY KEY(account_id, time)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS chats(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, provider TEXT NOT NULL,
  history TEXT NOT NULL, view TEXT NOT NULL, updated REAL NOT NULL, setup TEXT);
CREATE TABLE IF NOT EXISTS news(
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, publisher TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
  url TEXT NOT NULL UNIQUE, summary TEXT NOT NULL, published REAL NOT NULL);
CREATE INDEX IF NOT EXISTS news_time ON news(published);
CREATE TABLE IF NOT EXISTS news_symbols(
  news_id INTEGER NOT NULL REFERENCES news(id) ON DELETE CASCADE, symbol TEXT NOT NULL, PRIMARY KEY(news_id, symbol)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ideas(
  id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, name TEXT NOT NULL, currency TEXT NOT NULL, direction TEXT NOT NULL,
  title TEXT NOT NULL, thesis TEXT NOT NULL, risk TEXT NOT NULL, horizon TEXT NOT NULL, strength TEXT NOT NULL,
  price REAL NOT NULL, stop REAL NOT NULL, target REAL NOT NULL, benchmark REAL, evidence TEXT NOT NULL, created REAL NOT NULL,
  last_bar TEXT NOT NULL, check_bar TEXT NOT NULL, check_close REAL NOT NULL,
  origin TEXT NOT NULL DEFAULT 'chat', since_news TEXT, outcome TEXT);
CREATE TABLE IF NOT EXISTS highlights(
  id INTEGER PRIMARY KEY, review REAL NOT NULL, title TEXT NOT NULL, why TEXT NOT NULL, symbols TEXT NOT NULL, strength INTEGER NOT NULL,
  evidence TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'listed', detail TEXT, idea_id INTEGER);
CREATE TABLE IF NOT EXISTS ai_spend(
  id INTEGER PRIMARY KEY, time REAL NOT NULL, model TEXT NOT NULL, input INTEGER NOT NULL, output INTEGER NOT NULL, cost REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ai_spend_time ON ai_spend(time);
CREATE TABLE IF NOT EXISTS ai_usage(
  id INTEGER PRIMARY KEY, time REAL NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, work TEXT NOT NULL, task TEXT NOT NULL,
  input INTEGER NOT NULL, cached INTEGER NOT NULL, written INTEGER NOT NULL, output INTEGER NOT NULL, cost REAL NOT NULL, seconds REAL NOT NULL,
  failed INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ai_usage_time ON ai_usage(time);
CREATE TABLE IF NOT EXISTS notes(
  id INTEGER PRIMARY KEY, symbol TEXT, name TEXT NOT NULL, view TEXT NOT NULL, reason TEXT NOT NULL,
  evidence TEXT NOT NULL, price REAL, currency TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY, account TEXT NOT NULL, env TEXT NOT NULL, label TEXT NOT NULL, symbol TEXT NOT NULL, code TEXT NOT NULL,
  name TEXT NOT NULL, currency TEXT NOT NULL, side TEXT NOT NULL, type TEXT NOT NULL, qty REAL NOT NULL, price REAL NOT NULL,
  price_source TEXT NOT NULL, stop_loss REAL, reason TEXT, source TEXT NOT NULL, created REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'waiting', message TEXT, sent REAL, order_id TEXT, filled REAL NOT NULL DEFAULT 0, fill_price REAL,
  stop_state TEXT, stop_order_id TEXT, stop_message TEXT, stop_tried REAL, stop_n INTEGER NOT NULL DEFAULT 0,
  run_id INTEGER, bar REAL, watch_stop REAL, target REAL, why TEXT, expires REAL, multiplier REAL NOT NULL DEFAULT 1, seen REAL, plan_id INTEGER);
CREATE TABLE IF NOT EXISTS suggestions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, name TEXT NOT NULL, currency TEXT NOT NULL, side TEXT NOT NULL, type TEXT NOT NULL,
  price REAL, seen REAL NOT NULL, stop_loss REAL, take_profit REAL, risk_percent REAL NOT NULL, qty REAL, account TEXT, reason TEXT NOT NULL,
  created REAL NOT NULL, order_id INTEGER, ticket_id INTEGER);
CREATE TABLE IF NOT EXISTS portfolios(id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, ask TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY, account TEXT NOT NULL, env TEXT NOT NULL, label TEXT NOT NULL, strategy_id INTEGER, name TEXT NOT NULL,
  spec TEXT NOT NULL, symbol TEXT NOT NULL, currency TEXT NOT NULL, interval TEXT NOT NULL, budget REAL NOT NULL,
  active INTEGER NOT NULL DEFAULT 1, last_bar REAL NOT NULL, message TEXT, created REAL NOT NULL, missing REAL, prices TEXT);
CREATE TABLE IF NOT EXISTS fills(
  id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, ticket_id INTEGER NOT NULL, leg TEXT NOT NULL, side TEXT NOT NULL,
  qty REAL NOT NULL, price REAL NOT NULL, time REAL NOT NULL);
CREATE INDEX IF NOT EXISTS fills_run ON fills(run_id);
CREATE TABLE IF NOT EXISTS plans(
  id INTEGER PRIMARY KEY, account TEXT NOT NULL, env TEXT NOT NULL, label TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT NOT NULL, currency TEXT NOT NULL,
  kind TEXT NOT NULL, spec TEXT NOT NULL, lot REAL NOT NULL, least REAL NOT NULL DEFAULT 0, costs TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, watching INTEGER NOT NULL DEFAULT 1,
  anchor REAL, stop REAL, missing REAL, message TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS plan_orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id INTEGER NOT NULL, step INTEGER, side TEXT NOT NULL, why TEXT NOT NULL, qty REAL NOT NULL, price REAL NOT NULL,
  stop REAL, target REAL, reason TEXT, status TEXT NOT NULL DEFAULT 'waiting', message TEXT, created REAL NOT NULL, time REAL NOT NULL,
  order_id INTEGER, ticket_id INTEGER, filled REAL NOT NULL DEFAULT 0, fill_price REAL);
CREATE INDEX IF NOT EXISTS plan_orders_plan ON plan_orders(plan_id);
CREATE TABLE IF NOT EXISTS journal_orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, env TEXT NOT NULL, account TEXT, source TEXT NOT NULL, ref TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT NOT NULL,
  currency TEXT NOT NULL, side TEXT NOT NULL, short INTEGER NOT NULL DEFAULT 0, qty REAL NOT NULL, price REAL NOT NULL, fees REAL, time REAL NOT NULL,
  setup TEXT, stop REAL, UNIQUE(env, source, ref));
CREATE TABLE IF NOT EXISTS journal_notes(key TEXT PRIMARY KEY, setup TEXT, note TEXT, updated REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS journal_measures(key TEXT PRIMARY KEY, mark TEXT NOT NULL, data TEXT NOT NULL, final INTEGER NOT NULL, made REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS journal_reviews(key TEXT PRIMARY KEY, env TEXT NOT NULL, verdict TEXT NOT NULL, reason TEXT NOT NULL, made REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS lessons(
  id INTEGER PRIMARY KEY, env TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, about TEXT, keys TEXT NOT NULL, origin TEXT NOT NULL,
  created REAL NOT NULL, removed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS alerts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, symbol TEXT, name TEXT NOT NULL, spec TEXT NOT NULL, state TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, fired REAL, problem TEXT);
CREATE TABLE IF NOT EXISTS announcements(
  id INTEGER PRIMARY KEY AUTOINCREMENT, accession TEXT NOT NULL, symbol TEXT NOT NULL, topics TEXT NOT NULL, titles TEXT NOT NULL,
  text TEXT NOT NULL, url TEXT NOT NULL, filed REAL NOT NULL, UNIQUE(accession, symbol));
CREATE TABLE IF NOT EXISTS announcement_watch(symbol TEXT PRIMARY KEY, cik TEXT, since REAL NOT NULL, looked REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS alert_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, alert_id INTEGER, kind TEXT NOT NULL, symbol TEXT, title TEXT NOT NULL, text TEXT NOT NULL,
  url TEXT, created REAL NOT NULL, seen INTEGER NOT NULL DEFAULT 0, ticket_id INTEGER);
"""

# Columns that tables made by an earlier version don't have yet.
ADDED = {"journal_notes": {"verdict": "TEXT"}, "runs": {"prices": "TEXT"}, "plans": {"least": "REAL NOT NULL DEFAULT 0"}, "chats": {"setup": "TEXT"}, "ideas": {"origin": "TEXT NOT NULL DEFAULT 'chat'", "since_news": "TEXT", "outcome": "TEXT"}, "alert_events": {"ticket_id": "INTEGER"},
         "tickets": {"stop_n": "INTEGER NOT NULL DEFAULT 0", "run_id": "INTEGER", "bar": "REAL", "watch_stop": "REAL", "target": "REAL", "why": "TEXT", "expires": "REAL",
                     "multiplier": "REAL NOT NULL DEFAULT 1", "seen": "REAL", "plan_id": "INTEGER"}}

_ready: set[str] = set()


@contextmanager
def connect():
    path = str(DATA_DIR / "trader.db")
    if path not in _ready:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        if path not in _ready:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            for table, columns in ADDED.items():
                have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns.items():
                    if name not in have:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            for table in ("tickets", "runs"):  # the name versions up to 1.0.34 gave Moomoo's Paper Trading
                conn.execute(f"UPDATE {table} SET label=replace(label,'Moomoo paper','Moomoo Paper Trading') WHERE label LIKE 'Moomoo paper%'")
            _ready.add(path)
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def rows(sql: str, args=()) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(sql, args)]


def row(sql: str, args=()) -> dict | None:
    found = rows(sql, args)
    return found[0] if found else None


def run(sql: str, args=()) -> int:
    with connect() as c:
        return c.execute(sql, args).lastrowid


def get_setting(key: str, default=None):
    r = row("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r["value"]) if r else default


def set_setting(key: str, value) -> None:
    run("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)))


def now() -> float:
    return time.time()
