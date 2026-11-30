"""Paths, constants and key loading. Data and secrets never live in the repo."""
from __future__ import annotations

import os
from pathlib import Path

SECRETS_ENV = "MICH_SECRETS_DIR"
REQUIRED_KEYS = ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET", "ALPACA_BASE_URL", "ALPACA_DATA_URL")


def data_dir() -> Path:
    return Path(os.environ.get("MICH_DATA_DIR", Path.home() / "data" / "mich" / "nasdaq"))


def raw_dir() -> Path:
    return data_dir() / "raw_api"


def bars_dir() -> Path:
    return data_dir() / "bars"


def secrets_dir() -> Path:
    return Path(os.environ.get(SECRETS_ENV, Path.home() / "data" / "mich" / "secrets"))


def parse_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines; ignores blanks/comments, strips optional quotes and `export `."""
    out: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k] = v
    return out


def load_alpaca_env(path: Path | None = None) -> dict[str, str]:
    """Load the Alpaca env file into a dict (NOT into os.environ). Raises naming missing keys, never values."""
    p = path or secrets_dir() / "alpaca.env"
    if not p.exists():
        raise FileNotFoundError(f"missing secrets file: {p}")
    env = parse_env_file(p)
    missing = [k for k in REQUIRED_KEYS if not env.get(k)]
    if missing:
        raise KeyError(f"{p} is missing: {', '.join(missing)}")
    return env
