#!/usr/bin/env python
"""Build investments.csv from instruments.csv using Yahoo Finance (yfinance).

Files you edit
  instruments.csv  master list (see build_universe.py); rows with include=no are skipped
  watchlist.csv    personal shortlist (ticker,comment); always fetched

Everything fetched is stored in finance.db (see db.py), so work builds up over
runs: prices younger than PRICE_MAX_AGE_DAYS (or --max-age) and details younger
than DETAILS_MAX_AGE_DAYS are reused, not asked for again. Yahoo limits how fast it answers, so the script paces
itself; if Yahoo starts refusing anyway, the run stops fetching and writes the
result from what is stored. Run it again later to continue where it stopped.

Output: investments.csv (sorted by 12-month return in DKK, best first) and
watchlist_results.csv. The columns price_date (last trading day in the data),
prices_fetched and details_fetched show how fresh each row is.

Usage: python fetch_investments.py [instruments.csv] [investments.csv] [--max-age DAYS]
"""
import argparse
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

import db

HERE = Path(__file__).parent
SKAT_PAGE = ("https://skat.dk/erhverv/ekapital/vaerdipapirer/"
             "beviser-og-aktier-i-investeringsforeninger-og-selskaber-ifpa")
SKAT_CACHE = HERE / "skat_abis_list.xlsx"
WATCHLIST = HERE / "watchlist.csv"

# Yahoo publishes no limits. Unofficial reports suggest roughly 2000 requests/hour per IP
# and 10-20/minute in bursts, so the pace below aims for about 1500/hour.
PRICE_PAUSE = 2.0             # seconds between price requests (1 request per instrument)
DETAILS_PAUSE = 5.0           # seconds between detail fetches (2-3 requests per instrument)
PRICE_MAX_AGE_DAYS = 30       # stored prices younger than this are reused, not fetched again
DETAILS_MAX_AGE_DAYS = 30
RATE_LIMIT_WAITS = [120, 600]  # seconds to wait when Yahoo refuses, before giving up for this run

PERIODS = {"3m": 91, "12m": 365, "3y": 1095}
SORT_BY = "return_12m_dkk_pct"


def load_skat_table():
    """SKAT's list of share-based investment companies (the "positive list").

    Returns (rows registered for the newest year on the list, that year).
    The file name on skat.dk changes every month, so the link is read from the page.
    """
    try:
        ua = {"User-Agent": "Mozilla/5.0"}
        page = requests.get(SKAT_PAGE, headers=ua, timeout=30).text
        link = re.search(r"/media/[^\"<> \\]*abis[^\"<> \\]*\.xlsx", page, re.I).group(0)
        SKAT_CACHE.write_bytes(requests.get("https://skat.dk" + link, headers=ua, timeout=60).content)
        print(f"SKAT list: {link}", file=sys.stderr)
    except Exception as e:
        if not SKAT_CACHE.exists():
            print(f"SKAT list unavailable ({e})", file=sys.stderr)
            return None, None
        print(f"SKAT list download failed ({e}); using cached copy", file=sys.stderr)
    sheets = pd.read_excel(SKAT_CACHE, sheet_name=None, dtype=str)
    year = max(n for n in sheets if n.isdigit())
    df = sheets[year]
    df.columns = ["residence", "isin", "shareclass", "lei", "cvr", "subfund", "tin", "name",
                  "registered", "deregistered"]
    df["isin"] = df["isin"].str.strip()
    registered = df["registered"].fillna("").map(lambda v: year in re.findall(r"\d{4}", v))
    return df[registered], year


def load_skat_list():
    """(set of ISINs on SKAT's positive list for the newest year, that year)."""
    table, year = load_skat_table()
    return (None, None) if table is None else (set(table["isin"]), year)


# ---------------------------------------------------------------- Yahoo requests

def download_prices(ticker):
    """(dividend-adjusted close with tz-naive daily index, metadata). One request."""
    tk = yf.Ticker(ticker)
    s = tk.history(period="4y", auto_adjust=True)["Close"].dropna()
    if s.empty:
        raise ValueError("no price history")
    s.index = s.index.tz_localize(None).normalize()
    m = tk.history_metadata or {}
    return s, {"name": m.get("longName") or m.get("shortName"), "currency": m.get("currency"),
               "exchange": m.get("exchangeName"), "quote_type": m.get("instrumentType")}


