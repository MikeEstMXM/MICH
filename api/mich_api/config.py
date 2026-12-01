"""Settings, read once from the environment. No secrets are involved: the app only reads public-derived data."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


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
