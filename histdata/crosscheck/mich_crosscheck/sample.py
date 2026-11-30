"""The 30-symbol sample (20 delistings, 10 large caps)
and why each was picked. Rows are looked up in the universe by symbol + delisting year, never by security_id."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from . import config


@dataclass(frozen=True)
class Pick:
    symbol: str
    kind: str          # large_cap | merger | bankruptcy | otc_noncompliance | other
    delist_year: int | None
    why: str


SAMPLE: list[Pick] = [
    # --- mergers (7)
    Pick("WFM", "merger", 2017, "named in brief; Amazon cash-out Aug 2017"),
    Pick("XLNX", "merger", 2022, "named in brief; AMD stock deal Feb 2022; large cap"),
    Pick("BSFT", "merger", 2018, "mid-cap cash-out (Cisco) Feb 2018"),
    Pick("COUP", "merger", 2023, "software cash-out (Thoma Bravo) Feb 2023"),
    Pick("ATRI", "merger", 2024, "small cap; delisting date also in Nasdaq status updates (exact date)"),
    Pick("WBA", "merger", 2025, "large cap, take-private 2025; exact date in Nasdaq status updates"),
    Pick("EA", "merger", 2026, "latest large-cap delisting in the window; exact date in status updates"),
    # --- bankruptcy (5)
    Pick("SHLD", "bankruptcy", 2018, "named in brief; Sears Holdings Chapter 11; ticker reused later by an ETF"),
    Pick("PHII", "bankruptcy", 2019, "helicopter operator Chapter 11 2019"),
    Pick("GPOR", "bankruptcy", 2021, "energy Chapter 11 2020, delisting Feb 2021"),
    Pick("PTRA", "bankruptcy", 2023, "EV bus maker Chapter 11 2023; Form 25 date long after last snapshot"),
    Pick("TPIC", "bankruptcy", 2025, "wind-blade maker Chapter 11 2025; exact date in status updates"),
    # --- moved to OTC / non-compliance (5)
    Pick("LK", "otc_noncompliance", 2020, "named in brief; Luckin accounting fraud, Nasdaq delisting Jun 2020, traded OTC"),
    Pick("HMNY", "otc_noncompliance", 2019, "MoviePass parent, bid-price non-compliance, collapsed price"),
    Pick("UPL", "otc_noncompliance", 2019, "Ultra Petroleum, moved to OTC before bankruptcy"),
    Pick("TEUM", "otc_noncompliance", 2021, "Pareteum, restatement; non-compliance then OTC"),
    Pick("IDEX", "otc_noncompliance", 2024, "Ideanomics non-compliance; exact date in status updates"),
    # --- other (3)
    Pick("GTLS", "other", 2021, "Form 25 says voluntary but Chart moved to NYSE: bars should continue past delist_date"),
    Pick("AABA", "other", 2019, "Altaba, a liquidating fund (rule 12d2-2(a)(2)), not a merger"),
    Pick("NATH", "other", 2026, "no Form 25: delisting date comes only from Nasdaq status updates (exact)"),
    # --- large caps still active (10)
    Pick("AAPL", "large_cap", None, "mega cap; 4:1 split 2020"),
    Pick("MSFT", "large_cap", None, "mega cap; dividends"),
    Pick("NVDA", "large_cap", None, "splits 4:1 2021, 10:1 2024"),
    Pick("AMZN", "large_cap", None, "20:1 split 2022"),
    Pick("GOOGL", "large_cap", None, "universe has two eras (Google Inc -> Alphabet 2015); 2:1 2014, 20:1 2022"),
    Pick("META", "large_cap", None, "FB -> META rename 2022; tests symbol continuity"),
    Pick("TSLA", "large_cap", None, "5:1 2020, 3:1 2022"),
    Pick("AVGO", "large_cap", None, "universe has Avago era ending 2016 + Broadcom Inc; 10:1 split 2024"),
    Pick("COST", "large_cap", None, "dividend payer, special dividends"),
    Pick("NFLX", "large_cap", None, "7:1 split 2015, 10:1 2025"),
]

UNIVERSE_COLS = ["symbol", "name", "security_type", "list_date", "delist_date", "delist_reason", "delist_date_basis",
                 "status_deletion_date", "terminal_delisting", "status", "successor_symbol", "last_seen_date"]


def sample_frame(universe: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per pick with its universe facts. Delistings pick the terminal row whose delist year matches;
    large caps pick the active row (or the last row of the symbol)."""
    if universe is None:
        universe = pd.read_parquet(config.universe_path())
    rows = []
    for p in SAMPLE:
        u = universe[universe.symbol == p.symbol]
        if p.delist_year is not None:
            yr = pd.to_datetime(u.delist_date).dt.year
            u = u[(u.terminal_delisting == True) & (yr == p.delist_year)]  # noqa: E712
        else:
            act = u[u.status == "active"]
            u = act if len(act) else u
        rec = {"symbol": p.symbol, "kind": p.kind, "why": p.why, "universe_rows": len(u)}
        if len(u):
            r = u.sort_values("list_date").iloc[-1]
            for c in UNIVERSE_COLS[1:]:
                rec["u_" + c] = r.get(c)
        rows.append(rec)
    return pd.DataFrame(rows)
