"""Local SQLite store (finance.db) for everything fetched from Yahoo.

Tables
  prices      daily dividend-adjusted close per ticker (also FX pairs like USDDKK=X)
  price_meta  per ticker: when prices were last fetched, name, currency, exchange
  details     per ticker: slow-changing facts (fee, sector split, balance sheet) as JSON
  isin_map    ISIN -> Yahoo ticker, including ISINs Yahoo had no match for

The files you edit by hand (instruments.csv, watchlist.csv) are not in here.
Open it with any SQLite tool, e.g.:  sqlite3 finance.db "select * from price_meta limit 5"
"""
import datetime as dt
import json
import sqlite3
from pathlib import Path

import pandas as pd

DB_PATH = Path(__file__).with_name("finance.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    ticker TEXT NOT NULL, date TEXT NOT NULL, close REAL NOT NULL,
    PRIMARY KEY (ticker, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS price_meta (
    ticker TEXT PRIMARY KEY, fetched_at TEXT NOT NULL,
    name TEXT, currency TEXT, exchange TEXT, quote_type TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS details (
    ticker TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS isin_map (
    isin TEXT PRIMARY KEY, tried_at TEXT NOT NULL, ticker TEXT, name TEXT);
"""


def connect(path=None):
    con = sqlite3.connect(path or DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def today():
    return dt.date.today().isoformat()


def days_since(iso_date):
    return (dt.date.today() - dt.date.fromisoformat(iso_date)).days


# ---- prices

def save_prices(con, ticker, series, meta):
    """Replace the stored history (adjusted closes shift after every dividend)."""
    rows = [(ticker, d.date().isoformat(), float(v)) for d, v in series.items()]
    with con:
        con.execute("DELETE FROM prices WHERE ticker = ?", (ticker,))
        con.executemany("INSERT INTO prices VALUES (?, ?, ?)", rows)
        con.execute("INSERT OR REPLACE INTO price_meta VALUES (?, ?, ?, ?, ?, ?, NULL)",
                    (ticker, today(), meta.get("name"), meta.get("currency"),
                     meta.get("exchange"), meta.get("quote_type")))


def save_price_error(con, ticker, error):
    """Remember that today's fetch failed, keeping any older prices."""
    with con:
        con.execute("INSERT INTO price_meta (ticker, fetched_at, error) VALUES (?, ?, ?) "
                    "ON CONFLICT(ticker) DO UPDATE SET fetched_at = excluded.fetched_at, "
                    "error = excluded.error", (ticker, today(), error))


def price_meta(con, ticker):
    row = con.execute("SELECT * FROM price_meta WHERE ticker = ?", (ticker,)).fetchone()
    return dict(row) if row else None


def load_prices(con, ticker):
    rows = con.execute("SELECT date, close FROM prices WHERE ticker = ? ORDER BY date", (ticker,)).fetchall()
    return pd.Series([r["close"] for r in rows],
                     index=pd.to_datetime([r["date"] for r in rows]), dtype=float)


# ---- details

def save_details(con, ticker, data):
    with con:
        con.execute("INSERT OR REPLACE INTO details VALUES (?, ?, ?)", (ticker, today(), json.dumps(data)))


def load_details(con, ticker):
    """(data dict, fetched_at) or (None, None)."""
    row = con.execute("SELECT * FROM details WHERE ticker = ?", (ticker,)).fetchone()
    return (json.loads(row["data"]), row["fetched_at"]) if row else (None, None)


# ---- ISIN -> ticker

def save_isin(con, isin, ticker, name):
    with con:
        con.execute("INSERT OR REPLACE INTO isin_map VALUES (?, ?, ?, ?)", (isin, today(), ticker, name))


def load_isin_map(con):
    return {r["isin"]: dict(r) for r in con.execute("SELECT * FROM isin_map")}
