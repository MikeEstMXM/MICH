"""Paths and secrets. Data never lives in the repo; secrets are read from 600 env files and never printed."""
from __future__ import annotations

import os
from pathlib import Path

ALPACA_DEFAULT_DATA_URL = "https://data.alpaca.markets"
TIINGO_BASE = "https://api.tiingo.com"
USER_AGENT = "harmlab-mich research gossip-bot.system920@passfwd.com"


def data_dir() -> Path:
    return Path(os.environ.get("MICH_DATA_DIR", Path.home() / "data" / "mich" / "nasdaq"))


def raw_dir() -> Path:
    return data_dir() / "raw_api"


def reports_dir() -> Path:
    d = data_dir() / "reports" / "crosscheck"
    d.mkdir(parents=True, exist_ok=True)
    return d


def universe_path() -> Path:
    return data_dir() / "universe" / "universe.parquet"


def secrets_dir() -> Path:
    return Path(os.environ.get("MICH_SECRETS_DIR", Path.home() / "data" / "mich" / "secrets"))


def load_env(name: str) -> dict[str, str]:
    """Parse KEY=VALUE lines of secrets/<name>.env. Values are returned, never logged."""
    out: dict[str, str] = {}
    for line in (secrets_dir() / f"{name}.env").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip("'\"")
    return out
