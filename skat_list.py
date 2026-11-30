#!/usr/bin/env python
"""List everything on SKAT's positive list, grouped by focus area, best 1-year return first.

Reads investments.csv (written by fetch_investments.py) - no network requests.
Writes skat_list.csv, skat_list.xlsx (same rows, for spreadsheets) and skat_list.html.

Focus area is guessed from the fund name: a sector/theme if the name has one
(Tech, Healthcare, ...), otherwise the region (Global, USA, Europe, ...).
Return is the last 12 months measured in DKK, dividends included.

Usage: python skat_list.py [investments.csv]
"""
import json
import re
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent

# First match wins, so the order matters ("Medical Robotics" is Healthcare, not Tech).
THEMES = [
    ("Other", r"t-bill|\bbond|treasur|factorfx|multi-asset"),
    ("Healthcare", r"health|pharma|biotech|medical|ageing|genom"),
    ("Clean energy & environment", r"clean|new energy|sustainable energy|solar|\bwind\b|hydrogen|batter|lithium|"
                                   r"bioenergy|energy storage|electrification|power infrastructure|environmental|"
                                   r"\bwater\b"),
    ("Mobility", r"mobility|electric vehicle|automo"),
    ("Tech", r"artificial intelligence|\bai\b|robot|semiconductor|memory|\bchips\b|cyber|cloud|quantum|big data"),
    ("Defence & space", r"defen[cs]e|aerospace|\bspace\b|drone"),
    ("Crypto & blockchain", r"crypto|blockchain|bitcoin"),
    ("Energy (oil, gas, nuclear)", r"energy|\boil\b|uranium|nuclear|midstream"),
    ("Metals & mining", r"\bgold\b|\bsilver\b|miner|mining|metals|rare earth|copper|materials|basic resources|"
                        r"natural resources|chemicals"),
    ("Financials", r"financ|\bbanks?\b|insurance|private equity"),
    ("Real estate & infrastructure", r"real estate|property|\breit|infrastructure|smart city"),
    ("Consumer", r"consumer|luxury|\bretail\b|ecommerce|food & beverage|travel|leisure|household"),
    ("Agriculture & food", r"agri|\bfood|timber|forestry"),
    ("Industrials", r"industrial|construction"),
    ("Utilities", r"utilit"),
    ("Communication & media", r"communication|telecom|\bmedia\b|gaming|entertainment"),
    ("Tech", r"technolog|\btech\b|tecdax|digital|nasdaq.?100|metaverse|photonics"),
]
# Regions the name-based guess in instruments.csv left as "?".
REGION_FIXES = [
    (r"world|global|glbl", "Global"),
    (r"greece|\batx\b|\bomx|dax\b|\beuro\b", "Europe"),
    (r"far east|\bpac\b|australia", "Asia-Pacific"),
    (r"s&p|russell|rising dividend", "USA"),
    (r"\bbic\b", "Emerging markets"),
    (r"\bcsi\b", "China"),
]
REGION_NAMES = {"Global": "Global", "USA": "USA", "Europe": "Europe", "Emerging": "Emerging markets",
                "Asia": "Asia-Pacific"}
ORDER = ["Global", "USA", "Europe", "Japan", "China", "Asia-Pacific", "Emerging markets",
         "Tech", "Healthcare", "Financials", "Energy (oil, gas, nuclear)", "Clean energy & environment",
         "Metals & mining", "Industrials", "Defence & space", "Consumer", "Communication & media", "Utilities",
         "Real estate & infrastructure", "Mobility", "Agriculture & food", "Crypto & blockchain", "Other"]

COLUMNS = ["focus", "name", "ticker", "isin", "country", "currency", "distribution", "fee_pct", "tech_pct",
           "return_12m_dkk_pct", "return_3y_dkk_pct", "volatility_1y_pct", "price_date"]


def focus_area(name, region, country):
    n = re.sub(r"global x|industrial average|infrastructure capital", "", name.lower())
    for label, pattern in THEMES:
        if re.search(pattern, n):
            return label
    if re.search(r"titans|\bttn\b", n):
        return "Global"
    if country in ("Japan", "China"):
        return country
    if region in REGION_NAMES:
        return REGION_NAMES[region]
    for pattern, label in REGION_FIXES:
        if re.search(pattern, n):
            return label
    return "Other"


def build(src):
    df = pd.read_csv(src)
    df = df[df["skat_positive_list"].fillna("").str.startswith("Yes")].copy()
    df["country"] = df["single_country"].where(df["single_country"] != "?")
    df["focus"] = [focus_area(n, r, c) for n, r, c in zip(df["name"], df["region"], df["country"])]
    df["_order"] = df["focus"].map(ORDER.index)
    df = df.sort_values(["_order", "return_12m_dkk_pct", "name"], ascending=[True, False, True],
                        na_position="last")
    return df[COLUMNS].reset_index(drop=True)


