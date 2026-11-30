"""Resumable bulk pull: units (symbol batch x adjustment [x asof]) -> parts + journal -> compacted dataset.

State on disk (all under bars/, never in git):
  _state/run.json                     fixed window of this pull (start, end) so a restart re-uses the cached page chains
  _state/journal[_<dataset>].jsonl    append-only: one line per finished unit (last line per unit_id wins)
  _parts/<dataset>/adjustment=X/<unit_id>.parquet   bars of one unit, as returned (no fill, no drop)
Every HTTP page is also cached by the client in raw_api/, so killing the process loses at most the pages in flight.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from . import config
from .client import NY, AlpacaClient, AlpacaError, session_date

log = logging.getLogger("mich_bars.pull")

START = "2016-01-04"  # Alpaca serves nothing earlier (PROBE.md §1)
COLUMNS = ["symbol", "date", "open", "high", "low", "close", "volume", "trade_count", "vwap"]
ADJUSTMENTS = ("raw", "all")
FATAL_STATUS = {401, 403}  # key rejected / plan wall: stop the whole run and report
FINAL = ("ok", "rejected")  # journal statuses that need no retry ("rejected" = a single symbol Alpaca answers 400 for)


def state_dir() -> Path:
    return config.bars_dir() / "_state"


def parts_dir(dataset: str = "main") -> Path:
    return config.bars_dir() / "_parts" / dataset


def last_completed_session(calendar: pd.DataFrame, today: date) -> str:
    """Latest session strictly before `today` (NY). The in-progress day is never final, and end=today is a 403 on the free plan."""
    return sorted(d for d in calendar["date"].astype(str) if d < today.isoformat())[-1]


def load_run(calendar: pd.DataFrame | None = None, today: date | None = None) -> dict:
    """The window of this pull, created on first use and then frozen (a changed `end` would re-key every page)."""
    p = state_dir() / "run.json"
    if p.exists():
        return json.loads(p.read_text())
    if calendar is None:
        calendar = pd.read_parquet(config.bars_dir() / "calendar.parquet")
    today = today or datetime.now(NY).date()
    run = {"start": START, "end": last_completed_session(calendar, today), "feed": "sip", "timeframe": "1Day",
           "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(run, indent=1))
    return run


class Journal:
    """Append-only JSONL, thread-safe; `latest` holds the last line per unit_id."""

    def __init__(self, path: Path):
        self.path, self._lock = path, threading.Lock()
        self.latest: dict[str, dict] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    try:
                        r = json.loads(line)
                    except ValueError:  # half-written last line after a kill
                        continue
                    self.latest[r["unit_id"]] = r
        path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, rec: dict) -> None:
        with self._lock:
            lead = ""
            if self.path.exists() and self.path.stat().st_size:
                with self.path.open("rb") as f:  # a kill can leave a last line without newline: start a fresh line so this record survives a reload
                    f.seek(-1, 2)
                    lead = "" if f.read(1) == b"\n" else "\n"
            with self.path.open("a") as f:
                f.write(lead + json.dumps(rec) + "\n")
            self.latest[rec["unit_id"]] = rec

    def final(self, unit_id: str) -> bool:
        r = self.latest.get(unit_id)
        return bool(r and r["status"] in FINAL)

    def covered(self, batch_id: str, adjustment: str) -> bool:
        """A planned unit is covered when it is final itself, or it was split and both halves are covered (recursively)."""
        r = self.latest.get(f"{batch_id}|{adjustment}")
        if r is None:
            return False
        if r["status"] == "split":
            return self.covered(f"{batch_id}.0", adjustment) and self.covered(f"{batch_id}.1", adjustment)
        return r["status"] in FINAL


def bars_to_frame(bars: dict[str, list[dict]]) -> pd.DataFrame:
    rows = [(sym, session_date(b["t"]), b["o"], b["h"], b["l"], b["c"], b["v"], b.get("n"), b.get("vw"))
            for sym, lst in bars.items() for b in lst]
    return normalise(pd.DataFrame(rows, columns=COLUMNS))


def normalise(df: pd.DataFrame) -> pd.DataFrame:
    """Types per the brief: date32, volume/trade_count int64, floats float64. No value is changed except integer rounding of counts."""
    out = pd.DataFrame({"symbol": df["symbol"].astype(object), "date": list(df["date"])})
    for c in ("open", "high", "low", "close", "vwap"):
        out[c] = pd.to_numeric(df[c]).astype("float64")
    for c in ("volume", "trade_count"):
        out[c] = pd.to_numeric(df[c]).round().astype("int64")
    return out[COLUMNS]


def write_part(df: pd.DataFrame, path: Path) -> None:
    """Parquet with the fixed schema even when the unit returned no bars at all (an empty frame has untyped columns)."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from .compact import SCHEMA
    t = SCHEMA.empty_table() if df.empty else pa.Table.from_pandas(df, schema=SCHEMA, preserve_index=False)
    pq.write_table(t, path, compression="zstd")


