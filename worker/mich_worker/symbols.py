"""Per-symbol data for the worker: where each symbol's options live, what its dividends were, and the one data store built for each.

Layout (all read-only at run time):
  SPY   citronix's own: `$CITRONIX_HISTORICAL_DATA_DIR`, else `<citronix>/options_backtester/fixtures/options_data/SPY`. Unchanged.
  other `$MICH_OPTIONS_DIR/<SYMBOL>/` (default /data/mich/options), per-session parquet files in citronix's schema. A symbol with no such
        folder is simply not served: the API sees it missing in /healthz and says so.
  rates the T-bill series `DGS3MO.csv` that sits next to SPY's `options_data/`, shared by every symbol (citronix reads it relative to the
        data folder, which a separate folder cannot do, so it is handed over explicitly).
Dividends: SPY keeps citronix's table (its results must not move). Every other symbol reads `mich_worker/data/dividends/<SYMBOL>.csv`
(sourced and documented in docs/decisions.md; rebuilt by scripts/fetch_dividends.py) and installs it into citronix's instrument master.
Real data only: a store that reaches past 2023 holds citronix's synthetic sets and is refused.
"""
from __future__ import annotations

import csv
import dataclasses
import os
from datetime import date
from pathlib import Path
from typing import Any

from mich_composer.spec import DATA_LAST, UNDERLYINGS

DIVIDEND_DIR = Path(__file__).resolve().parent / "data" / "dividends"
DEFAULT_ROOT = "/data/mich/options"
LAST_REAL_YEAR = int(DATA_LAST[:4])


def load_dividends(symbol: str, directory: Path = DIVIDEND_DIR) -> dict[date, float]:
    """{ex-date: cash per share} from `<directory>/<symbol>.csv` (`#` lines are comments). Raises if the file is missing or malformed."""
    path = Path(directory) / f"{symbol}.csv"
    out: dict[date, float] = {}
    with path.open() as f:
        for row in csv.DictReader(line for line in f if line.strip() and not line.startswith("#")):
            d, a = date.fromisoformat(row["ex_date"]), float(row["amount"])
            if a <= 0 or d in out:
                raise ValueError(f"{path}: bad or repeated dividend row {row}")
            out[d] = a
    if not out:
        raise ValueError(f"{path}: no dividends")
    return out


def install_dividends(symbol: str, schedule: dict[date, float]) -> None:
    """Make citronix's instrument master use `schedule` for `symbol` (its cash dividends, early-assignment checks and our benchmark all read it there)."""
    from options_backtester.instruments.master import InstrumentMaster
    spec = InstrumentMaster.get_instrument(symbol)
    InstrumentMaster.register_instrument(dataclasses.replace(spec, has_dividends=True, dividend_schedule=dict(schedule)))


def rates_csv_for(spy_store: Any) -> Path:
    return Path(spy_store.fixtures_dir).parent.parent / "DGS3MO.csv"


def build_stores(env: dict[str, str] | None = None) -> dict[str, Any]:
    """{symbol: HistoricalDataStore} for every symbol with data here. SPY is required (as it always was); the others are optional.
    Also installs each non-SPY symbol's dividends. Raises RuntimeError on anything that must not be served."""
    from options_backtester.runner import historical_engine as he
    env = dict(os.environ if env is None else env)
    spy = he.HistoricalDataStore()
    rates = rates_csv_for(spy)
    if not spy._rates:
        raise RuntimeError("DGS3MO.csv (the T-bill rates next to options_data/) was not found: mount the whole fixtures/ directory")
    stores: dict[str, Any] = {"SPY": spy}
    root = Path(env.get("MICH_OPTIONS_DIR") or DEFAULT_ROOT)
    for sym in UNDERLYINGS:
        if sym == "SPY":
            continue
        folder = root / sym
        if not (folder.is_dir() and any(folder.glob("*.parquet"))):
            continue
        stores[sym] = store_for(folder, rates)
        install_dividends(sym, load_dividends(sym))
    for sym, st in stores.items():
        if st.end_date.year > LAST_REAL_YEAR:
            raise RuntimeError(f"the {sym} options data reaches {st.end_date}: 2024+ options data is synthetic and must not be used")
    return stores


def store_for(folder: Path, rates: Path):
    """A citronix store over `folder` with the shared T-bill rates loaded from `rates` (citronix would look for them next to the folder)."""
    from datetime import date as _date

    import pandas as pd
    from options_backtester.runner import historical_engine as he
    st = he.HistoricalDataStore(folder)
    if not st._rates:
        if not rates.is_file():
            raise RuntimeError(f"the T-bill rates file {rates} was not found")
        for _, row in pd.read_csv(rates).iterrows():   # the same parse as citronix's own (DATE, DGS3MO in percent)
            try:
                st._rates[_date.fromisoformat(str(row["DATE"]))] = float(row["DGS3MO"]) / 100.0
            except (ValueError, TypeError):
                pass
    return st


def describe(stores: dict[str, Any]) -> dict[str, dict]:
    """What /healthz and the API need: each served symbol's first and last real session and how many there are."""
    return {s: {"first": st.start_date.isoformat(), "last": min(st.end_date.isoformat(), DATA_LAST), "sessions": st.total_sessions} for s, st in stores.items()}