def write_html(df, dst):
    rows = json.loads(df.to_json(orient="values"))  # NaN -> null
    payload = json.dumps({"columns": COLUMNS, "rows": rows, "priced": df["price_date"].max()},
                         ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    dst.write_text(PAGE.replace("__DATA__", payload), encoding="utf-8")


PAGE = r"""<title>SKAT positive list ETFs</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Sans+Condensed:wght@600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>
/* Layout: a fund fact sheet. Short header, sticky strip of focus areas, then one ruled table per focus area. */
:root {
  --paper: #f5f7f8; --panel: #ffffff; --ink: #16242c; --muted: #5a6b75; --rule: #d5dde2;
  --accent: #0b5d7a; --accent-soft: #dcebf1; --gain: #0f7a4d; --loss: #b3372c; --track: #e6ebee;
  --display: "IBM Plex Sans Condensed", "Arial Narrow", sans-serif;
  --body: "IBM Plex Sans", system-ui, sans-serif;
  --data: "IBM Plex Mono", ui-monospace, Menlo, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --paper: #10181d; --panel: #172228; --ink: #e4ecef; --muted: #93a4ad; --rule: #2b3a42;
  --accent: #6cc3e0; --accent-soft: #1d3540; --gain: #55c592; --loss: #f0857a; --track: #24323a; color-scheme: dark } }
:root[data-theme="dark"] {
  --paper: #10181d; --panel: #172228; --ink: #e4ecef; --muted: #93a4ad; --rule: #2b3a42;
  --accent: #6cc3e0; --accent-soft: #1d3540; --gain: #55c592; --loss: #f0857a; --track: #24323a; color-scheme: dark }

body { background: var(--paper); color: var(--ink); font: 0.9375rem/1.5 var(--body); }
body::before { content: ""; position: fixed; inset: 0 0 auto; height: env(safe-area-inset-top, 0px); z-index: 10; background: var(--paper); }
.wrap { max-width: 72rem; margin: 0 auto; padding-block: 2rem 4rem;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  display: flex; flex-direction: column; gap: 1.5rem; }
h1 { font: 600 2rem/1.15 var(--display); margin: 0; text-wrap: balance; }
.lede { margin: 0.5rem 0 0; color: var(--muted); max-width: 65ch; }
.bar { position: sticky; top: env(safe-area-inset-top, 0px); z-index: 5; background: var(--paper);
  border-bottom: 1px solid var(--rule); padding-block: 0.6rem; display: flex; flex-direction: column; gap: 0.6rem; }
#q { font: inherit; color: var(--ink); background: var(--panel); border: 1px solid var(--rule); border-radius: 4px;
  padding: 0.45rem 0.7rem; width: 100%; max-width: 24rem; box-sizing: border-box; }
#q:focus-visible, .chips a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.chips { display: flex; gap: 0.4rem; overflow-x: auto; padding-bottom: 2px; }
.chips a { flex: none; text-decoration: none; color: var(--ink); background: var(--panel); border: 1px solid var(--rule);
  border-radius: 999px; padding: 0.15rem 0.7rem; font-size: 0.8125rem; white-space: nowrap; }
.chips a:hover { background: var(--accent-soft); border-color: var(--accent); }
.chips a span { color: var(--muted); font-family: var(--data); font-size: 0.75rem; margin-left: 0.3rem; }
section { scroll-margin-top: 7.5rem; display: flex; flex-direction: column; gap: 0.5rem; min-width: 0; }
.head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.25rem 1rem; border-bottom: 2px solid var(--ink); padding-bottom: 0.3rem; }
h2 { font: 600 1.35rem/1.2 var(--display); margin: 0; }
.head p { margin: 0; color: var(--muted); font-size: 0.8125rem; }
.scroll { overflow-x: auto; background: var(--panel); border: 1px solid var(--rule); }
table { border-collapse: collapse; width: 100%; font-size: 0.875rem; }
th { text-align: left; font-weight: 500; font-size: 0.6875rem; letter-spacing: 0.06em; text-transform: uppercase;
  color: var(--muted); padding: 0.5rem 0.75rem; border-bottom: 1px solid var(--rule); white-space: nowrap; }
td { padding: 0.45rem 0.75rem; border-bottom: 1px solid var(--rule); vertical-align: top; }
tr:last-child td { border-bottom: 0; }
th.n, td.n { text-align: right; }
td.n, td.id { font-family: var(--data); font-size: 0.8125rem; font-variant-numeric: tabular-nums; white-space: nowrap; }
td.name { min-width: 15rem; }
td.name small { display: block; color: var(--muted); font-family: var(--data); font-size: 0.75rem; }
td.ret { font-weight: 500; }
.gain { color: var(--gain); } .loss { color: var(--loss); } .none { color: var(--muted); }
.meter { display: inline-block; position: relative; width: 4rem; height: 0.5rem; background: var(--track); margin-left: 0.6rem; vertical-align: middle; }
.meter::after { content: ""; position: absolute; left: 50%; top: -2px; bottom: -2px; width: 1px; background: var(--muted); }
.meter i { position: absolute; top: 0; bottom: 0; }
.meter i.gain { left: 50%; background: var(--gain); } .meter i.loss { right: 50%; background: var(--loss); }
footer { color: var(--muted); font-size: 0.8125rem; max-width: 65ch; }
#empty { color: var(--muted); }
</style>

<div class="wrap">
  <header>
    <h1>ETFs on SKAT's positive list</h1>
    <p class="lede" id="lede"></p>
  </header>
  <div class="bar">
    <input id="q" type="search" placeholder="Filter by name, ticker or ISIN" aria-label="Filter by name, ticker or ISIN">
    <nav class="chips" id="chips" aria-label="Focus areas"></nav>
  </div>
  <main id="main" style="display:flex;flex-direction:column;gap:2rem;min-width:0"></main>
  <p id="empty" hidden>No funds match that filter.</p>
  <footer>
    Returns are for the last 12 months and the last 3 years, measured in DKK with dividends reinvested, from Yahoo Finance prices.
    A dash means the fund is less than a year old. Focus area is guessed from the fund name, so check a fund before relying on its group.
    Funds on SKAT's list (aktiebaserede investeringsselskaber) are taxed as share income.
  </footer>
</div>

<script>
const DATA = __DATA__;
const C = Object.fromEntries(DATA.columns.map((c, i) => [c, i]));
const esc = s => String(s ?? "").replace(/[&<>"]/g, ch => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[ch]));
const num = (v, d = 1) => v == null ? '<span class="none">–</span>' : v.toFixed(d);
const signed = v => v == null ? '<span class="none">–</span>'
  : `<span class="${v < 0 ? "loss" : "gain"}">${v > 0 ? "+" : ""}${v.toFixed(1)}</span>`;
const maxAbs = Math.max(...DATA.rows.map(r => Math.abs(r[C.return_12m_dkk_pct] ?? 0)));
const meter = v => v == null ? '<span class="meter"></span>'
  : `<span class="meter"><i class="${v < 0 ? "loss" : "gain"}" style="width:${(Math.abs(v) / maxAbs * 50).toFixed(1)}%"></i></span>`;
const slug = s => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const median = a => { const s = [...a].sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

function render(filter) {
  const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
  const groups = new Map();
  for (const r of DATA.rows) {
    const hay = `${r[C.name]} ${r[C.ticker]} ${r[C.isin]}`.toLowerCase();
    if (!words.every(w => hay.includes(w))) continue;
    if (!groups.has(r[C.focus])) groups.set(r[C.focus], []);
    groups.get(r[C.focus]).push(r);
  }
  document.getElementById("chips").innerHTML = [...groups].map(([g, rows]) =>
    `<a href="#${slug(g)}">${esc(g)}<span>${rows.length}</span></a>`).join("");
  document.getElementById("main").innerHTML = [...groups].map(([g, rows]) => {
    const rets = rows.map(r => r[C.return_12m_dkk_pct]).filter(v => v != null);
    const mid = rets.length ? `median 1-year return ${signed(median(rets))} %` : "no 1-year returns yet";
    return `<section id="${slug(g)}"><div class="head"><h2>${esc(g)}</h2><p>${rows.length} funds, ${mid}</p></div>
      <div class="scroll"><table><thead><tr><th>Fund</th><th class="n">1 year, DKK %</th><th class="n">3 years %</th>
      <th class="n">Volatility %</th><th class="n">Fee %</th><th class="n">Tech %</th><th>Country</th><th>Payout</th><th>ISIN</th></tr></thead><tbody>` +
      rows.map(r => `<tr><td class="name">${esc(r[C.name])}<small>${esc(r[C.ticker])} · ${esc(r[C.currency])}</small></td>
        <td class="n ret">${signed(r[C.return_12m_dkk_pct])}${meter(r[C.return_12m_dkk_pct])}</td>
        <td class="n">${signed(r[C.return_3y_dkk_pct])}</td><td class="n">${num(r[C.volatility_1y_pct])}</td>
        <td class="n">${num(r[C.fee_pct], 2)}</td><td class="n">${num(r[C.tech_pct], 0)}</td>
        <td>${esc(r[C.country])}</td><td>${esc(r[C.distribution])}</td><td class="id">${esc(r[C.isin])}</td></tr>`).join("") +
      `</tbody></table></div></section>`;
  }).join("");
  document.getElementById("empty").hidden = groups.size > 0;
}
document.getElementById("lede").textContent =
  `${DATA.rows.length} ETFs registered with SKAT for 2026, grouped by focus area. Within each group the best ` +
  `return over the last year comes first. Prices as of ${DATA.priced}.`;
const q = document.getElementById("q");
q.addEventListener("input", () => render(q.value));
render(q.value);
</script>
"""


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "investments.csv"
    df = build(src)
    df.to_csv(HERE / "skat_list.csv", index=False)
    df.to_excel(HERE / "skat_list.xlsx", index=False, sheet_name="SKAT list", freeze_panes=(1, 0))
    write_html(df, HERE / "skat_list.html")
    counts = df.groupby("focus", sort=False).size()
    print(f"{len(df)} funds in {len(counts)} focus areas -> skat_list.csv, skat_list.xlsx, skat_list.html")
    print(counts.to_string())


if __name__ == "__main__":
    main()
