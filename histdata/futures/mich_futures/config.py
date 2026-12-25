"""Paths and settings. Everything can be moved with an environment variable (tests use scratch folders)."""
from __future__ import annotations

import os
from pathlib import Path

WINDOW_DAYS = 380           # how far back we ask the vendor (its free window is 365 days)
MIN_SYMBOLS = 20            # the vendor's own floor for a futures day; fewer in a refresh = partial build, refuse it
CFTC_SINCE_DAYS = 1500      # about four years of weekly reports (we need 156)
CFTC_WINDOW = 156           # reports in the positioning percentile
CHART_MAX = 252             # closes sent per market for the small chart


def data_root() -> Path:
    return Path(os.environ.get("MICH_ROOT", Path.home() / "data" / "mich"))


def out_dir() -> Path:
    return Path(os.environ.get("MICH_FUTURES_DIR", data_root() / "futures"))


def status_dir() -> Path:
    return Path(os.environ.get("MICH_STATUS_DIR", data_root() / "status"))


def env_file() -> Path:
    return Path(os.environ.get("MARKETPARQUET_ENV", Path.home() / "sysop" / "secrets" / "marketparquet.env"))


def finz_env_file() -> Path:
    return Path(os.environ.get("FINZDATA_ENV", Path.home() / "sysop" / "secrets" / "finzdata.env"))


def finz_dir() -> Path:
    """FinzData's contract bars, as received and kept (never deleted when the vendor's 30-day window moves on)."""
    return out_dir() / "finzdata"


def prices_dir() -> Path:
    """What the API reads for the price board: `board.json`, written last, and one folder per version with a file per market."""
    return out_dir() / "prices"