def download_details(ticker, is_share):
    """Slow-changing facts from Yahoo's detail endpoint. 2-3 requests."""
    tk = yf.Ticker(ticker)
    info = tk.info
    d = {"quote_type": info.get("quoteType"),
         "dividend_yield_pct": info.get("dividendYield"),
         "pe_ratio": round(info["trailingPE"], 1) if info.get("trailingPE") else None}
    if info.get("quoteType") in ("ETF", "MUTUALFUND"):
        d["fee_pct"] = info.get("netExpenseRatio")  # already in percent
        try:
            fd = tk.funds_data
            sw = fd.sector_weightings or {}
            if "technology" in sw:
                d["tech_pct"] = round(sw["technology"] * 100, 1)
            ac = fd.asset_classes or {}
            if ac.get("stockPosition") is not None:
                d["stocks_pct"] = round(ac["stockPosition"] * 100, 1)
                d["bonds_pct"] = round((ac.get("bondPosition") or 0) * 100, 1)
            th = fd.top_holdings
            if th is not None and len(th):
                d["top10_holdings_pct"] = round(th["Holding Percent"].sum() * 100, 1)
        except YFRateLimitError:
            raise
        except Exception:
            pass  # Yahoo has no holdings data for this fund
    elif is_share or info.get("sector"):
        d["sector"] = info.get("sector")
        d["fee_pct"] = 0
        d["tech_pct"] = 100.0 if info.get("sector") == "Technology" else 0.0
        # balance sheet, in the company's reporting currency
        bn = lambda v: round(v / 1e9, 2) if v else None
        d["debt_to_equity_pct"] = info.get("debtToEquity")
        d["total_debt_bn"] = bn(info.get("totalDebt"))
        d["equity_bn"] = bn((info.get("bookValue") or 0) * (info.get("sharesOutstanding") or 0))
        d["financial_currency"] = info.get("financialCurrency")
        d["price_to_book"] = round(info["priceToBook"], 2) if info.get("priceToBook") else None
        roe = info.get("returnOnEquity")
        d["return_on_equity_pct"] = round(roe * 100, 1) if roe is not None else None
    return {k: v for k, v in d.items() if v is not None}


# ---------------------------------------------------------------- paced, resumable fetching

class Pacer:
    """Runs Yahoo requests one at a time with a pause, and backs off when refused."""

    def __init__(self):
        self.waits = list(RATE_LIMIT_WAITS)
        self.blocked = False

    def run(self, label, items, pause, work):
        """work(item) for each item; stops early (blocked=True) if Yahoo keeps refusing."""
        if self.blocked or not items:
            return
        print(f"{label}: {len(items)} to fetch (about {len(items) * pause / 60:.0f} min)", file=sys.stderr)
        for i, item in enumerate(items, 1):
            while True:
                try:
                    work(item)
                    break
                except YFRateLimitError:
                    if not self.waits:
                        self.blocked = True
                        print(f"{label}: Yahoo keeps refusing; stopped with {len(items) - i + 1} left. "
                              "Run again later to continue.", file=sys.stderr)
                        return
                    wait = self.waits.pop(0)
                    print(f"{label}: rate-limited at {i}/{len(items)}, waiting {wait}s", file=sys.stderr)
                    time.sleep(wait)
            if i % 50 == 0:
                print(f"  {label} {i}/{len(items)}", file=sys.stderr)
            time.sleep(pause)


def update_prices(con, pacer, tickers, max_age_days=None):
    """Fetch prices for tickers whose stored prices are older than max_age_days."""
    max_age_days = PRICE_MAX_AGE_DAYS if max_age_days is None else max_age_days

    def work(ticker):
        try:
            db.save_prices(con, ticker, *download_prices(ticker))
        except YFRateLimitError:
            raise
        except Exception as e:
            db.save_price_error(con, ticker, str(e))

    def stale(ticker):
        meta = db.price_meta(con, ticker)
        return meta is None or db.days_since(meta["fetched_at"]) >= max_age_days

    pacer.run("prices", [t for t in tickers if stale(t)], PRICE_PAUSE, work)


