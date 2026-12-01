"""Paths. Data never lives in the repo."""
from __future__ import annotations

import os
from pathlib import Path

INDEX_ID = "sp500"
SPANS_FILE = "index_membership_spans.parquet"
DAILY_FILE = "index_membership_daily.parquet"
BUILD_FILE = "BUILD.json"
# the files that make up the researcher's dataset (all are kept in source/)
SOURCE_REQUIRED = ("membership.parquet", "membership_bars_symbol_map.parquet")
SOURCE_EXTRA = ("membership.csv", "membership_bars_symbol_map.csv", "missing_bars.csv", "coverage_by_year.csv",
                "counts_sample_dates.csv", "date_conflicts_vs_fja.csv", "reconciliation_wiki_vs_fja_episodes.csv",
                "ticker_alias_table.csv", "events_used_wikipedia_changes_2015-12_to_2026-11.csv", "canon_alias_code.py",
                "findings.md")
DEFAULT_SOURCE = Path.home() / "bot-work" / "researcher" / "2026-12-01-sp500-membership-data"
PENDING_FILE = Path(__file__).resolve().parent.parent / "pending_changes.csv"


def out_dir() -> Path:
    """Where the tables go (MICH_SP500_DIR). The API reads the two parquet files from here."""
    return Path(os.environ.get("MICH_SP500_DIR", Path.home() / "data" / "mich" / "sp500"))


def source_dir() -> Path:
    return out_dir() / "source"


def nasdaq_dir() -> Path:
    """The bars data folder (MICH_DATA_DIR), read only."""
    return Path(os.environ.get("MICH_DATA_DIR", Path.home() / "data" / "mich" / "nasdaq"))


OVERRIDES_FILE = Path(__file__).resolve().parent.parent / "map_overrides.csv"
