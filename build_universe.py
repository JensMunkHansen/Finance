#!/usr/bin/env python
"""Discover candidate investments and merge them into instruments.csv.

instruments.csv is the editable master list. This script only ADDS tickers that
are not already in it; rows you edited, added by hand, or set to include=no are
never touched. Delete a row and it comes back on the next run - set include=no
instead to keep something out.

Sources
  ETFs                 every share class with "ETF" in its name on SKAT's positive
                       list, matched to a Yahoo ticker by ISIN
  Investeringsforening funds listed on Nasdaq Copenhagen (Yahoo screener)
  Shares               largest companies by market cap: Denmark, USA, Japan

Region, single country and asset class are guessed from the fund name - check
them before relying on them.

Usage: python build_universe.py [instruments.csv]
"""
import re
import sys
import time
from pathlib import Path

import pandas as pd
import yfinance as yf
from yfinance import EquityQuery

import db
from fetch_investments import load_skat_table

LOOKUP_PAUSE = 2.0          # seconds between ISIN lookups
# US over-the-counter listings of foreign companies: duplicates with unreliable prices.
OTC_EXCHANGES = {"PNK", "OQX", "OQB", "OID", "OEM"}
RETRY_UNMATCHED_DAYS = 90   # how often to retry ISINs Yahoo had no ticker for

COLUMNS = ["include", "ticker", "name", "type", "asset_class", "region", "single_country", "isin",
           "skat_positive_list", "distribution", "fee_pct_manual", "tech_pct_manual", "source", "note"]
SHARE_MARKETS = {"dk": ("Europe", "Denmark", 40), "us": ("USA", "USA", 100), "jp": ("Asia", "Japan", 30)}

COUNTRIES = [  # pattern, single country, region
    (r"north america|nordamerika", "", "USA"),
    (r"japan|nikkei|topix", "Japan", "Asia"),
    (r"\busa?\b|u\.s\.|s&p ?500|nasdaq|russell|dow jones|america", "USA", "USA"),
    (r"china|\bkina\b|csi ?300|hang seng|hong kong", "China", "Asia"),
    (r"india|indien", "India", "Asia"),
    (r"korea", "South Korea", "Asia"),
    (r"taiwan", "Taiwan", "Asia"),
    (r"vietnam", "Vietnam", "Asia"),
    (r"indonesia", "Indonesia", "Asia"),
    (r"germany|tyskland|\bm?dax\b", "Germany", "Europe"),
    (r"france|cac ?40", "France", "Europe"),
    (r"\buk\b|united kingdom|ftse ?(100|250)", "UK", "Europe"),
    (r"switzerland|swiss|\bsmi\b|\bsli\b", "Switzerland", "Europe"),
    (r"italy|ftse mib", "Italy", "Europe"),
    (r"spain|ibex", "Spain", "Europe"),
    (r"danmark|denmark|danish|danske aktier|\bc25\b|\bkfx\b", "Denmark", "Europe"),
    (r"sweden|sverige|omxs30", "Sweden", "Europe"),
    (r"norway|norge", "Norway", "Europe"),
    (r"netherlands|\baex\b", "Netherlands", "Europe"),
    (r"poland|turkey|t[üu]rkiye|brazil|mexico|south africa|saudi", "?", "Emerging"),
]
REGIONS = [
    (r"emerging|\bem\b|nye markeder|frontier|\blatin|\bbrics?\b", "Emerging"),
    (r"world|global|acwi|verden|developed|international", "Global"),
    (r"europ|stoxx|\bemu\b|eurozone|euro area|nordic|norden|nordisk", "Europe"),
    (r"asia|asien|pacific|fjernøsten|apac", "Asia"),
]
BOND = r"\bobl|obligation|bond|rente|kredit|credit|high yield|treasur|\bgilt|\bstats|money market|pengemarked"
MIXED = r"\bmix|balance|pension|optimum|multi asset|allokering|portefølje"


def classify(name):
    """Guess (asset_class, region, single_country) from a fund name."""
    n = re.sub(r"global x", "", name.lower())
    n = re.sub(r"\bex[- ](the )?\w+", "", n)  # "Europe ex UK" is not a UK fund
    asset = "Bond" if re.search(BOND, n) else "Mixed" if re.search(MIXED, n) else "Equity"
    for pattern, country, region in COUNTRIES:
        if re.search(pattern, n):
            return asset, region, country
    for pattern, region in REGIONS:
        if re.search(pattern, n):
            return asset, region, ""
    return asset, "?", ""


def distribution(name):
    n = name.lower()
    if re.search(r"\bacc\b|\(acc\)|akk|accumulating|\b1c\b|\b2c\b", n):
        return "Acc"
    if re.search(r"\bdist\b|\(dist\)|distributing|\b1d\b|\b2d\b|udl|\bkl dkk d\b", n):
        return "Dist"
    return ""


