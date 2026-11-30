#!/bin/sh
# Monthly refresh: fetch fresh prices, rebuild the lists, commit investments.csv and push.
# The push makes GitHub rebuild the Pages site (.github/workflows/pages.yml).
# Stops without committing if Yahoo refused so much that the result is too thin (ci_check.py).
set -e
cd "$(dirname "$0")"
python3 fetch_investments.py --max-age 7
python3 skat_list.py
python3 ci_check.py
git add investments.csv
git diff --cached --quiet || git commit -q -m "Data refresh $(date +%F)"
git push -q
