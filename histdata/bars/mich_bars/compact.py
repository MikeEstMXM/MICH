"""Compact the per-unit parts into the dataset DuckDB/pandas read: bars/adjustment=raw|all/letter=<A-Z>/part-0.parquet.

The ticker-reuse (asof) pulls go to a separate dataset, bars_asof/, with an extra `asof` column, so the main dataset stays
"one call per symbol, no asof, exactly as returned".
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import config
from .pull import ADJUSTMENTS, Journal, parts_dir, state_dir

SCHEMA = pa.schema([
    ("symbol", pa.string()), ("date", pa.date32()), ("open", pa.float64()), ("high", pa.float64()), ("low", pa.float64()),
    ("close", pa.float64()), ("volume", pa.int64()), ("trade_count", pa.int64()), ("vwap", pa.float64()),
])
SCHEMA_ASOF = SCHEMA.append(pa.field("asof", pa.string()))


def dataset_dir(dataset: str) -> Path:
    return config.bars_dir() / ("bars_asof" if dataset == "asof" else "")


def read_parts(dataset: str, adjustment: str):
    """All parts of one adjustment as a pyarrow Table (empty table if none)."""
    d = parts_dir(dataset) / f"adjustment={adjustment}"
    files = sorted(d.glob("*.parquet")) if d.exists() else []
    schema = SCHEMA_ASOF if dataset == "asof" else SCHEMA
    tables = []
    jr = Journal(state_dir() / ("journal_asof.jsonl" if dataset == "asof" else "journal.jsonl")).latest
    for f in files:
        t = pq.read_table(f).select([c for c in SCHEMA.names])
        if t.num_rows == 0:  # parts written before write_part() fixed the schema have untyped empty columns
            continue
        t = t.cast(SCHEMA)
        rec = jr.get(f"{f.stem}|{adjustment}")
        if not rec or rec["status"] != "ok":  # a stray part from a unit the journal does not call ok (old window, half-run): leave it out
            continue
        if dataset == "asof":
            t = t.append_column("asof", pa.array([rec["asof"]] * t.num_rows, pa.string()))
        tables.append(t)
    return pa.concat_tables(tables) if tables else schema.empty_table()


def compact(dataset: str = "main") -> dict:
    out = {}
    for adj in ADJUSTMENTS:
        t = read_parts(dataset, adj)
        root = dataset_dir(dataset) / f"adjustment={adj}"
        new, old = root.with_name(root.name + ".new"), root.with_name(root.name + ".old")
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir(parents=True)
        keys = ["symbol", "date"] + (["asof"] if dataset == "asof" else [])
        t = t.sort_by([(k, "ascending") for k in keys])
        letters = pc.utf8_slice_codeunits(t["symbol"], 0, 1) if t.num_rows else pa.array([], pa.string())
        for letter in sorted(set(letters.to_pylist())):
            sub = t.filter(pc.equal(letters, letter))
            d = new / f"letter={letter}"
            d.mkdir()
            pq.write_table(sub, d / "part-0.parquet", compression="zstd")
        shutil.rmtree(old, ignore_errors=True)
        if root.exists():
            root.rename(old)
        new.rename(root)
        shutil.rmtree(old, ignore_errors=True)
        out[adj] = {"rows": t.num_rows, "symbols": len(set(t["symbol"].to_pylist())) if t.num_rows else 0,
                    "bytes": sum(p.stat().st_size for p in root.rglob("*.parquet"))}
    return out
