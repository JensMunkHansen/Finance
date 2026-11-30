#!/usr/bin/env python
"""Look up tickers or ISINs: from finance.db when fresh enough, otherwise from
Yahoo (and then stored). Every answer says when its data was fetched.

Usage:  python lookup.py NOVO-B.CO IE00B4L5Y983       # reuse prices up to 7 days old
        python lookup.py AAPL --max-age 0             # force a fresh fetch
        python lookup.py AAPL --max-age 9999          # database only, never ask Yahoo

From Python:
        from lookup import lookup
        row = lookup("NOVO-B.CO", max_age=7)          # dict of key numbers
"""
import argparse
import re
from pathlib import Path

import pandas as pd
import yfinance as yf

import db
import fetch_investments as f

ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
INSTRUMENTS = Path(__file__).with_name("instruments.csv")


def resolve(con, symbol):
    """(ticker, isin) for a ticker or an ISIN. An ISIN is matched via finance.db,
    then instruments.csv, then Yahoo's search (and the match is remembered)."""
    symbol = symbol.strip()
    if not ISIN.match(symbol.upper()):
        return symbol, None
    isin = symbol.upper()
    known = db.load_isin_map(con).get(isin)
    if known and known["ticker"]:
        return known["ticker"], isin
    if INSTRUMENTS.exists():
        inst = pd.read_csv(INSTRUMENTS, dtype=str, keep_default_na=False)
        hit = inst[inst["isin"] == isin]
        if len(hit):
            db.save_isin(con, isin, hit.iloc[0]["ticker"], hit.iloc[0]["name"])
            return hit.iloc[0]["ticker"], isin
    quotes = yf.Search(isin, max_results=8).quotes
    hit = next((q for q in quotes if q.get("quoteType") in ("ETF", "EQUITY")), None)
    if not hit:
        raise LookupError(f"Yahoo has no ticker for ISIN {isin}")
    db.save_isin(con, isin, hit["symbol"], hit.get("longname") or hit.get("shortname"))
    return hit["symbol"], isin


def lookup(symbol, max_age=f.PRICE_MAX_AGE_DAYS, con=None, pacer=None):
    """Key numbers for one ticker or ISIN as a dict, fetching only what is missing or too old."""
    con = con or db.connect()
    pacer = pacer or f.Pacer()
    ticker, isin = resolve(con, symbol)
    f.update_prices(con, pacer, [ticker], max_age)
    currency = (db.price_meta(con, ticker) or {}).get("currency")
    f.update_prices(con, pacer, f.fx_tickers([currency]), max_age)
    f.update_details(con, pacer, [{"ticker": ticker, "type": ""}])

    out = {"ticker": ticker, "isin": isin}
    out.update(f.price_numbers(con, ticker, {}))
    details, details_fetched = db.load_details(con, ticker)
    out.update(details or {})
    out["details_fetched"] = details_fetched
    return {k: v for k, v in out.items() if v is not None}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tickers", nargs="+", metavar="TICKER_OR_ISIN")
    ap.add_argument("--max-age", type=int, default=f.PRICE_MAX_AGE_DAYS, metavar="DAYS",
                    help="reuse stored prices younger than this many days (default %(default)s)")
    args = ap.parse_args()
    con, pacer = db.connect(), f.Pacer()
    for symbol in args.tickers:
        try:
            result = lookup(symbol, args.max_age, con, pacer)
        except LookupError as e:
            print(f"\n{symbol}\n  {e}")
            continue
        print(f"\n{result.pop('ticker')}")
        for key, value in result.items():
            print(f"  {key:24} {value}")


if __name__ == "__main__":
    main()
