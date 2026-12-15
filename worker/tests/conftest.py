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


# ---- QQQ ------------------------------------------------------------------------------------------------------------------------
def qqq_real_dir() -> Path | None:
    """The real QQQ options data (per-session parquet, citronix's schema): $MICH_OPTIONS_DIR/QQQ or ~/data/mich/options/QQQ. None until it is ingested."""
    for c in (os.environ.get("MICH_OPTIONS_DIR", ""), str(Path.home() / "data/mich/options")):
        if c and (Path(c) / "QQQ").is_dir() and any((Path(c) / "QQQ").glob("*.parquet")):
            return Path(c) / "QQQ"
    return None


def qqq_synthetic_dir() -> Path | None:
    """citronix's synthetic QQQ_2024 set: for plumbing tests ONLY (it is made up; nothing built on it is ever served or shown)."""
    d = fixtures_dir()
    p = d / "expanded_options_data" / "QQQ_2024" if d else None
    return p if p and p.is_dir() and any(p.glob("*.parquet")) else None


needs_qqq_real = pytest.mark.skipif(qqq_real_dir() is None or fixtures_dir() is None, reason="no real QQQ data at ~/data/mich/options/QQQ yet")
needs_qqq_synthetic = pytest.mark.skipif(qqq_synthetic_dir() is None, reason="citronix's synthetic QQQ_2024 set not found")


def make_mini_qqq(dest: Path, sessions: int = 90) -> Path:
    """Plumbing data: the first `sessions` days of the synthetic QQQ_2024 set moved back 52 weeks (so every date is still the same weekday and the
    expiries are still 20-55 days out) into 2023, where the worker's own real-data rule (nothing past 2023) accepts it. Made up; tests only."""
    import pandas as pd
    from datetime import timedelta
    src = qqq_synthetic_dir()
    assert src is not None
    dest.mkdir(parents=True, exist_ok=True)
    shift = timedelta(days=364)
    for f in sorted(src.glob("*.parquet"))[:sessions]:
        df = pd.read_parquet(f)
        day = pd.Timestamp(f.stem).date() - shift
        df["expiration_date"] = [(pd.Timestamp(e).date() - shift).isoformat() for e in df["expiration_date"]]
        for col in ("snapshot_timestamp", "available_at"):
            df[col] = df[col] - pd.Timedelta(days=364)
        df["occ_symbol"] = [f"QQQ{pd.Timestamp(e):%y%m%d}{t[0].upper()}{int(round(k * 1000)):08d}" for e, t, k in zip(df["expiration_date"], df["option_type"], df["strike"])]
        df.to_parquet(dest / f"{day.isoformat()}.parquet", index=False)
    return dest
