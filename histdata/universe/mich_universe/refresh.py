"""Daily refresh of the universe: `python -m mich_universe refresh [--result-file F]`.

Cheap and incremental, no Wayback: take today's public files into the response cache (Nasdaq symbol directory, screener,
symbol changes, SEC company tickers, Nasdaq status updates of the last days), re-read the running quarter's EDGAR form
index for new Form 25 filings and fetch only those, fetch submissions only for CIKs not cached yet, then rebuild
universe.parquet from the cache (~1.5 min). universe.parquet is only replaced when its content changed.

Not refreshed daily (monthly with the commands in the README is plenty): Wayback snapshots (history, never changes), SEC
fails-to-deliver files, and submissions of CIKs already cached (new former names / filings of known issuers).

A source that fails is a warning (the build still runs on the cache); the Nasdaq symbol directory failing is an error:
without today's file nothing new can be seen.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path

import pandas as pd

from . import config, fetch, pipeline
from .sources import nasdaq_current as nc

log = logging.getLogger("mich_universe.refresh")


def _sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def _step(name: str, fn, warnings: list[str]) -> bool:
    t = time.monotonic()
    try:
        fn()
    except Exception as e:  # noqa: BLE001 - a flaky public source must not stop the others
        warnings.append(f"{name} failed: {type(e).__name__}: {str(e)[:200]}")
        log.warning("%s failed: %s", name, e)
        return False
    log.info("%s ok (%.0fs)", name, time.monotonic() - t)
    return True


def _status_days() -> None:
    for d in nc.status_days():
        nc.fetch_status_day(d)


def diff_universe(old: pd.DataFrame | None, new: pd.DataFrame) -> dict:
    """What changed between two builds, by symbol (security_ids can shift when an older source is added; symbols do not).
    Newly delisted = had an active row before, has none now (a reused ticker's older terminal rows do not count)."""
    if old is None:
        return {"new_symbols": [], "newly_delisted": [], "rows_before": None, "rows_after": int(len(new))}
    o, n = old[old.symbol.notna()], new[new.symbol.notna()]
    new_syms = sorted(set(n.symbol) - set(o.symbol))
    gone = sorted(set(o[o.status == "active"].symbol) - set(n[n.status == "active"].symbol))
    return {"new_symbols": new_syms, "newly_delisted": gone, "rows_before": int(len(old)), "rows_after": int(len(new))}


def refresh() -> dict:
    t0 = time.monotonic()
    warnings: list[str] = []
    out = config.universe_dir()
    uni_path = out / "universe.parquet"
    old = pd.read_parquet(uni_path, columns=["symbol", "status", "terminal_delisting"]) if uni_path.exists() else None
    if not _step("nasdaq symbol directory", nc.fetch_symdir_today, warnings):
        raise RuntimeError(warnings[-1])
    for name, fn in (("nasdaq screener", nc.fetch_screener), ("nasdaq symbol changes", nc.fetch_symbol_changes),
                     ("sec company tickers", nc.fetch_company_tickers), ("nasdaq status updates", _status_days),
                     ("edgar form 25", lambda: fetch.fetch_form25(refresh_current=True)),
                     ("edgar submissions", fetch.fetch_submissions_and_ftd)):
        _step(name, fn, warnings)
    uni, src, stats = pipeline.run(write=False)
    changed = False
    for name, df in (("universe.parquet", uni), ("universe_source_rows.parquet", src)):
        p = out / name
        tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
        df.to_parquet(tmp, index=False)
        if _sha(tmp) == _sha(p):
            tmp.unlink()
        else:
            tmp.replace(p)
            changed = changed or name == "universe.parquet"
    d = diff_universe(old, uni)
    return {"ok": True, "universe_changed": changed, "latest_snapshot": stats["latest_snapshot"], "warnings": warnings,
            "new_symbols": d["new_symbols"][:50], "n_new_symbols": len(d["new_symbols"]),
            "newly_delisted": d["newly_delisted"][:50], "n_newly_delisted": len(d["newly_delisted"]),
            "rows_before": d["rows_before"], "rows_after": d["rows_after"], "unmatched_form25_events": stats["n_unmatched_events"],
            "seconds": round(time.monotonic() - t0, 1)}


def main(result_file: str | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        res = refresh()
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        log.error("universe refresh failed: %s", e)
    if result_file:
        p = Path(result_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res, indent=1, default=str) + "\n")
    print(json.dumps({k: res.get(k) for k in ("ok", "universe_changed", "latest_snapshot", "n_new_symbols", "n_newly_delisted", "warnings", "error")}, default=str))
    return 0 if res["ok"] else 1
