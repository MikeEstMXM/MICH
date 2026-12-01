"""Reading and updating the compacted bar datasets in place: bars/adjustment=raw|all/letter=X/part-0.parquet.

Used by the daily update. Rules:
* A letter file is only rewritten when its content changes, and always through a temp file + rename, so a reader (the
  API) sees either the old or the new file, never half of one, and a no-op re-run leaves every file (and mtime) alone.
* Temp files end in `.tmp<pid>`, so the `*.parquet` globs the API uses never match them.
* `append_rows` is idempotent: a (symbol, date) that is already stored is left as it is (a differing copy is counted as
  `revised` and reported, never silently overwritten: raw is the master).
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import config
from .compact import SCHEMA

ADJUSTMENTS = ("raw", "all")
SORT = [("symbol", "ascending"), ("date", "ascending")]


def adj_dir(adj: str) -> Path:
    return config.bars_dir() / f"adjustment={adj}"


def letters(adj: str) -> list[str]:
    return sorted(p.name.split("=", 1)[1] for p in adj_dir(adj).glob("letter=*"))


def letter_file(adj: str, letter: str) -> Path:
    return adj_dir(adj) / f"letter={letter}" / "part-0.parquet"


def read_letter(adj: str, letter: str) -> pa.Table:
    f = letter_file(adj, letter)
    if not f.exists():
        return SCHEMA.empty_table()
    return pq.read_table(f).select(SCHEMA.names).cast(SCHEMA)


def write_atomic(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    pq.write_table(table.select(SCHEMA.names).cast(SCHEMA), tmp, compression="zstd")
    tmp.replace(path)


def first_letters(table: pa.Table) -> pa.Array:
    if table.num_rows == 0:
        return pa.array([], pa.string())
    return pc.utf8_slice_codeunits(table["symbol"], 0, 1)


def last_date(adj: str = "raw") -> date | None:
    """Latest date stored in a dataset (None if empty)."""
    best = None
    for L in letters(adj):
        t = pq.read_table(letter_file(adj, L), columns=["date"])
        m = pc.max(t["date"]).as_py() if t.num_rows else None
        if m is not None and (best is None or m > best):
            best = m
    return best


def read_since(adj: str, since: date, columns: list[str] | None = None) -> pd.DataFrame:
    """All rows with date >= since (default columns: symbol, date, close, volume)."""
    cols = columns or ["symbol", "date", "close", "volume"]
    frames = []
    for L in letters(adj):
        t = pq.read_table(letter_file(adj, L), columns=cols, filters=[("date", ">=", since)])
        if t.num_rows:
            frames.append(t.to_pandas())
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=cols)


def last_bar_of(adj: str, symbols: set[str], before: date | None = None) -> pd.DataFrame:
    """The last stored bar (symbol, date, close, volume) of each given symbol, optionally on or before `before`."""
    out = []
    by_letter: dict[str, list[str]] = {}
    for s in symbols:
        by_letter.setdefault(s[:1], []).append(s)
    for L, syms in by_letter.items():
        if L not in letters(adj):
            continue
        t = pq.read_table(letter_file(adj, L), columns=["symbol", "date", "close", "volume"], filters=[("symbol", "in", syms)])
        if t.num_rows:
            df = t.to_pandas()
            if before is not None:
                df = df[df["date"] <= before]
            if len(df):
                out.append(df.sort_values(["symbol", "date"]).groupby("symbol").tail(1))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["symbol", "date", "close", "volume"])


def rows_of(adj: str, syms: set[str], columns: list[str]) -> pd.DataFrame:
    """Every stored row of the given symbols."""
    frames = []
    for L in sorted({s[:1] for s in syms}):
        if L not in letters(adj):
            continue
        t = pq.read_table(letter_file(adj, L), columns=columns, filters=[("symbol", "in", sorted(s for s in syms if s[:1] == L))])
        if t.num_rows:
            frames.append(t.to_pandas())
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=columns)


def to_table(df: pd.DataFrame) -> pa.Table:
    return pa.Table.from_pandas(df[SCHEMA.names], schema=SCHEMA, preserve_index=False) if len(df) else SCHEMA.empty_table()


def append_rows(adj: str, new: pa.Table) -> dict:
    """Add the rows of `new` whose (symbol, date) is not stored yet. Returns rows added, rows that exist with other
    values (`revised`: kept as stored), and the letters rewritten."""
    added = revised = 0
    written: list[str] = []
    if new.num_rows == 0:
        return {"rows_added": 0, "revised": 0, "letters_written": []}
    letters_new = first_letters(new)
    for L in sorted(set(letters_new.to_pylist())):
        sub = new.filter(pc.equal(letters_new, L)).select(SCHEMA.names)
        old = read_letter(adj, L)
        fresh = sub.join(old.select(["symbol", "date"]), keys=["symbol", "date"], join_type="left anti")
        both = sub.join(old.select(["symbol", "date", "close", "volume"]), keys=["symbol", "date"], join_type="inner", right_suffix="_old")
        if both.num_rows:
            d = both.to_pandas()
            revised += int(((d["close"] != d["close_old"]) | (d["volume"] != d["volume_old"])).sum())
        if fresh.num_rows == 0:
            continue
        out = pa.concat_tables([old, fresh.select(SCHEMA.names).cast(SCHEMA)]).sort_by(SORT)
        write_atomic(out, letter_file(adj, L))
        added += fresh.num_rows
        written.append(L)
    return {"rows_added": added, "revised": revised, "letters_written": written}


def _first_dates(t: pa.Table) -> dict[str, date]:
    if t.num_rows == 0:
        return {}
    g = t.select(["symbol", "date"]).group_by("symbol").aggregate([("date", "min")])
    return dict(zip(g["symbol"].to_pylist(), g["date_min"].to_pylist()))


def replace_symbols(adj: str, new: pa.Table, symbols: set[str]) -> dict:
    """Replace every stored row of `symbols` by the rows in `new` (their full history, e.g. a fresh adjustment=all pull).
    A symbol that `new` has no rows for is left alone, and so is one whose new history starts later than the stored one (Alpaca
    returns only the new ticker's bars after some reorganisations: replacing would throw the older years away; reported as
    `kept_longer`). Letters whose content does not change are not rewritten."""
    new_first = _first_dates(new)
    old_first: dict[str, date] = {}
    for L in sorted({s[:1] for s in symbols}):
        old = read_letter(adj, L)
        old_first.update({k: v for k, v in _first_dates(old).items() if k in symbols})
    todo = {s for s in symbols if s in new_first}
    kept_longer = sorted(s for s in todo if s in old_first and new_first[s] > old_first[s])
    todo -= set(kept_longer)
    changed_rows = 0
    written: list[str] = []
    for L in sorted({s[:1] for s in todo}):
        syms = pa.array(sorted(s for s in todo if s[:1] == L), pa.string())
        old = read_letter(adj, L)
        keep = old.filter(pc.invert(pc.is_in(old["symbol"], value_set=syms)))
        add = new.filter(pc.is_in(new["symbol"], value_set=syms)).select(SCHEMA.names).cast(SCHEMA)
        out = pa.concat_tables([keep, add]).sort_by(SORT)
        if out.equals(old):
            continue
        changed_rows += add.num_rows
        write_atomic(out, letter_file(adj, L))
        written.append(L)
    return {"symbols_replaced": len(todo), "symbols_without_rows": sorted(set(symbols) - todo - set(kept_longer)), "kept_longer": kept_longer,
            "letters_written": written, "rows_rewritten": changed_rows}
