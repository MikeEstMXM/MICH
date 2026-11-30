"""Paths and constants. Data never lives in the repo (see ../README.md)."""
from __future__ import annotations

import os
from pathlib import Path

USER_AGENT = "harmlab-mich research gossip-bot.system920@passfwd.com"

# Nasdaq Stock Market LLC / exchange filer CIKs on EDGAR
NASDAQ_EXCHANGE_CIKS = {"1354457", "1120193"}  # NASDAQ Stock Market LLC, NASDAQ Stock Market Inc
SEC_MIN_INTERVAL = 0.125  # 8 req/s, SEC limit is 10
WAYBACK_MIN_INTERVAL = 1.2
DEFAULT_MIN_INTERVAL = 0.5

FIRST_YEAR = 2001


def data_dir() -> Path:
    return Path(os.environ.get("MICH_DATA_DIR", Path.home() / "data" / "mich" / "nasdaq"))


def raw_dir() -> Path:
    return data_dir() / "raw_api"


def universe_dir() -> Path:
    d = data_dir() / "universe"
    d.mkdir(parents=True, exist_ok=True)
    return d


def reports_dir() -> Path:
    d = data_dir() / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d
