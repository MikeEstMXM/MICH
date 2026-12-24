"""Settings, read once from the environment. No secrets are involved: the app only reads public-derived data."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from .access import AccessSettings, ConfigError

log = logging.getLogger("mich.api")


def _access_from_env() -> AccessSettings | None:
    """A typo in the private section's settings must not take the public simulator down: log it, and the options routes
    answer 503 (they never open without a valid check)."""
    try:
        return AccessSettings.from_env()
    except ConfigError as e:
        log.error("options section disabled, bad Access settings: %s", e)
        return None


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path(os.environ.get("MICH_DATA_DIR", "/data/mich/nasdaq"))
    index_dir: Path = Path(os.environ.get("MICH_INDEX_DIR", "/data/mich/sp500"))  # index membership tables (optional)
    cache_dir: Path = Path(os.environ.get("MICH_CACHE_DIR", "/tmp/mich-sim-cache"))
    # public-exposure limits
    max_holdings: int = 50
    compute_timeout_s: float = float(os.environ.get("MICH_COMPUTE_TIMEOUT_S", "10"))
    max_concurrent_runs: int = _int("MICH_MAX_CONCURRENT_RUNS", 3)
    run_rate_burst: int = _int("MICH_RUN_RATE_BURST", 10)  # runs an IP can fire at once ...
    run_rate_per_min: int = _int("MICH_RUN_RATE_PER_MIN", 20)  # ... then sustain per minute
    global_run_burst: int = _int("MICH_GLOBAL_RUN_BURST", 30)  # runs the whole site will start at once ...
    global_run_per_min: int = _int("MICH_GLOBAL_RUN_PER_MIN", 240)  # ... and per minute, whoever asks
    light_rate_burst: int = _int("MICH_LIGHT_RATE_BURST", 60)
    light_rate_per_min: int = _int("MICH_LIGHT_RATE_PER_MIN", 240)
    duckdb_threads: int = _int("MICH_DUCKDB_THREADS", 4)
    duckdb_memory_limit: str = os.environ.get("MICH_DUCKDB_MEMORY", "1GB")
    busy_wait_s: float = 2.0  # how long a run waits for a free compute slot before answering 503
    result_cache_size: int = _int("MICH_RESULT_CACHE", 64)
    # private options section (/api/options/*): pre-run results (read-only mount) and the Cloudflare Access check.
    # Without CF_ACCESS_* the routes answer 503 and never serve anything; the public routes do not depend on either.
    options_dir: Path = Path(os.environ.get("MICH_OPTIONS_DIR", "/data/mich/options-results"))
    access: AccessSettings | None = field(default_factory=_access_from_env)
    # futures sentiment (/api/options/sentiment): the folder histdata/futures writes (sentiment.json), mounted read-only. No vendor key here.
    futures_dir: Path = Path(os.environ.get("MICH_FUTURES_DIR", "/data/mich/futures"))
    # paper trading hand-off (/api/options/paper*): the trader's spool directory (public/ read-only, inbox/ writable). Unset = 503.
    paper_dir: Path | None = field(default_factory=lambda: Path(os.environ["MICH_PAPER_DIR"]) if os.environ.get("MICH_PAPER_DIR") else None)
    # strategy composer: saved strategies (SQLite) and the link to the options worker. Unset = those routes answer 503; preview and templates need neither.
    composer_dir: Path | None = field(default_factory=lambda: Path(os.environ["MICH_COMPOSER_DIR"]) if os.environ.get("MICH_COMPOSER_DIR") else None)
    worker_url: str | None = field(default_factory=lambda: os.environ.get("MICH_WORKER_URL") or None)
