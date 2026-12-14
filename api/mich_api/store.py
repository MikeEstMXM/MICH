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
        self._con.execute("set temp_directory='/tmp/duckdb'")  # the root filesystem is read-only in the container
        self._con.execute("set max_temp_directory_size='512MB'")
        try:  # only the data folder may be read; no other file, no writes
            self._con.execute(f"set allowed_directories=['{str(settings.data_dir).replace(chr(39), '')}']")
            self._con.execute("set enable_external_access=false")
        except duckdb.Error:  # older DuckDB without allowed_directories: keep going, parameters are bound anyway
            pass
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
                    if not min(o, h, l, c) > 0:  # also catches NaN
                        bad.add(s.id)
        return out, bad

    def last_close(self, symbol: str, adjustment: str = "raw") -> tuple[float, date] | None:
        """(close, date) of the latest bar of one symbol; raw = the real price the market quoted that day. None if there is none."""
        files = self._files(adjustment, {symbol})
        if not files:
            return None
        row = self._cursor().execute("select close, date from read_parquet(?, hive_partitioning=false) where symbol = ? order by date desc limit 1",
                                     [files, symbol]).fetchone()
        return (float(row[0]), row[1]) if row else None

    def close(self) -> None:
        self._con.close()
