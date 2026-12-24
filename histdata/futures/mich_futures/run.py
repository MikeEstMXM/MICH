"""The sentiment data update: `uv run --frozen python -m mich_futures` (from histdata/futures). Nothing is scheduled here.

  1 fetch    MarketParquet daily futures window (last 365 days, all symbols)       a failure here is a failed run
  2 merge    into the accumulated bars (re-basing older bars when the vendor rewrote a block at a roll)
  3 cftc     weekly positions for the mapped markets                               a failure is a warning (last good reports are used)
  4 build    the sentiment document, serialised in memory (a failure here writes nothing)
  5 write    bars.parquet, cftc.parquet, then sentiment.json LAST, each atomically and only if its content changed
  6 status   ~/data/mich/status/futures_update.json + one log line

Exit code 0 = outputs are current (ok or warn), 1 = failed; on a failure the last good outputs are untouched.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import logging.handlers
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import bars as barlib
from . import cftc as cftclib
from . import config
from .atomic import write_bytes
from .build import build, dumps
from .vendor import VendorError, fetch_window

log = logging.getLogger("mich_futures")
MAX_WARNINGS = 30
STALE_DAYS = 5          # newest bar this many calendar days behind today = warning (weekend + a holiday is 4)
THIN_DAY = 0.7          # newest day with fewer symbols than this share of the day before = warning
CARRY = ("last_date", "positioning_as_of", "symbols", "summary")   # kept in the status file across a failed run


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _check_window(rows: list[tuple], today: date, st: dict) -> list[tuple]:
    """Drop impossible dates, refuse a partial newest day, warn about a thin one."""
    horizon = (today + timedelta(days=1)).isoformat()
    kept = [r for r in rows if r[1] <= horizon]
    if len(kept) < len(rows):
        st["warnings"].append(f"{len(rows) - len(kept)} vendor rows dated after {horizon} ignored")
    per_day: dict[str, int] = {}
    for r in kept:
        per_day[r[1]] = per_day.get(r[1], 0) + 1
    if len({r[0] for r in kept}) < config.MIN_SYMBOLS:
        raise VendorError(f"only {len({r[0] for r in kept})} symbols in the vendor window (floor {config.MIN_SYMBOLS}); refusing a partial build")
    days = sorted(per_day)
    if per_day[days[-1]] < config.MIN_SYMBOLS:
        raise VendorError(f"the newest vendor day {days[-1]} has only {per_day[days[-1]]} symbols (floor {config.MIN_SYMBOLS}); refusing a partial build")
    if len(days) > 1 and per_day[days[-1]] < THIN_DAY * per_day[days[-2]]:
        st["warnings"].append(f"newest day {days[-1]} has {per_day[days[-1]]} symbols, {days[-2]} had {per_day[days[-2]]}")
    return kept


def run(today: date | None = None, dry_run: bool = False, fetch_bars=fetch_window, fetch_cftc=cftclib.fetch) -> int:
    t0 = time.time()
    today = today or datetime.now(timezone.utc).date()
    out, sdir = config.out_dir(), config.status_dir()
    status_path = sdir / "futures_update.json"
    lock = None
    if not dry_run:
        sdir.mkdir(parents=True, exist_ok=True)
        lock = open(sdir / "futures.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("another futures update is running; exiting")
            lock.close()
            return 0
    prev = _read_json(status_path)                      # after the lock: a racing run cannot make last_success_utc go backwards
    st = {"state": "ok", "warnings": [], "errors": [], "last_success_utc": prev.get("last_success_utc"),
          **{k: prev[k] for k in CARRY if k in prev}}
    try:
        try:
            rows = _check_window(fetch_bars(today), today, st)
            fresh = barlib.rows_to_bars(rows)
            stored = barlib.from_parquet(out / "bars.parquet")
            merged, rebased = barlib.merge(stored, fresh)
            new_bars = sum(len(merged[s]) - len(stored.get(s, {})) for s in merged)
            old_last = max((max(b) for b in stored.values() if b), default=None)
            fresh_last = max(max(b) for b in fresh.values() if b)
            if old_last and fresh_last < old_last:
                raise VendorError(f"the vendor window ends {fresh_last}, before our stored data ({old_last}); refusing")
            try:
                cftc_rows = cftclib.merge(cftclib.from_parquet(out / "cftc.parquet"), fetch_cftc(today))
                cftc_ok = True
            except cftclib.CftcError as e:
                cftc_rows = cftclib.from_parquet(out / "cftc.parquet")
                cftc_ok = False
                st["warnings"].append(f"CFTC refresh failed ({e}); positioning uses the last good reports" if cftc_rows
                                      else f"CFTC refresh failed ({e}); no positioning")
            doc = build(barlib.adjusted(merged), cftc_rows)
            payload = dumps(doc)                        # serialise before anything is written: a failure here writes nothing
            lag = (today - date.fromisoformat(doc["as_of"])).days
            if lag > STALE_DAYS:
                st["warnings"].append(f"newest bar is {doc['as_of']}, {lag} days behind today")
            for r in rebased:
                msg = f"{r.symbol}: {r.bars_scaled} older bars re-based x{r.factor:.6f} (vendor rewrote {r.block_from}..{r.block_to}, {r.kind})"
                st["warnings"].append(msg)
                log.info(msg)
            ended = [m["symbol"] for m in doc["markets"] if m["flags"]["ended"]]
            stale = [m["symbol"] for m in doc["markets"] if m["flags"]["stale"]]
            bad = [f"{m['symbol']} {','.join(m['flags']['bad_bars'])}" for m in doc["markets"] if m["flags"]["bad_bars"]]
            if bad:
                st["warnings"].append("vendor spike bars left out: " + "; ".join(bad))
            if ended:
                st["warnings"].append("ended: " + ",".join(ended))
            if stale:
                st["warnings"].append("stale prices (trend withheld): " + ",".join(stale))
            changed = []
            if not dry_run:
                out.mkdir(parents=True, exist_ok=True)
                if write_bytes(out / "bars.parquet", barlib.to_parquet_bytes(merged)):
                    changed.append("bars.parquet")
                if cftc_ok and write_bytes(out / "cftc.parquet", cftclib.to_parquet_bytes(cftc_rows)):
                    changed.append("cftc.parquet")
                if write_bytes(out / "sentiment.json", payload):      # last: readers never see it ahead of its inputs
                    changed.append("sentiment.json")
            st.update({"last_date": doc["as_of"], "positioning_as_of": doc["positioning_as_of"], "symbols": len(doc["markets"]),
                       "new_bars": new_bars, "rebased": [r.__dict__ for r in rebased], "cftc": "ok" if cftc_ok else "failed",
                       "summary": doc["summary"]["text"], "files_changed": changed, "dry_run": dry_run})
        except Exception as e:
            st["state"] = "failed"
            st["errors"].append(f"{e.__class__.__name__}: {e}")
        if st["state"] != "failed":
            st["state"] = "warn" if st["warnings"] else "ok"
            st["last_success_utc"] = _now()
        st["warnings"] = st["warnings"][:MAX_WARNINGS]
        st["finished_utc"] = _now()
        st["duration_s"] = round(time.time() - t0, 1)
        if not dry_run:
            write_bytes(status_path, (json.dumps(st, indent=1, sort_keys=True) + "\n").encode())
        line = (f"MICH futures {st['state'].upper()}: last_date={st.get('last_date')} symbols={st.get('symbols')} "
                f"new_bars={st.get('new_bars')} rebased={len(st.get('rebased', []))} cftc={st.get('cftc')} "
                f"warnings={len(st['warnings'])} errors={len(st['errors'])} in {st['duration_s']}s")
        log.info(line)
        print(line)
        for e in st["errors"]:
            print("  error:", e)
        return 1 if st["state"] == "failed" else 0
    finally:
        if lock:
            lock.close()


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a date (YYYY-MM-DD): {text}") from None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mich_futures", description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="fetch and compute, write nothing (no files, no log, no lock)")
    ap.add_argument("--today", type=_iso_date, help="pretend it is this date (YYYY-MM-DD)")
    a = ap.parse_args(argv)
    if not a.dry_run:
        logdir = config.out_dir() / "logs"
        logdir.mkdir(parents=True, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(logdir / "futures_update.log", maxBytes=1_000_000, backupCount=3)
        h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
    return run(a.today, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
