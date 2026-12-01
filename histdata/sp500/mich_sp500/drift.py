"""Safety net for the membership file: compare our current members with Wikipedia's constituents table.

Announced index changes come from `pending_changes.csv` (entered by hand: no free machine-readable source for
announcements exists; S&P DJI publishes press releases only). Wikipedia's list is free and is updated within a day or two of
an effective date, so a difference that persists means a change we were not told about. Advisory only: a failed fetch or a
difference is a warning in the daily status, never a failure.
"""
from __future__ import annotations

import re
import urllib.request
from datetime import date

import pandas as pd

URL = "https://en.wikipedia.org/w/index.php?title=List_of_S%26P_500_companies&action=raw"
USER_AGENT = "harmlab-mich research gossip-bot.system920@passfwd.com"
MIN_EXPECTED = 480  # a parse that finds fewer symbols than this is a layout change, not a drift


def fetch_wikipedia(timeout: float = 30.0) -> str:
    req = urllib.request.Request(URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https URL
        return r.read().decode("utf-8")


def parse_constituents(wikitext: str) -> set[str]:
    """Tickers of the 'constituents' table: the first cell of each row is {{NyseSymbol|MMM}} / {{NasdaqSymbol|AAPL}} / ..."""
    i = wikitext.index('id="constituents"')
    j = wikitext.find("\n|}", i)
    return set(re.findall(r"^\|\|?\s*\{\{\s*[A-Za-z ]+\s*\|\s*([A-Z0-9.\-]+)\s*\}\}", wikitext[i:j], re.M))


def current_members(spans: pd.DataFrame, on: date) -> set[str]:
    """Tickers of every span that covers `on` (bars symbol where we hold bars, as-of ticker otherwise)."""
    s = spans[(spans["from_date"] <= on) & (spans["to_date"].isna() | (spans["to_date"] >= on))]
    return set(s["symbol"])


def check(spans: pd.DataFrame, on: date, text: str | None = None) -> dict:
    try:
        wiki = parse_constituents(text if text is not None else fetch_wikipedia())
    except Exception as e:  # noqa: BLE001 - advisory
        return {"checked": False, "error": f"{type(e).__name__}: {str(e)[:150]}"}
    if len(wiki) < MIN_EXPECTED:
        return {"checked": False, "error": f"parsed only {len(wiki)} Wikipedia tickers (page layout changed?)"}
    ours = current_members(spans, on)
    return {"checked": True, "on": on.isoformat(), "wikipedia": len(wiki), "ours": len(ours),
            "only_in_wikipedia": sorted(wiki - ours), "only_in_ours": sorted(ours - wiki)}
