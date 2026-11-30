"""Paths and the few constants the report depends on. Data never lives in the repo."""
from __future__ import annotations

import os
from pathlib import Path

WINDOW_START = "2016-01-04"  # first day Alpaca serves (PROBE.md section 1)
LO_SLACK_DAYS = 60           # list_date is the first snapshot that saw the symbol, a late bound: allow bars this much earlier
HI_SLACK_DAYS = 5            # delist_date is a later bound on the last trade; bars a few days past it still belong to the row (same as mich_bars.eras)
LONG_GAP_SESSIONS = 60       # a missing run at least this long is a dormant ticker (about 3 months), not a hole
EXACT_DATE_BASES = ("form25_effective_date", "nasdaq_status_updates")


def data_dir() -> Path:
    return Path(os.environ.get("MICH_DATA_DIR", Path.home() / "data" / "mich" / "nasdaq"))


def out_dir_data() -> Path:
    """Machine-readable results (csv/json)."""
    return data_dir() / "reports" / "completeness"


def out_dir_user() -> Path:
    """Where the markdown and its long CSV lists go (Michael reads it on his phone)."""
    return Path(os.environ.get("MICH_REPORT_DIR", Path.home() / "bot-work" / "default"))
