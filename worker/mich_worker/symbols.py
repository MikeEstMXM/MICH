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
import re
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


def dividend_window(symbol: str, directory: Path = DIVIDEND_DIR) -> tuple[date, date]:
    """The dates the file claims to be complete for: its `# covers: YYYY-MM-DD..YYYY-MM-DD` line (the window the dividends were fetched over; a quarterly payer's
    first ex-date can fall weeks after the window opens, which is not a gap). Without the line: first to last ex-date."""
    path = Path(directory) / f"{symbol}.csv"
    for line in path.read_text().splitlines():
        m = re.match(r"#\s*covers:\s*(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})", line)
        if m:
            return date.fromisoformat(m.group(1)), date.fromisoformat(m.group(2))
    divs = load_dividends(symbol, directory)
    return min(divs), max(divs)


def _checked_window(symbol: str, divs: dict[date, float], directory: Path = DIVIDEND_DIR) -> tuple[date, date]:
    """`dividend_window`, refused when it cannot be true: a declared window that does not contain the file's own ex-dates (a hand edit, a stale header)."""
    lo, hi = dividend_window(symbol, directory)
    if lo > min(divs) or hi < max(divs) or lo > hi:
        raise ValueError(f"{symbol}.csv declares it covers {lo}..{hi} but holds ex-dates {min(divs)}..{max(divs)}")
    return lo, hi


def install_dividends(symbol: str, schedule: dict[date, float]) -> None:
    """Make citronix's instrument master use `schedule` for `symbol` (its cash dividends, early-assignment checks and our benchmark all read it there)."""
    from options_backtester.instruments.master import InstrumentMaster
    spec = InstrumentMaster.get_instrument(symbol)
    InstrumentMaster.register_instrument(dataclasses.replace(spec, has_dividends=True, dividend_schedule=dict(schedule)))


def rates_csv_for(spy_store: Any) -> Path:
    return Path(spy_store.fixtures_dir).parent.parent / "DGS3MO.csv"


def build_stores(env: dict[str, str] | None = None) -> tuple[dict[str, Any], dict[str, str]]:
    """-> ({symbol: HistoricalDataStore}, {symbol: why it is not served}).

    SPY is required, as it always was: anything wrong with it raises RuntimeError and the runner does not start. Every other symbol is optional and
    isolated: a folder that is missing is simply absent; one that is there but unusable (unreadable files, another symbol's data, data past 2023,
    a window the dividend series does not cover) is reported in the second dict and left out, and SPY keeps being served. Each served non-SPY symbol
    has its dividends installed."""
    from options_backtester.runner import historical_engine as he
    env = dict(os.environ if env is None else env)
    spy = he.HistoricalDataStore()
    rates = rates_csv_for(spy)
    if not spy._rates:
        raise RuntimeError("DGS3MO.csv (the T-bill rates next to options_data/) was not found: mount the whole fixtures/ directory")
    if spy.end_date.year > LAST_REAL_YEAR:
        raise RuntimeError(f"the options data reaches {spy.end_date}: 2024+ options data is synthetic and must not be used")
    stores: dict[str, Any] = {"SPY": spy}
    problems: dict[str, str] = {}
    root = Path(env.get("MICH_OPTIONS_DIR") or DEFAULT_ROOT)
    for sym in UNDERLYINGS:
        folder = root / sym
        if sym == "SPY" or not (folder.is_dir() and any(folder.glob("*.parquet"))):
            continue
        try:
            st = store_for(folder, rates)
            check_store(sym, st, folder)
            divs = load_dividends(sym)
            covers = _checked_window(sym, divs)
            if st.start_date < covers[0]:
                raise RuntimeError(f"the data starts {st.start_date}, before the dividend series ({covers[0]}): the earlier years would have no dividends")
            if st.end_date > covers[1]:
                raise RuntimeError(f"the data ends {st.end_date}, after the dividend series ({covers[1]}): the later years would have no dividends")
            install_dividends(sym, divs)
            stores[sym] = st
        except Exception as e:  # noqa: BLE001  (one symbol's bad folder must not take SPY down)
            problems[sym] = f"{type(e).__name__}: {e}"[:300]
    return stores, problems


def check_store(symbol: str, st: Any, folder: Path) -> None:
    """Refuse a folder that is not what it is named for, or is not real data. RuntimeError."""
    import pyarrow.parquet as pq
    if st.end_date.year > LAST_REAL_YEAR:
        raise RuntimeError(f"the {symbol} options data reaches {st.end_date}: 2024+ options data is synthetic and must not be used")
    files = sorted(folder.glob("*.parquet"))
    for f in (files[0], files[-1]):
        t = pq.read_table(f, columns=["underlying_symbol", "occ_symbol"]).slice(0, 1).to_pylist()
        if not t or t[0]["underlying_symbol"] != symbol or not str(t[0]["occ_symbol"]).startswith(symbol):
            raise RuntimeError(f"{f.name} does not hold {symbol} options (it says {t[0]['underlying_symbol'] if t else 'nothing'}): wrong folder?")


def store_for(folder: Path, rates: Path):
    """A citronix store over `folder` with the shared T-bill rates read from `rates`, always: citronix looks for them two folders above the data
    (so a stray file there would otherwise be used, or none and a flat 4.5%)."""
    import pandas as pd
    from options_backtester.runner import historical_engine as he
    if not rates.is_file():
        raise RuntimeError(f"the T-bill rates file {rates} was not found")
    st = he.HistoricalDataStore(folder)
    parsed: dict[date, float] = {}
    for _, row in pd.read_csv(rates).iterrows():   # the same parse as citronix's own (DATE, DGS3MO in percent)
        try:
            parsed[date.fromisoformat(str(row["DATE"]))] = float(row["DGS3MO"]) / 100.0
        except (ValueError, TypeError):
            pass
    if not parsed:
        raise RuntimeError(f"{rates} holds no rates")
    st._rates = parsed
    return st


def describe(stores: dict[str, Any]) -> dict[str, dict]:
    """What /healthz and the API need: each served symbol's first and last real session and how many there are."""
    return {s: {"first": st.start_date.isoformat(), "last": min(st.end_date.isoformat(), DATA_LAST), "sessions": st.total_sessions} for s, st in stores.items()}
