"""What we keep: one parquet file per Yahoo symbol (`bars/ESH27.CME.parquet`, `bars/ES=F.parquet`), a catalogue of every symbol
tried, and two combined files built from them (`contract_bars.parquet`, `front_bars.parquet`).

Rules:
  * a bar is never lost: a refresh replaces the dates Yahoo serves again (Yahoo corrects bars) and keeps the dates it no longer
    serves (it drops old bars);
  * every write is atomic and only if the bytes changed, so a re-run of the same data changes no file;
  * the per-symbol files are written the moment a symbol is fetched, so a stopped run loses nothing.

Columns: our_symbol, yahoo_symbol, contract ('ESH27' or 'ES=F'), expiry_month ('2027-03', empty for a front series), kind
('contract'|'front'), date, source ('yahoo'), open, high, low, close, volume, flag.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ..atomic import write_bytes
from . import contracts
from .parse import flag_bars

SCHEMA = pa.schema([
    ("our_symbol", pa.string()), ("yahoo_symbol", pa.string()), ("contract", pa.string()), ("expiry_month", pa.string()),
    ("kind", pa.string()), ("date", pa.string()), ("source", pa.string()),
    ("open", pa.float64()), ("high", pa.float64()), ("low", pa.float64()), ("close", pa.float64()), ("volume", pa.float64()),
    ("flag", pa.string()),
])
SOURCE = "yahoo"
CATALOGUE_SCHEMA = 1


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.bars_dir = self.root / "bars"

    # ---- paths
    def bar_path(self, yahoo_symbol: str) -> Path:
        if "/" in yahoo_symbol or yahoo_symbol.startswith("."):
            raise ValueError(f"bad symbol {yahoo_symbol!r}")
        return self.bars_dir / f"{yahoo_symbol}.parquet"

    @property
    def catalogue_path(self) -> Path:
        return self.root / "catalogue.json"

    # ---- bars of one symbol
    def load(self, yahoo_symbol: str) -> list[dict]:
        try:
            t = pq.read_table(self.bar_path(yahoo_symbol))
        except FileNotFoundError:
            return []
        return t.to_pylist()

    def save(self, our_symbol: str, yahoo_symbol: str, new_bars: list[dict]) -> tuple[list[dict], bool]:
        """Merge `new_bars` into what is stored for `yahoo_symbol`; returns (all bars, file changed)."""
        code, _ = contracts.split_symbol(yahoo_symbol)
        front = contracts.is_front(yahoo_symbol)
        by_date = {b["date"]: b for b in self.load(yahoo_symbol)}
        for b in new_bars:
            by_date[b["date"]] = b
        rows = []
        for d in sorted(by_date):
            b = by_date[d]
            rows.append({"our_symbol": our_symbol, "yahoo_symbol": yahoo_symbol, "contract": code,
                         "expiry_month": "" if front else contracts.expiry_month(code),
                         "kind": "front" if front else "contract", "date": d, "source": SOURCE,
                         "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"], "volume": b["volume"],
                         "flag": b.get("flag", "")})
        flag_bars(rows)                              # flags always follow the merged prices
        changed = write_bytes(self.bar_path(yahoo_symbol), to_parquet_bytes(rows))
        return rows, changed

    def reflag_all(self) -> int:
        """Recompute the flags of every stored file (after the rules changed). Returns how many files changed."""
        changed = 0
        for p in sorted(self.bars_dir.glob("*.parquet")):
            rows = pq.read_table(p, schema=SCHEMA).to_pylist()
            flag_bars(rows)
            changed += write_bytes(p, to_parquet_bytes(rows))
        return changed

    # ---- catalogue
    def load_catalogue(self) -> dict:
        try:
            d = json.loads(self.catalogue_path.read_text())
        except (OSError, ValueError):
            d = {}
        d.setdefault("schema", CATALOGUE_SCHEMA)
        d.setdefault("symbols", {})
        return d

    def save_catalogue(self, cat: dict) -> bool:
        return write_bytes(self.catalogue_path, (json.dumps(cat, indent=1, sort_keys=True) + "\n").encode())

    # ---- combined files
    def build_combined(self) -> dict[str, int]:
        """contract_bars.parquet and front_bars.parquet from the per-symbol files. Returns the row counts."""
        counts = {}
        for kind, name in (("contract", "contract_bars.parquet"), ("front", "front_bars.parquet")):
            tables = []
            for p in sorted(self.bars_dir.glob("*.parquet")):
                is_front = p.stem.endswith("=F")
                if is_front == (kind == "front"):
                    tables.append(pq.read_table(p, schema=SCHEMA))
            table = pa.concat_tables(tables) if tables else SCHEMA.empty_table()
            table = table.sort_by([("our_symbol", "ascending"), ("contract", "ascending"), ("date", "ascending")])
            write_bytes(self.root / name, table_bytes(table))
            counts[kind] = table.num_rows
        return counts


def to_parquet_bytes(rows: list[dict]) -> bytes:
    cols = {f.name: [r[f.name] for r in rows] for f in SCHEMA}
    return table_bytes(pa.table(cols, schema=SCHEMA))


def table_bytes(table: pa.Table) -> bytes:
    sink = io.BytesIO()
    pq.write_table(table, sink, compression="zstd")
    return sink.getvalue()
