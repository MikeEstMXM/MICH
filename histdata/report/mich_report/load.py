"""Readers for the Parquet files the report depends on, plus the in-memory `Bars` table.

`Bars` holds every bar as numpy arrays sorted by (symbol, day) so the per-symbol work is vectorised (25.6 M rows).
`day` is days since 1970-01-01 (int32); use `to_dates()` to print.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds

from . import config

VALID_SHAPE = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")  # same rule the bulk pull used (PROBE.md section 5)


def to_epoch_days(s) -> np.ndarray:
    """date / datetime / ISO-string column -> int32 days since epoch."""
    return (pd.to_datetime(pd.Series(s)).values.astype("datetime64[D]").astype("int64")).astype("int32")


def to_dates(days) -> pd.Series:
    return pd.to_datetime(pd.Series(np.asarray(days, dtype="float64")), unit="D")  # NaN -> NaT


@dataclass
class Bars:
    names: np.ndarray   # symbol name per code (sorted)
    sym: np.ndarray     # int32 code per bar
    day: np.ndarray     # int32 days since epoch
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray       # int64 shares

    def __len__(self) -> int:
        return len(self.day)

    @classmethod
    def from_frame(cls, df: pd.DataFrame) -> "Bars":
        """df columns: symbol, date, open, high, low, close, volume (any row order)."""
        names, codes = np.unique(df["symbol"].astype(str).to_numpy(), return_inverse=True)
        day = to_epoch_days(df["date"])
        order = np.lexsort((day, codes))
        return cls(names=names, sym=codes[order].astype("int32"), day=day[order],
                   o=df["open"].to_numpy("float64")[order], h=df["high"].to_numpy("float64")[order],
                   l=df["low"].to_numpy("float64")[order], c=df["close"].to_numpy("float64")[order],
                   v=df["volume"].to_numpy("int64")[order])


def bars_root(adj: str = "raw", asof: bool = False) -> Path:
    return config.data_dir() / "bars" / ("bars_asof" if asof else "") / f"adjustment={adj}"


def read_table(adj: str = "raw", columns=None, asof: bool = False, letter: str | None = None) -> pa.Table:
    root = bars_root(adj, asof)
    if letter:
        root = root / f"letter={letter}"
    return ds.dataset(root, format="parquet", partitioning="hive").to_table(columns=columns)


def load_bars(adj: str = "raw") -> Bars:
    """All bars of one adjustment as sorted numpy arrays (about 1.5 GB of RAM for raw)."""
    t = read_table(adj, columns=["symbol", "date", "open", "high", "low", "close", "volume"])
    sym = t.column("symbol").combine_chunks().dictionary_encode()
    names = np.array(sym.dictionary.to_pylist())
    order_names = np.argsort(names)
    remap = np.empty(len(names), dtype="int32")
    remap[order_names] = np.arange(len(names), dtype="int32")
    codes = remap[sym.indices.to_numpy(zero_copy_only=False).astype("int32")]
    d = t.column("date").combine_chunks()
    day = (d.cast(pa.int32()) if pa.types.is_date(d.type) else pc.cast(pc.cast(d, pa.date32()), pa.int32())).to_numpy(zero_copy_only=False).astype("int32")
    order = np.lexsort((day, codes))
    f = lambda col: t.column(col).to_numpy().astype("float64")[order]
    return Bars(names=names[order_names], sym=codes[order], day=day[order], o=f("open"), h=f("high"), l=f("low"), c=f("close"),
                v=t.column("volume").to_numpy().astype("int64")[order])


def load_universe() -> pd.DataFrame:
    u = pd.read_parquet(config.data_dir() / "universe" / "universe.parquet")
    u["symbol"] = u["symbol"].where(u["symbol"].isna(), u["symbol"].astype(str).str.strip().str.upper())
    for c in ("list_date", "delist_date", "first_absent_date", "last_seen_date"):
        u[c] = pd.to_datetime(u[c])
    return u


def load_calendar() -> pd.DataFrame:
    cal = pd.read_parquet(config.data_dir() / "bars" / "calendar.parquet")
    cal["date"] = pd.to_datetime(cal["date"])
    return cal


def load_run_window() -> dict:
    import json
    p = config.data_dir() / "bars" / "_state" / "run.json"
    return json.loads(p.read_text()) if p.exists() else {}


def load_manifest() -> pd.DataFrame:
    return pd.read_parquet(config.data_dir() / "bars" / "symbol_manifest.parquet")
