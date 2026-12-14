from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CANDIDATES = [os.environ.get("CITRONIX_FIXTURES", ""), "/app/citronix/options_backtester/fixtures",
              str(Path.home() / "code/MikeEstMXM/citronix-f1/options_backtester/fixtures")]


def fixtures_dir() -> Path | None:
    for c in CANDIDATES:
        if c and (Path(c) / "options_data" / "SPY").is_dir() and (Path(c) / "DGS3MO.csv").is_file():
            return Path(c)
    return None


needs_data = pytest.mark.skipif(fixtures_dir() is None, reason="citronix options data (fixtures/) not found: set CITRONIX_FIXTURES")


@pytest.fixture(scope="session")
def real_store():
    from options_backtester.runner import historical_engine as he
    d = fixtures_dir()
    if d is None:
        pytest.skip("no options data")
    return he.HistoricalDataStore(d / "options_data" / "SPY")
