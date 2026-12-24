"""SQLite store: meta, books, positions, fills, nav, runs, orders, activities, events, commands.

One writer (the trader process). The API never opens this file: it talks through inbox/ and public/ (see commands.py).
All money is stored as REAL dollars; quantities are integers (shares, contracts), signed (short < 0).
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .alpaca import is_option

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS books (
  id INTEGER PRIMARY KEY, strategy TEXT NOT NULL, label TEXT, status TEXT NOT NULL,
  settings TEXT NOT NULL, citronix_commit TEXT, amount REAL NOT NULL, cash REAL NOT NULL,
  state TEXT NOT NULL DEFAULT '{}', start_spot REAL, started_at TEXT, stopped_at TEXT, command_id TEXT,
  final_nav REAL, stop_reason TEXT);
CREATE TABLE IF NOT EXISTS positions (
  book_id INTEGER NOT NULL REFERENCES books(id), symbol TEXT NOT NULL, qty INTEGER NOT NULL,
  avg_price REAL NOT NULL, PRIMARY KEY (book_id, symbol));
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, day TEXT NOT NULL, kind TEXT NOT NULL, trigger TEXT, attempt INTEGER DEFAULT 1,
  started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, plan TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY, run_id INTEGER, phase TEXT, cid TEXT NOT NULL UNIQUE, symbol TEXT NOT NULL,
  side TEXT NOT NULL, qty INTEGER NOT NULL, intent TEXT, limit_price REAL, requests TEXT NOT NULL,
  alpaca_id TEXT, status TEXT NOT NULL, filled_qty INTEGER NOT NULL DEFAULT 0, filled_avg REAL,
  booked_qty INTEGER NOT NULL DEFAULT 0, booked_avg REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error TEXT);
CREATE TABLE IF NOT EXISTS fills (
  id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL, order_id INTEGER, run_id INTEGER, ts TEXT NOT NULL,
  symbol TEXT NOT NULL, qty INTEGER NOT NULL, price REAL NOT NULL, cash REAL NOT NULL, source TEXT NOT NULL, ref TEXT);
CREATE TABLE IF NOT EXISTS nav (
  book_id INTEGER NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, spot REAL, cash REAL, stock_value REAL,
  option_value REAL, nav REAL NOT NULL, PRIMARY KEY (book_id, day, kind));
CREATE TABLE IF NOT EXISTS activities (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, day TEXT, ts TEXT, payload TEXT NOT NULL, handled TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, level TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL,
  data TEXT, notified INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS commands (
  id TEXT PRIMARY KEY, ts TEXT NOT NULL, type TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
  result TEXT, requested_by TEXT);
CREATE INDEX IF NOT EXISTS fills_book ON fills(book_id, ts);
CREATE INDEX IF NOT EXISTS orders_run ON orders(run_id);
"""


_clock = lambda: datetime.now(timezone.utc)  # noqa: E731 - replaced by the Trader's own clock (tests drive it)


def set_clock(fn) -> None:
    global _clock
    _clock = fn