def screen_all(query, limit):
    quotes, offset = [], 0
    while len(quotes) < limit:
        r = yf.screen(query, size=min(250, limit - len(quotes)), offset=offset,
                      sortField="intradaymarketcap", sortAsc=False)
        if not r["quotes"]:
            break
        quotes += r["quotes"]
        offset += len(r["quotes"])
    return quotes


def etfs_from_skat(con):
    table, year = load_skat_table()
    if table is None:
        return []
    text = table["shareclass"].fillna("") + " " + table["subfund"].fillna("")
    etfs = table[text.str.contains("ETF", case=False)].drop_duplicates("isin")
    print(f"SKAT {year}: {len(etfs)} ETF share classes, matching to Yahoo tickers...", file=sys.stderr)

    # Matches are remembered in finance.db, so only new ISINs (and, once in a while,
    # those Yahoo had no match for) are looked up.
    known = db.load_isin_map(con)
    items = list(zip(etfs["isin"], text[etfs.index].str.replace("[tom]", "").str.strip()))
    todo = [isin for isin, _ in items if isin not in known or
            (not known[isin]["ticker"] and db.days_since(known[isin]["tried_at"]) >= RETRY_UNMATCHED_DAYS)]
    print(f"  {len(items) - len(todo)} already looked up, {len(todo)} to look up", file=sys.stderr)
    for isin in todo:
        try:
            quotes = yf.Search(isin, max_results=8).quotes
        except Exception as e:
            print(f"  lookup stopped ({e}); the rest is tried on the next run", file=sys.stderr)
            break
        hit = next((q for q in quotes if q.get("quoteType") == "ETF"), None)
        db.save_isin(con, isin, hit and hit["symbol"],
                     hit and (hit.get("longname") or hit.get("shortname")))
        time.sleep(LOOKUP_PAUSE)

    known = db.load_isin_map(con)
    rows = []
    for isin, skat_name in items:
        match = known.get(isin)
        if not match or not match["ticker"]:
            continue
        name = match["name"] or skat_name
        # Everything on SKAT's list is share-based, so only the region is guessed.
        _, region, country = classify(name)
        rows.append(dict(ticker=match["ticker"], name=name, type="ETF", asset_class="Equity",
                         region=region, single_country=country, isin=isin,
                         distribution=distribution(name), source=f"SKAT list {year}"))
    print(f"  matched {len(rows)} of {len(items)}", file=sys.stderr)
    return rows


def copenhagen_funds_and_shares():
    quotes = screen_all(EquityQuery("eq", ["exchange", "CPH"]), 2000)
    rows = []
    for q in quotes:
        if q.get("marketCap"):
            continue  # a company; shares are picked up by share_rows()
        name = q.get("longName") or q.get("shortName") or ""
        asset, region, country = classify(name)
        rows.append(dict(ticker=q["symbol"], name=name, type="Investeringsforening", asset_class=asset,
                         region=region, single_country=country, distribution=distribution(name),
                         source="Nasdaq Copenhagen"))
    print(f"Copenhagen funds: {len(rows)}", file=sys.stderr)
    return rows


def share_rows():
    rows = []
    for market, (region, country, count) in SHARE_MARKETS.items():
        quotes = [q for q in screen_all(EquityQuery("eq", ["region", market]), count * 2)
                  if q.get("exchange") not in OTC_EXCHANGES][:count]
        for q in quotes:
            rows.append(dict(ticker=q["symbol"], name=q.get("longName") or q.get("shortName") or "",
                             type="Share", asset_class="Equity", region=region, single_country=country,
                             source=f"top {count} {country}"))
    print(f"Shares: {len(rows)}", file=sys.stderr)
    return rows


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "instruments.csv")
    existing = (pd.read_csv(path, dtype=str, keep_default_na=False) if path.exists()
                else pd.DataFrame(columns=COLUMNS))
    existing = existing.reindex(columns=COLUMNS, fill_value="")
    existing.loc[existing["include"] == "", "include"] = "yes"

    con = db.connect()
    known = db.load_isin_map(con)
    for _, r in existing[existing["isin"] != ""].iterrows():  # matches made before finance.db existed
        if r["isin"] not in known:
            db.save_isin(con, r["isin"], r["ticker"], r["name"])

    found = pd.DataFrame(etfs_from_skat(con) + copenhagen_funds_and_shares() + share_rows())
    found = found.reindex(columns=COLUMNS, fill_value="").fillna("").drop_duplicates("ticker")
    # Focus is what is known to be on SKAT's positive list (the ETFs) plus shares.
    # Copenhagen funds are listed but switched off: set include=yes for those you want.
    found["include"] = found["type"].map(lambda t: "yes" if t in ("ETF", "Share") else "no")
    new = found[~found["ticker"].isin(existing["ticker"])]

    merged = pd.concat([existing, new], ignore_index=True)
    merged.to_csv(path, index=False)
    print(f"{path}: kept {len(existing)} existing rows, added {len(new)} new "
          f"({(merged['include'] == 'yes').sum()} of {len(merged)} included)", file=sys.stderr)


if __name__ == "__main__":
    main()