def update_details(con, pacer, rows, max_age_days=DETAILS_MAX_AGE_DAYS):
    def work(row):
        try:
            db.save_details(con, row["ticker"], download_details(row["ticker"], row["type"] == "Share"))
        except YFRateLimitError:
            raise
        except Exception as e:
            print(f"  {row['ticker']}: no details ({e})", file=sys.stderr)

    def stale(row):
        _, fetched = db.load_details(con, row["ticker"])
        return fetched is None or db.days_since(fetched) >= max_age_days

    pacer.run("details", [r for r in rows if stale(r)], DETAILS_PAUSE, work)


# ---------------------------------------------------------------- key numbers from stored data

def fx_tickers(currencies):
    """Yahoo tickers for the exchange rates to DKK."""
    return sorted(f"{c.upper()}DKK=X" for c in currencies if c and c.upper() != "DKK")


def pct_return(s, days):
    past = s[s.index <= s.index[-1] - pd.Timedelta(days=days)]
    return round((s.iloc[-1] / past.iloc[-1] - 1) * 100, 1) if len(past) else None


def fix_unit_jumps(s):
    """Undo Yahoo's pence/pound mix-ups: stretches where every price is 100x off."""
    ratio = s / s.shift()
    step = pd.Series(0.0, index=s.index)
    step[ratio.between(50, 200)] = -2      # jumped up 100x: scale what follows back down
    step[ratio.between(0.005, 0.02)] = 2   # dropped to 1/100: scale what follows back up
    scale = 10 ** step.cumsum()
    return s * scale / scale.iloc[-1]      # keep the latest price as it is


def price_numbers(con, ticker, fx_cache):
    meta = db.price_meta(con, ticker)
    price = db.load_prices(con, ticker)
    if price.empty:
        return {"error": (meta or {}).get("error") or "not fetched yet"}
    if (price <= 0).any():
        return {"name": meta.get("name"), "error": "Yahoo's price data is corrupt (negative prices)"}
    price = fix_unit_jumps(price)
    out = {k: meta.get(k) for k in ("name", "currency", "exchange", "quote_type", "error")}
    out["prices_fetched"] = meta["fetched_at"]
    out["price_date"] = price.index[-1].date()
    out["history_years"] = round((price.index[-1] - price.index[0]).days / 365.25, 1)
    price_dkk = price
    cur = (meta.get("currency") or "DKK").upper()  # 'GBp' (pence) -> GBP; the factor cancels in returns
    if cur != "DKK":
        if cur not in fx_cache:
            fx_cache[cur] = db.load_prices(con, f"{cur}DKK=X")
        fx = fx_cache[cur]
        price_dkk = (price * fx.reindex(price.index, method="ffill")).dropna() if len(fx) else fx
    for label, days in PERIODS.items():
        out[f"return_{label}_pct"] = pct_return(price, days)
        out[f"return_{label}_dkk_pct"] = pct_return(price_dkk, days) if len(price_dkk) else None
    daily = price.pct_change().dropna()
    out["volatility_1y_pct"] = round(daily.tail(252).std() * np.sqrt(252) * 100, 1)
    last3y = price[price.index >= price.index[-1] - pd.Timedelta(days=1095)]
    out["max_drawdown_3y_pct"] = round((last3y / last3y.cummax() - 1).min() * 100, 1)
    return out


# ---------------------------------------------------------------- main