def count_fractional(bars: dict[str, list[dict]]) -> int:
    """Bars whose volume or trade_count is not a whole number (rounded when stored as int64; reported, never hidden)."""
    n = 0
    for lst in bars.values():
        for b in lst:
            if float(b["v"]) != round(float(b["v"])) or (b.get("n") is not None and float(b["n"]) != round(float(b["n"]))):
                n += 1
    return n


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Puller:
    def __init__(self, client: AlpacaClient, run: dict, *, dataset: str = "main", workers: int = 3, journal: Journal | None = None,
                 progress_every: float = 30.0, logfile: Path | None = None):
        self.cl, self.run, self.dataset, self.workers = client, run, dataset, workers
        jname = "journal.jsonl" if dataset == "main" else f"journal_{dataset}.jsonl"
        self.journal = journal or Journal(state_dir() / jname)
        self.progress_every, self.logfile = progress_every, logfile
        self.fatal: str | None = None
        self._lock = threading.Lock()
        self.counters: dict[str, int] = defaultdict(int)
        self.t0 = time.monotonic()

    def part_path(self, adjustment: str, unit_id: str) -> Path:
        return parts_dir(self.dataset) / f"adjustment={adjustment}" / f"{unit_id}.parquet"

    def unit_done(self, unit_id: str, adjustment: str) -> bool:
        r = self.journal.latest.get(f"{unit_id}|{adjustment}")
        if not r or r["status"] not in FINAL:
            return False
        return r["status"] == "rejected" or self.part_path(adjustment, unit_id).exists()

    # -- one unit ------------------------------------------------------------------------------------------------
    def run_unit(self, unit_id: str, symbols: list[str], adjustment: str, *, asof: str | None = None, parent: str | None = None,
                 extra: dict | None = None) -> None:
        if self.fatal or self.unit_done(unit_id, adjustment):
            return
        prior = self.journal.latest.get(f"{unit_id}|{adjustment}")
        if prior and prior["status"] == "split":  # a restart: the split is deterministic, go straight to the halves
            self._bisect(unit_id, symbols, adjustment, asof, extra)
            return
        rec = {"unit_id": f"{unit_id}|{adjustment}", "batch_id": unit_id, "parent_id": parent, "adjustment": adjustment, "asof": asof,
               "start": self.run["start"], "end": self.run["end"], "n_symbols": len(symbols), **(extra or {})}
        try:
            res = self.cl.get_bars(symbols, self.run["start"], self.run["end"], adjustment=adjustment, asof=asof,
                                   feed=self.run["feed"], timeframe=self.run["timeframe"])
        except AlpacaError as e:
            self._on_error(e, rec, unit_id, symbols, adjustment, asof, extra)
            return
        df = bars_to_frame(res.bars)
        p = self.part_path(adjustment, unit_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        write_part(df, tmp)
        tmp.replace(p)
        per = {s: [0, None, None] for s in symbols}
        for sym, g in df.groupby("symbol"):
            per[str(sym)] = [int(len(g)), str(g["date"].min()), str(g["date"].max())]
        self.journal.add({**rec, "status": "ok", "http_status": 200, "error": None, "rows": int(len(df)), "pages": res.pages,
                          "cached_pages": res.cached_pages, "fractional_values": count_fractional(res.bars), "per_symbol": per,
                          "fetched_at": _now()})
        with self._lock:
            self.counters["units"] += 1
            self.counters["rows"] += len(df)

    def _on_error(self, e: AlpacaError, rec: dict, unit_id: str, symbols: list[str], adjustment: str, asof: str | None, extra: dict | None) -> None:
        status = e.status
        base = {**rec, "http_status": status, "error": str(e)[:300], "rows": 0, "fetched_at": _now()}
        per = {s: [0, None, None] for s in symbols}
        if status in FATAL_STATUS:
            self.fatal = f"HTTP {status}: {str(e)[:200]}"
            log.error("FATAL %s", self.fatal)
            return  # not journalled: a restart after fixing the key retries it
        if status == 400 and len(symbols) > 1:  # one bad symbol 400s the whole call: bisect (the bad one ends up 'rejected')
            self.journal.add({**base, "status": "split"})
            with self._lock:
                self.counters["splits"] += 1
            self._bisect(unit_id, symbols, adjustment, asof, extra)
        elif status == 400:
            self.journal.add({**base, "status": "rejected", "per_symbol": per})
        else:
            with self._lock:
                self.counters["failed"] += 1
            self.journal.add({**base, "status": "failed", "per_symbol": per})

    def _bisect(self, unit_id: str, symbols: list[str], adjustment: str, asof: str | None, extra: dict | None) -> None:
        mid = len(symbols) // 2
        for i, half in enumerate((symbols[:mid], symbols[mid:])):
            self.run_unit(f"{unit_id}.{i}", half, adjustment, asof=asof, parent=unit_id, extra=extra)

    # -- many units ----------------------------------------------------------------------------------------------
    def run_all(self, units: list[tuple]) -> dict:
        """units: (unit_id, symbols, adjustment, asof, extra) in priority order."""
        todo = [u for u in units if not self.unit_done(u[0], u[2])]
        log.info("units total=%d already_done=%d todo=%d", len(units), len(units) - len(todo), len(todo))
        stop = threading.Event()
        threading.Thread(target=self._progress, args=(stop, len(units)), daemon=True).start()
        try:
            with ThreadPoolExecutor(self.workers) as ex:
                for f in [ex.submit(self.run_unit, uid, syms, adj, asof=asof, extra=extra) for uid, syms, adj, asof, extra in todo]:
                    f.result()
        finally:
            stop.set()
        self._log_progress(len(units))
        return {**self.counters, "fatal": self.fatal}

    def _progress(self, stop: threading.Event, total: int) -> None:
        while not stop.wait(self.progress_every):
            self._log_progress(total)

    def _log_progress(self, total: int) -> None:
        recs = list(self.journal.latest.values())
        ok = sum(r["status"] == "ok" for r in recs)
        failed = sum(r["status"] == "failed" for r in recs)
        rows = sum(r["rows"] for r in recs if r["status"] == "ok")
        st = self.cl.stats
        dt = max(time.monotonic() - self.t0, 1e-9)
        msg = (f"{datetime.now(timezone.utc):%H:%M:%S}Z dataset={self.dataset} units_ok={ok}/{total} failed={failed} splits={self.counters['splits']} "
               f"rows={rows:,} network_calls={st['network_calls']} cache_hits={st['cache_hits']} 429s={st['429']} retries={st['retries']} "
               f"calls/min={st['network_calls'] / dt * 60:.0f} elapsed={dt / 60:.1f}min")
        log.info(msg)
        if self.logfile:
            with self.logfile.open("a") as f:
                f.write(msg + "\n")


def main_units(batches: list[dict]) -> list[tuple]:
    """Both adjustments of a batch back to back, batches in priority order (delisted first)."""
    return [(b["batch_id"], b["symbols"], adj, None, {"tier": b["tier"]}) for b in batches for adj in ADJUSTMENTS]


def journal_frames(journal: Journal) -> tuple[pd.DataFrame, pd.DataFrame]:
    """pull_manifest (one row per unit) and bars_manifest (one row per symbol x adjustment [x asof], zero-bar symbols included)."""
    unit_cols = ["batch_id", "parent_id", "adjustment", "asof", "start", "end", "n_symbols", "status", "rows", "http_status", "error",
                 "pages", "cached_pages", "fractional_values", "fetched_at", "tier"]
    units, syms = [], []
    for r in journal.latest.values():
        units.append({k: r.get(k) for k in unit_cols})
        for s, (n, first, last) in (r.get("per_symbol") or {}).items():
            syms.append({"symbol": s, "adjustment": r["adjustment"], "asof": r.get("asof"), "batch_id": r["batch_id"], "rows": n,
                         "first_date": first, "last_date": last, "http_status": r["http_status"], "error": r["error"],
                         "status": r["status"]})
    return pd.DataFrame(units, columns=unit_cols), pd.DataFrame(syms)
