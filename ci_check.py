#!/usr/bin/env python
"""Used by the Pages workflow and refresh.sh: refuse to publish a page where most funds have no return."""
import sys

import pandas as pd

MIN_SHARE = 0.8

df = pd.read_csv("skat_list.csv")
share = df["return_12m_dkk_pct"].notna().mean()
print(f"{len(df)} funds, {share:.0%} with a 1-year return")
if len(df) < 100 or share < MIN_SHARE:
    sys.exit(f"Too little data to publish (need {MIN_SHARE:.0%}); Yahoo probably refused the requests.")
