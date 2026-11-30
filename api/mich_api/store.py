"""Read-only access to the bar Parquet files through DuckDB. Everything the API knows about prices comes through here.

Only the letter partitions of the requested symbols are opened and rows are filtered on symbol and date, so a 20-stock
5-year query reads about 0.1 s. Parameters are always bound, never formatted into SQL; the only strings that become file
paths are single letters A-Z taken from validated symbols.
"""
from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

import duckdb

from mich_engine import Bar, SecurityData

from .catalog import Security
from .config import Settings


class BarStore:
    def __init__(self, settings: Settings):
        self._dir = settings.data_dir / "bars"
        self._con = duckdb.connect(":memory:")
        self._con.execute(f"set threads={int(settings.duckdb_threads)}")
        self._con.execute(f"set memory_limit='{settings.duckdb_memory_limit}'")
        self._con.execute("set lock_configuration=true")
        self._lock = threading.Lock()  # cursor creation only; cursors then run in parallel

    def _files(self, adjustment: str, symbols: set[str]) -> list[str]:
        letters = sorted({s[0] for s in symbols})
        out = []
        for L in letters:
            if not ("A" <= L <= "Z"):
                raise ValueError("bad symbol")
            out.extend(str(p) for p in (self._dir / f"adjustment={adjustment}" / f"letter={L}").glob("*.parquet"))
        return out

    def _cursor(self):
        with self._lock:
            return self._con.cursor()

    def load(self, securities: list[Security], start: date, end: date) -> tuple[dict[str, SecurityData], set[str]]:
        """Adjusted bars of each security's life inside [start, end].
        Returns (id -> SecurityData, ids whose adjusted prices are not positive inside the window)."""
        wanted: dict[str, list[Security]] = {}
        for s in securities:
            wanted.setdefault(s.symbol, []).append(s)
        lo = min(max(s.first_trade, start) for s in securities)
        hi = max(min(s.last_trade, end) for s in securities)
        files = self._files("all", set(wanted))
        rows = self._cursor().execute(
            "select symbol, date, open, high, low, close from read_parquet(?, hive_partitioning=false) "
            "where symbol in (select unnest(?)) and date between ? and ?",
            [files, sorted(wanted), lo, hi]).fetchall() if files else []
        out: dict[str, SecurityData] = {}
        for s in securities:
            out[s.id] = SecurityData(id=s.id, symbol=s.symbol, name=s.name, bars={}, first_date=s.first_trade,
                                     last_date=s.last_trade, delisted=s.delisted, delist_date=s.delist_date,
                                     delist_reason=s.delist_reason)
        bad: set[str] = set()
        for sym, d, o, h, l, c in rows:
            for s in wanted[sym]:
                if s.first_trade <= d <= s.last_trade and start <= d <= end:
                    out[s.id].bars[d] = Bar(o, h, l, c)
                    if min(o, h, l, c) <= 0:
                        bad.add(s.id)
        return out, bad

    def raw_closes(self, queries: list[tuple[str, date]]) -> dict[tuple[str, date], float]:
        """Unadjusted close for (symbol, date) pairs: used only to show real prices next to the adjusted maths."""
        if not queries:
            return {}
        files = self._files("raw", {s for s, _ in queries})
        rows = self._cursor().execute(
            "select symbol, date, close from read_parquet(?, hive_partitioning=false) "
            "where symbol in (select unnest(?)) and date in (select unnest(?))",
            [files, sorted({s for s, _ in queries}), sorted({d for _, d in queries})]).fetchall()
        want = set(queries)
        return {(s, d): c for s, d, c in rows if (s, d) in want}

    def close(self) -> None:
        self._con.close()