def read_inputs(src):
    instruments = pd.read_csv(src, dtype=str, keep_default_na=False)
    # The watchlist is always fetched, even if switched off in, or missing from, the master list.
    watch, watch_isin = {}, {}
    if WATCHLIST.exists():
        w = pd.read_csv(WATCHLIST, dtype=str, keep_default_na=False)
        w["ticker"] = w["ticker"].str.strip()
        watch = dict(zip(w["ticker"], w.get("comment", "")))
        if "isin" in w.columns:
            watch_isin = {t: i.strip() for t, i in zip(w["ticker"], w["isin"]) if i.strip()}
    if "include" in instruments.columns:
        instruments = instruments[(instruments["include"].str.lower() != "no")
                                  | instruments["ticker"].isin(watch)]
    extra = [t for t in watch if t and t not in set(instruments["ticker"])]
    if extra:
        instruments = pd.concat([instruments, pd.DataFrame({"ticker": extra})], ignore_index=True).fillna("")
    rows = [row for _, row in instruments.iterrows()]
    for row in rows:  # an ISIN typed in the watchlist fills in a missing one
        if not row.get("isin") and row["ticker"] in watch_isin:
            row["isin"] = watch_isin[row["ticker"]]
    rows.sort(key=lambda r: r["ticker"] not in watch)  # watchlist first, so it is fresh even if blocked
    return rows, watch


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("src", nargs="?", default="instruments.csv")
    ap.add_argument("dst", nargs="?", default="investments.csv")
    ap.add_argument("--max-age", type=int, default=PRICE_MAX_AGE_DAYS, metavar="DAYS",
                    help="reuse stored prices younger than this many days (default %(default)s; "
                         "0 = fetch everything again)")
    args = ap.parse_args()
    src, dst, max_age = args.src, args.dst, args.max_age
    todo, watch = read_inputs(src)
    skat_isins, skat_year = load_skat_list()
    con = db.connect()
    pacer = Pacer()

    update_prices(con, pacer, [r["ticker"] for r in todo], max_age)
    currencies = {(db.price_meta(con, r["ticker"]) or {}).get("currency") for r in todo}
    update_prices(con, pacer, fx_tickers(currencies), max_age)
    update_details(con, pacer, todo)

    fx_cache, rows = {}, []
    for row in todo:
        p = price_numbers(con, row["ticker"], fx_cache)
        d, details_fetched = db.load_details(con, row["ticker"])
        d = d or {}
        quote_type = d.get("quote_type") or p.get("quote_type")
        rec = {"ticker": row["ticker"],
               "watchlist": "yes" if row["ticker"] in watch else "",
               "comment": watch.get(row["ticker"], ""),
               "type": row["type"] or {"EQUITY": "Share", "ETF": "ETF"}.get(quote_type, quote_type)}
        rec.update({k: v for k, v in p.items() if v is not None and k != "quote_type"})
        rec.update({k: v for k, v in d.items() if k != "quote_type"})
        rec["details_fetched"] = details_fetched
        if rec.get("stocks_pct") == 0 and rec.get("bonds_pct") == 0:
            del rec["stocks_pct"], rec["bonds_pct"]  # Yahoo has no split (e.g. swap-based funds)
        rec["name"] = rec.get("name") or row.get("name", "")
        for col in ("asset_class", "region", "single_country", "isin", "skat_positive_list",
                    "distribution", "note"):
            rec[col] = row.get(col, "")
        if row.get("fee_pct_manual"):
            rec["fee_pct"] = row["fee_pct_manual"]
        if row.get("tech_pct_manual"):
            rec["tech_pct"] = row["tech_pct_manual"]
        # A value typed in instruments.csv wins over the lookup.
        if rec["type"] == "Share":
            rec["skat_positive_list"] = "n/a"
        elif not rec["skat_positive_list"] and skat_isins is not None:
            rec["skat_positive_list"] = ("unknown (no ISIN)" if not rec["isin"]
                                         else f"Yes ({skat_year})" if rec["isin"] in skat_isins else "No")
        rows.append(rec)

    cols = ["watchlist", "ticker", "name", "type", "asset_class", "region", "single_country", "currency",
            "exchange", "isin", "skat_positive_list", "distribution", "fee_pct", "tech_pct",
            "stocks_pct", "bonds_pct", "top10_holdings_pct",
            "return_3m_pct", "return_12m_pct", "return_3y_pct",
            "return_3m_dkk_pct", "return_12m_dkk_pct", "return_3y_dkk_pct",
            "volatility_1y_pct", "max_drawdown_3y_pct", "dividend_yield_pct", "pe_ratio", "sector",
            "debt_to_equity_pct", "total_debt_bn", "equity_bn", "financial_currency", "price_to_book",
            "return_on_equity_pct", "history_years", "price_date", "prices_fetched", "details_fetched",
            "comment", "note", "error"]
    df = pd.DataFrame(rows).reindex(columns=cols)
    df = df.sort_values(SORT_BY, ascending=False, na_position="last")
    df.to_csv(dst, index=False)
    have = df["price_date"].notna().sum()
    print(f"wrote {len(df)} rows to {dst} ({have} with prices, "
          f"{df['fee_pct'].notna().sum()} with details)", file=sys.stderr)
    if watch:
        mine = df[df["watchlist"] == "yes"]
        mine.to_csv(Path(dst).with_name("watchlist_results.csv"), index=False)
        print(f"wrote {len(mine)} watchlist rows to watchlist_results.csv", file=sys.stderr)


if __name__ == "__main__":
    main()