def now_iso() -> str:
    return _clock().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mult(symbol: str) -> int:
    return 100 if is_option(symbol) else 1


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._sp = 0
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        if self.get("schema") is None:
            self.set("schema", str(SCHEMA_VERSION))

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        if self.db.in_transaction:   # inside another tx(): a savepoint, so the inner work can be undone without ending the outer one
            self._sp += 1
            name = f"tx{self._sp}"
            self.db.execute(f"SAVEPOINT {name}")
            try:
                yield self.db
            except BaseException:
                self.db.execute(f"ROLLBACK TO {name}")
                self.db.execute(f"RELEASE {name}")
                raise
            else:
                self.db.execute(f"RELEASE {name}")
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        else:
            self.db.execute("COMMIT")

    def q(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        return self.db.execute(sql, args).fetchall()

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        return self.db.execute(sql, args).fetchone()

    def x(self, sql: str, *args: Any) -> sqlite3.Cursor:
        return self.db.execute(sql, args)

    # ---- meta -----------------------------------------------------------------------------------------------------
    def get(self, key: str, default: str | None = None) -> str | None:
        r = self.one("SELECT value FROM meta WHERE key=?", key)
        return r["value"] if r else default

    def set(self, key: str, value: Any) -> None:
        self.x("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               key, str(value))

    def getf(self, key: str, default: float = 0.0) -> float:
        v = self.get(key)
        return float(v) if v is not None else default

    def getj(self, key: str, default: Any = None) -> Any:
        v = self.get(key)
        return json.loads(v) if v is not None else default

    def setj(self, key: str, value: Any) -> None:
        self.set(key, json.dumps(value, sort_keys=True))

    # ---- account flags --------------------------------------------------------------------------------------------
    @property
    def initialised(self) -> bool:
        return self.get("account_number") is not None

    def flag(self, name: str) -> bool:
        return self.get(f"flag_{name}") == "1"

    def set_flag(self, name: str, on: bool, reason: str = "") -> None:
        self.set(f"flag_{name}", "1" if on else "0")
        self.set(f"flag_{name}_reason", reason if on else "")

    @property
    def unallocated(self) -> float:
        return self.getf("unallocated_cash")

    def add_unallocated(self, delta: float) -> None:
        self.set("unallocated_cash", repr(round(self.unallocated + delta, 6)))

    # ---- events ---------------------------------------------------------------------------------------------------
    def add_event(self, level: str, kind: str, message: str, data: dict | None = None) -> int:
        cur = self.x("INSERT INTO events(ts,level,kind,message,data) VALUES(?,?,?,?,?)",
                     now_iso(), level, kind, message, json.dumps(data or {}, sort_keys=True, default=str))
        return int(cur.lastrowid or 0)

    # ---- books ----------------------------------------------------------------------------------------------------
    def book(self, book_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM books WHERE id=?", book_id)

    def live_books(self) -> list[sqlite3.Row]:
        """Books that hold or may hold cash/positions: starting, running, stopping."""
        return self.q("SELECT * FROM books WHERE status IN ('starting','running','stopping') ORDER BY id")

    def positions(self, book_id: int) -> dict[str, int]:
        return {r["symbol"]: r["qty"] for r in self.q("SELECT symbol, qty FROM positions WHERE book_id=?", book_id)}

    def position_rows(self, book_id: int) -> dict[str, sqlite3.Row]:
        return {r["symbol"]: r for r in self.q("SELECT * FROM positions WHERE book_id=?", book_id)}

    def shares_of(self, book_id: int, symbol: str = "SPY") -> int:
        return self.positions(book_id).get(symbol, 0)

    def apply_fill(self, book_id: int, *, symbol: str, qty: int, price: float, ts: str, source: str,
                   order_id: int | None = None, run_id: int | None = None, ref: str | None = None) -> None:
        """Book one fill: cash and position of a single book. qty > 0 buys, < 0 sells."""
        if qty == 0:
            return
        cash = -qty * price * mult(symbol)
        self.x("INSERT INTO fills(book_id,order_id,run_id,ts,symbol,qty,price,cash,source,ref) VALUES(?,?,?,?,?,?,?,?,?,?)",
               book_id, order_id, run_id, ts, symbol, qty, price, cash, source, ref)
        self.x("UPDATE books SET cash = cash + ? WHERE id=?", cash, book_id)
        row = self.one("SELECT qty, avg_price FROM positions WHERE book_id=? AND symbol=?", book_id, symbol)
        if row is None:
            self.x("INSERT INTO positions(book_id,symbol,qty,avg_price) VALUES(?,?,?,?)", book_id, symbol, qty, price)
            return
        old, avg = row["qty"], row["avg_price"]
        new = old + qty
        if new == 0:
            self.x("DELETE FROM positions WHERE book_id=? AND symbol=?", book_id, symbol)
            return
        if old == 0 or (old > 0) == (qty > 0):  # adding to the position: weighted average price
            avg = (abs(old) * avg + abs(qty) * price) / (abs(old) + abs(qty))
        elif (new > 0) != (old > 0):  # flipped through zero: the remainder opened at this price
            avg = price
        self.x("UPDATE positions SET qty=?, avg_price=? WHERE book_id=? AND symbol=?", new, avg, book_id, symbol)

    def set_state(self, book_id: int, state: dict) -> None:
        self.x("UPDATE books SET state=? WHERE id=?", json.dumps(state, sort_keys=True, default=str), book_id)
