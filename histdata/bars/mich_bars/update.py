"""Daily update of the Alpaca bars: `python -m mich_bars update`.

Appends the sessions after the last stored one (through the last completed session) to `adjustment=raw` (the master) and
`adjustment=all`, in place, for every symbol of the plan (bars/symbol_manifest.parquet, extended with symbols the universe
or Alpaca's asset list gained since). One call carries 200 symbols, so a one-session catch-up is ~200 calls per adjustment.

What keeps the data right (decisions: docs/decisions.md, "Daily update"):
* **raw is master**: new rows are appended as returned; a stored (symbol, date) is never overwritten (a differing copy is
  counted as `revised` and reported).
* **`all` moves when a split or dividend appears**: Alpaca adjusts history as of the pull date, so after a corporate action
  every older `all` bar is stale. Symbols with a new price-changing action (/v1/corporate-actions: dividends, splits, spin-offs,
  stock dividends), an unexplained one-day jump, or an all/raw ratio that moved are re-pulled with their full `all` history and
  replaced. Everything else only gets the new days.
* **Idempotent and resumable**: the window starts after the *watermark* (state file bars/_state/daily.json, never later than
  the data itself), appends skip (symbol, date) pairs that exist, and the corporate actions already handled are remembered
  by id. Re-running changes no file. A crash leaves the old state: the next run redoes the pull from the client's response
  cache (free) and fills in what is missing.
* **All or nothing per window**: nothing is written until every call of the window succeeded and a count check passed
  (a session with < 80% of the previous session's bars is a failed pull, not a quiet market).
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import config, sessions, store, symbols, update_checks as chk
from .client import NY, AlpacaClient, AlpacaError
from .pull import FATAL_STATUS, START, bars_to_frame, last_completed_session, state_dir

log = logging.getLogger("mich_bars.update")

PRICE_ACTIONS = ("cash_dividends", "forward_splits", "reverse_splits", "stock_dividends", "unit_splits", "spin_offs")
JUMP_EXPLAINERS = ("forward_splits", "reverse_splits", "unit_splits", "spin_offs")
LOOKBACK_DAYS = 35            # corporate actions are re-read this far back; handled ones are skipped by id
STALE_ACTION_DAYS = 3         # an action Alpaca still has not applied to `all` after this long is a warning
RECENT_DAYS = 45              # stored bars read back to describe each symbol's last state
MAX_LISTED = 20               # examples per warning in the status


class UpdateError(RuntimeError):
    """A real failure: nothing (or nothing new) was written, exit code 1."""


def state_path() -> Path:
    return state_dir() / "daily.json"


def daily_dir() -> Path:
    return config.bars_dir() / "_daily"


def load_state() -> dict:
    p = state_path()
    return json.loads(p.read_text()) if p.exists() else {}


def save_state(st: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
    tmp.write_text(json.dumps(st, indent=1, sort_keys=True) + "\n")
    tmp.replace(p)


# -- network pieces ----------------------------------------------------------------------------------------------

def fetch_batch(cl: AlpacaClient, syms: list[str], start: str, end: str, adjustment: str, rejected: list[str]) -> dict[str, list[dict]]:
    """Bars of one batch. A 400 means one symbol is malformed for Alpaca: bisect down to it, drop it, report it."""
    try:
        return cl.get_bars(syms, start, end, adjustment=adjustment, feed="sip", timeframe="1Day").bars
    except AlpacaError as e:
        if e.status in FATAL_STATUS:
            raise UpdateError(f"Alpaca refused the request (HTTP {e.status}): check the key / plan: {e}") from e
        if e.status == 400:
            if len(syms) == 1:
                rejected.append(syms[0])
                return {}
            mid = len(syms) // 2
            out = fetch_batch(cl, syms[:mid], start, end, adjustment, rejected)
            out.update(fetch_batch(cl, syms[mid:], start, end, adjustment, rejected))
            return out
        raise UpdateError(f"bars call failed ({adjustment} {start}..{end}): {e}") from e


def pull_window(cl: AlpacaClient, syms: list[str], start: str, end: str, adjustment: str, *, workers: int = 3,
                batch_size: int = 200) -> tuple[pd.DataFrame, list[str]]:
    """All bars of `syms` between two dates as a typed frame. Raises UpdateError if any batch fails (no partial result)."""
    batches = [syms[i:i + batch_size] for i in range(0, len(syms), batch_size)]
    rejected: list[str] = []
    with ThreadPoolExecutor(max(1, workers)) as ex:
        parts = list(ex.map(lambda b: fetch_batch(cl, b, start, end, adjustment, rejected), batches))
    merged: dict[str, list[dict]] = {}
    for p in parts:
        merged.update(p)
    return bars_to_frame(merged), sorted(rejected)


def fetch_actions(cl: AlpacaClient, start: str, end: str) -> dict[str, list[dict]]:
    """Every corporate action type for the window, all pages. Never read from the cache (a late-added action must show up)."""
    out: dict[str, list[dict]] = {}
    token = None
    for _ in range(1000):
        r = cl.get_ok("/v1/corporate-actions", {"start": start, "end": end, "limit": 1000, "page_token": token}, refresh=True)
        for kind, rows in (r.body.get("corporate_actions") or {}).items():
            out.setdefault(kind, []).extend(rows)
        token = r.body.get("next_page_token")
        if not token:
            return out
    raise UpdateError("corporate actions: too many pages")


def refresh_calendar(cl: AlpacaClient, today: date, warnings: list[str], save: bool = True) -> pd.DataFrame:
    """Trading calendar through the end of next year, saved when it changed. Falls back to the stored one (warning) if
    Alpaca is unreachable and the stored one still covers today."""
    p = config.bars_dir() / "calendar.parquet"
    try:
        df = sessions.get_calendar(cl, "2016-01-01", f"{today.year + 1}-12-31", save=False, refresh=True)
    except AlpacaError as e:
        if p.exists():
            old = pd.read_parquet(p)
            if str(old["date"].max()) > today.isoformat():
                warnings.append(f"calendar not refreshed ({e}); used the stored one")
                return old
        raise UpdateError(f"cannot get the trading calendar: {e}") from e
    if save and (not p.exists() or not pd.read_parquet(p).equals(df)):
        tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
        df.to_parquet(tmp, index=False)
        tmp.replace(p)
    return df


def extra_symbols_path() -> Path:
    return Path(os.environ.get("MICH_EXTRA_SYMBOLS", Path(__file__).resolve().parents[1] / "extra_symbols.csv"))


def extra_symbols() -> pd.DataFrame:
    """Symbols wanted although neither the universe nor Alpaca's asset lists name them (e.g. NYSE members of the S&P 500
    that left the index): histdata/bars/extra_symbols.csv (symbol, reason, added). Missing file = none."""
    p = extra_symbols_path()
    if not p.exists():
        return pd.DataFrame({"symbol": []})
    df = pd.read_csv(p, dtype=str).dropna(subset=["symbol"])
    df["symbol"] = df["symbol"].str.strip().str.upper()
    return df.drop_duplicates("symbol")


def refresh_manifest(cl: AlpacaClient, warnings: list[str]) -> tuple[pd.DataFrame, list[str]]:
    """The symbol plan, extended with symbols the universe or Alpaca's asset list has gained. Existing rows are untouched."""
    old = symbols.load_or_build(cl)
    try:
        fresh = symbols.build_symbol_table(symbols.load_universe(), symbols.fetch_assets(cl, refresh=True))
    except (AlpacaError, OSError) as e:
        warnings.append(f"symbol plan not extended ({e})")
        return old, []
    new = fresh[~fresh["symbol"].isin(set(old["symbol"]))]
    extra = extra_symbols()
    extra = extra[~extra["symbol"].isin(set(old["symbol"]) | set(new["symbol"]))]
    if len(extra):  # wanted by hand (extra_symbols.csv): tier 5, always pulled
        add = pd.DataFrame({"symbol": extra["symbol"], "tier": 5, "origin": "extra_symbols", "pull": True, "skip_reason": "", "valid_shape": True})
        new = pd.concat([new, add], ignore_index=True)
    if new.empty:
        return old, []
    new = new.reindex(columns=old.columns)
    for c in old.columns:  # typed defaults for the columns an extra row does not have
        if old[c].dtype == bool:
            new[c] = new[c].fillna(False).astype(bool)
        elif pd.api.types.is_integer_dtype(old[c]):
            new[c] = new[c].fillna(0).astype(old[c].dtype)
        elif pd.api.types.is_string_dtype(old[c]) or old[c].dtype == object:
            new[c] = new[c].fillna("")
    plan = pd.concat([old, new], ignore_index=True).sort_values(["tier", "symbol"]).reset_index(drop=True)
    p = symbols.manifest_path()
    tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
    plan.to_parquet(tmp, index=False)
    tmp.replace(p)
    return plan, sorted(new["symbol"])


# -- corporate actions -------------------------------------------------------------------------------------------

def _action_symbols(kind: str, a: dict) -> list[str]:
    """Alpaca names the affected symbol differently per type: spin-offs `source_symbol`, unit splits `old_symbol`/`new_symbol`."""
    if kind == "spin_offs":
        return [a.get("source_symbol")]
    if kind == "unit_splits":
        return [a.get("old_symbol"), a.get("new_symbol")]
    return [a.get("symbol")]


def price_actions(actions: dict[str, list[dict]], lo: date, hi: date) -> list[dict]:
    """Actions that change adjusted history, one record per affected symbol, with an ex date (unit splits: effective date) in
    lo..hi. A record has `symbol`, `kind`, `ex` and an `id` that is unique per symbol."""
    out = []
    for kind in PRICE_ACTIONS:
        for a in actions.get(kind, []):
            when = a.get("ex_date") or a.get("effective_date")
            syms = [x for x in _action_symbols(kind, a) if x]
            if not when or not syms or not a.get("id"):
                continue
            ex = date.fromisoformat(when[:10])
            if lo <= ex <= hi:
                for sym in syms:
                    out.append({**a, "symbol": sym, "id": a["id"] if len(syms) == 1 else f"{a['id']}:{sym}", "kind": kind, "ex": ex})
    return out


def jump_exempt(actions: dict[str, list[dict]], lo: date, hi: date) -> dict[str, set[date]]:
    out: dict[str, set[date]] = {}
    for a in price_actions(actions, lo, hi):
        if a["kind"] in JUMP_EXPLAINERS:
            out.setdefault(a["symbol"], set()).add(a["ex"])
    return out


def action_reflected(a: dict, hist: pd.DataFrame) -> bool | None:
    """Did `all` already adjust history for this action? hist: date, raw, adj (one symbol, by date). None = cannot tell
    (no bars either side, too small to see through price rounding, or a type we do not verify)."""
    if hist.empty:
        return None
    before, on = hist[hist["date"] < a["ex"]], hist[hist["date"] >= a["ex"]]
    if before.empty or on.empty:
        return None
    b, o = before.iloc[-1], on.iloc[0]
    if min(b["raw"], b["adj"], o["raw"], o["adj"]) <= 0:
        return None
    step = (o["adj"] / o["raw"]) / (b["adj"] / b["raw"])
    if a["kind"] == "cash_dividends":
        expected = float(a.get("rate") or 0) / b["raw"]
        if expected < max(0.003, 0.02 / b["raw"]):
            return None
        return bool(step - 1 >= 0.5 * expected)
    if a["kind"] in ("forward_splits", "reverse_splits"):
        new, old = float(a.get("new_rate") or 0), float(a.get("old_rate") or 0)
        if new <= 0 or old <= 0 or new == old:
            return None
        # forward 10:1 -> all/raw steps up x10 on the ex day (history divided); reverse 1:5 -> steps x0.2. Same sign, half the size is enough
        want = np.log(new / old)
        return bool(np.log(max(step, 1e-12)) / want >= 0.5)
    return None


# -- the run -----------------------------------------------------------------------------------------------------

def _trim(items: list, n: int = MAX_LISTED) -> list:
    return items[:n] + ([f"... +{len(items) - n} more"] if len(items) > n else [])


def _flag_warnings(counts: dict, flags: list[dict]) -> list[str]:
    def ex(kind: str, big: bool = False) -> str:
        sel = [f for f in flags if f["kind"] == kind and (not big or f["detail"].startswith("big"))]
        return "; ".join(f"{f['symbol']} {f['date']} {f['detail']}".strip() for f in sel[:5])

    out = []
    if counts.get("unexplained_jump"):
        out.append(f"{counts['unexplained_jump']} one-day price jumps >= 2x with no announced split (possible unannounced split / ticker reuse): {ex('unexplained_jump')}")
    if counts.get("revived_symbol_big"):
        out.append(f"{counts['revived_symbol_big']} dormant symbols traded again at a very different price (ticker reuse?): {ex('revived_symbol', True)}")
    if counts.get("bad_row"):
        out.append(f"{counts['bad_row']} new bars with non-positive price / high<low / NaN: {ex('bad_row')}")
    if counts.get("all_revised"):
        out.append(f"{counts['all_revised']} symbols whose stored adjusted history was revised by Alpaca without an announced action (re-pulled): {ex('all_revised')}")
    return out


def run_update(*, today: date | None = None, client: AlpacaClient | None = None, dry_run: bool = False, force: bool = False,
               workers: int = 3, batch_size: int = 200) -> dict:
    """One daily update. Returns a JSON-serialisable result; raises UpdateError on a real failure."""
    t0 = time.monotonic()
    state_dir().mkdir(parents=True, exist_ok=True)
    with open(state_dir() / "daily.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise UpdateError("another bars update is running (lock held)") from e
        res = _run(today or datetime.now(NY).date(), client, dry_run, force, workers, batch_size)
    res["seconds"] = round(time.monotonic() - t0, 1)
    return res


def _run(today: date, client, dry_run: bool, force: bool, workers: int, batch_size: int) -> dict:
    cl = client or AlpacaClient(source="alpaca_bars_daily")
    warnings: list[str] = []
    info: dict = {}
    cal = refresh_calendar(cl, today, warnings, save=not dry_run)
    cal_days = sorted(str(d) for d in cal["date"])
    last_session = date.fromisoformat(last_completed_session(cal, today))

    # the watermark: last session fully stored. The state file may lag the data (crash) but never lead it.
    raw_last, all_last = store.last_date("raw"), store.last_date("all")
    if raw_last is None or all_last is None:
        raise UpdateError("no bars stored yet: run the bulk pull first (README)")
    data_last = min(raw_last, all_last)
    st = load_state()
    bootstrap = "actions_applied" not in st
    watermark = min(date.fromisoformat(st["last_date"]), data_last) if st.get("last_date") else data_last
    todo = [d for d in cal_days if watermark.isoformat() < d <= last_session.isoformat()]
    res: dict = {"ok": True, "dry_run": dry_run, "today_ny": today.isoformat(), "expected_last_session": last_session.isoformat(),
                 "watermark_before": watermark.isoformat(), "sessions": todo, "rows_added": {"raw": 0, "all": 0}}
    if raw_last != all_last:
        warnings.append(f"raw and all end on different dates ({raw_last} / {all_last}); the shorter one sets the window")

    if bootstrap and not dry_run:  # first run: remember where we started so a crash before the first save cannot lose the window
        st = {"last_date": watermark.isoformat(), "actions_applied": {}, "created_utc": _now()}
        save_state(st)
    applied: dict[str, str] = dict(st.get("actions_applied", {}))

    # ---- corporate actions (read first: they explain jumps) -----------------------------------------------------
    lookback = last_session - timedelta(days=LOOKBACK_DAYS)
    actions = fetch_actions(cl, lookback.isoformat(), (last_session + timedelta(days=7)).isoformat())
    in_range = price_actions(actions, lookback, last_session)
    if bootstrap:  # the bulk pull's `all` was made after the watermark: what had gone ex by then is already in it
        for a in in_range:
            if a["ex"] <= watermark:
                applied[a["id"]] = a["ex"].isoformat()
    pending = [a for a in in_range if a["id"] not in applied]
    window_lo = date.fromisoformat(todo[0]) if todo else watermark + timedelta(days=1)
    exempt = jump_exempt(actions, window_lo - timedelta(days=3), last_session + timedelta(days=3))
    res["actions"] = {"in_lookback": len(in_range), "pending": len(pending)}
    info["renames"] = [f"{a['old_symbol']}->{a['new_symbol']} {a.get('process_date')}" for a in actions.get("name_changes", [])
                       if str(a.get("process_date", "")) > watermark.isoformat()][:MAX_LISTED]
    info["mergers"] = sorted({a.get("acquiree_symbol") for k in ("cash_mergers", "stock_mergers", "stock_and_cash_mergers")
                              for a in actions.get(k, []) if str(a.get("effective_date", "")) > watermark.isoformat() and a.get("acquiree_symbol")})[:MAX_LISTED]
    info["splits_in_window"] = sorted(f"{a['symbol']} {a['kind'].split('_')[0]} {a['ex']}" for a in pending if a["kind"] in ("forward_splits", "reverse_splits"))[:MAX_LISTED]

    if dry_run:
        res.update(info=info, warnings=warnings, last_date=watermark.isoformat())
        return res

    plan, new_in_plan = refresh_manifest(cl, warnings)
    info["new_symbols_in_plan"] = _trim(new_in_plan)
    fresh_wanted = sorted(set(new_in_plan) - set(extra_symbols()["symbol"]))   # extras are re-derived from the file every run
    if fresh_wanted:  # remembered until their history is stored: the plan will not call them new again tomorrow
        st["backfill_pending"] = sorted(set(st.get("backfill_pending", [])) | set(fresh_wanted))
        save_state(st)
    flags: list[dict] = []
    jump_syms: set[str] = set()
    ratio_syms: set[str] = set()
    plan_symbols = 0
    window_new: list[str] = []
    if todo:
        start, end = todo[0], todo[-1]
        syms = sorted(plan.loc[plan["pull"], "symbol"])
        plan_symbols = len(syms)
        log.info("window %s..%s (%d sessions), %d symbols, %d corporate actions pending", start, end, len(todo), len(syms), len(pending))
        # the pull starts at the last stored session (one overlap day): the rows we already hold show whether Alpaca revised
        # anything since (adjusted history after a dividend / split, or a raw bar amended)
        wm = watermark.isoformat()
        raw_w, rej_raw = pull_window(cl, syms, wm, end, "raw", workers=workers, batch_size=batch_size)
        all_w, rej_all = pull_window(cl, syms, wm, end, "all", workers=workers, batch_size=batch_size)
        if rej_raw or rej_all:
            warnings.append(f"Alpaca rejected {len(set(rej_raw) | set(rej_all))} symbols (400): {', '.join(_trim(sorted(set(rej_raw) | set(rej_all)), 10))}")
        keep = set(todo)
        outside = raw_w[~raw_w["date"].map(lambda d: d.isoformat() in keep or d == watermark)]
        if len(outside):
            warnings.append(f"{len(outside)} raw bars dated outside the window were dropped")
            raw_w = raw_w.drop(outside.index)
        raw, raw_overlap = raw_w[raw_w["date"].map(lambda d: d.isoformat() in keep)], raw_w[raw_w["date"] == watermark]
        new_all, all_overlap = all_w[all_w["date"].map(lambda d: d.isoformat() in keep)], all_w[all_w["date"] == watermark]
        new_all = new_all.merge(raw[["symbol", "date"]], on=["symbol", "date"], how="inner")   # `all` only where raw has that very bar

        # only bars up to the watermark: after a crash between the append and the state save the window is already stored,
        # and the checks must still compare it with the session before it
        recent = store.read_since("raw", watermark - timedelta(days=RECENT_DAYS))
        recent = recent[recent["date"] <= watermark]
        recent_all = store.read_since("all", watermark - timedelta(days=RECENT_DAYS))
        recent_all = recent_all[recent_all["date"] <= watermark]
        missing = set(raw["symbol"]) - set(recent["symbol"])
        prior = chk.prior_state(recent, store.last_bar_of("raw", missing, before=watermark) if missing else None)
        prior_all = chk.prior_state(recent_all)
        # a symbol present on the last stored day gives the reference bar count for the sessions check
        prev_count = int((recent["date"] == recent["date"].max()).sum()) if len(recent) else None
        per_day = raw.groupby("date").size().to_dict()
        problems = chk.session_count_gate({d: per_day.get(date.fromisoformat(d), 0) for d in todo}, prev_count)
        if problems and not force:
            raise UpdateError("too few bars, nothing written (use --force if the market really was that quiet): " + "; ".join(problems))
        if problems:
            warnings.append("forced past the bar-count check: " + "; ".join(problems))

        an = chk.analyse(raw, prior, exempt)
        flags, jump_syms = an["flags"], an["jump_symbols"]
        due = {a["symbol"] for a in pending}
        stored_all_last = recent_all[recent_all["date"] == watermark]
        ratio_syms, ratio_flags = chk.revised_all(all_overlap, stored_all_last, skip=due)
        flags += ratio_flags
        raw_revised = chk.revised_all(raw_overlap, recent[recent["date"] == watermark], skip=set())[1]
        mism = chk.all_raw_mismatch(raw, new_all)
        if mism["only_raw"] or mism["only_all"]:
            warnings.append(f"raw and all returned different rows: {mism['only_raw']} only in raw, {mism['only_all']} only in all (e.g. {mism['examples'][:3]})")

        # rows in one adjustment and not the other would be lost to the app (it joins them): re-pull those symbols' `all` history
        gap_syms = sorted({sym for sym, _ in set(zip(raw["symbol"], raw["date"])) - set(zip(new_all["symbol"], new_all["date"]))})
        if gap_syms:
            warnings.append(f"{len(gap_syms)} symbols had raw bars but no adjusted bars for the window (full `all` re-pull): {', '.join(_trim(gap_syms, 8))}")
        # what the re-pull step needs is saved BEFORE the watermark moves: a crash or a failed re-pull must not lose it
        st["repull_pending"] = sorted(set(st.get("repull_pending", [])) | jump_syms | ratio_syms | set(gap_syms))
        st["backfill_pending"] = sorted(set(st.get("backfill_pending", [])) | set(an["new_symbols"]) | (set(new_in_plan) - set(extra_symbols()["symbol"])))
        save_state(st)
        rr = store.append_rows("raw", store.to_table(raw))
        ra = store.append_rows("all", store.to_table(new_all))
        rr["revised"] = len(raw_revised)
        window_new = sorted(an["new_symbols"])
        res["rows_added"] = {"raw": rr["rows_added"], "all": ra["rows_added"]}
        res["letters_written"] = sorted(set(rr["letters_written"]) | set(ra["letters_written"]))
        if rr["revised"]:
            warnings.append(f"{rr['revised']} raw closes of {watermark} differ from what Alpaca returns now (kept as stored): "
                            f"{'; '.join(f['symbol'] + ' ' + f['detail'] for f in raw_revised[:3])}")
        st["last_date"] = end
        save_state(st)
        counts = dict(an["counts"])
        counts["all_revised"] = len(ratio_flags)
        res["flag_counts"] = counts
        warnings += _flag_warnings(counts, flags)
        info["new_symbols"] = counts.get("new_symbol", 0)
        info["stopped_trading"] = counts.get("stopped_trading", 0)
        info["bars_per_session"] = {str(d): int(n) for d, n in sorted(per_day.items())}
        _write_flags(flags, end)

    # ---- full history for symbols the store has no bar of (new listings, symbols the plan gained late, extra_symbols.csv) ----
    stored_last = date.fromisoformat(st["last_date"])
    carried_new = set(st.get("backfill_pending", []))   # from a run whose backfill did not finish
    wanted = set(new_in_plan) | set(extra_symbols()["symbol"]) | set(window_new) | carried_new
    not_pulled = sorted(wanted & set(plan.loc[~plan["pull"], "symbol"]))
    if not_pulled:
        warnings.append(f"{len(not_pulled)} wanted symbols are in the plan but marked not to be pulled (skip_reason): {', '.join(_trim(not_pulled, 8))}")
    cands = sorted(wanted & set(plan.loc[plan["pull"], "symbol"]))
    if cands:
        have = set(store.rows_of("raw", set(cands), ["symbol"])["symbol"]) - set(window_new) - carried_new
        want = [c for c in cands if c not in have]
        # a window symbol already stored only its window rows: it counts as "no history" too, so it is backfilled
        if want:
            old_raw, _ = pull_window(cl, want, START, stored_last.isoformat(), "raw", workers=workers, batch_size=batch_size)
            old_all, _ = pull_window(cl, want, START, stored_last.isoformat(), "all", workers=workers, batch_size=batch_size)
            old_all = old_all.merge(old_raw[["symbol", "date"]], on=["symbol", "date"], how="inner")  # `all` only where raw has the bar
            br, ba = store.append_rows("raw", store.to_table(old_raw)), store.append_rows("all", store.to_table(old_all))
            got = sorted(set(old_raw["symbol"]))
            info["backfill"] = {"asked": len(want), "with_bars": len(got), "raw_rows": br["rows_added"], "all_rows": ba["rows_added"],
                                "no_bars": _trim(sorted(set(want) - set(got)))}
            res["rows_added"] = {"raw": res["rows_added"]["raw"] + br["rows_added"], "all": res["rows_added"]["all"] + ba["rows_added"]}
            res["letters_written"] = sorted(set(res.get("letters_written", [])) | set(br["letters_written"]) | set(ba["letters_written"]))

    # ---- re-pull `all` history where an action (or a jump, or a ratio move) changed it ---------------------------
    carried = set(st.get("repull_pending", []))   # from an earlier run whose re-pull did not finish
    repull = sorted({a["symbol"] for a in pending} | jump_syms | ratio_syms | carried)
    res["all_repull"] = {"symbols": len(repull), "reasons": {"actions": len({a["symbol"] for a in pending}), "jumps": len(jump_syms), "ratio": len(ratio_syms), "carried": len(carried - jump_syms - ratio_syms)}}
    if repull:
        # only symbols that raw holds: an action can name a symbol outside the plan (preferreds with odd shapes), and `all` must
        # never hold a symbol `raw` does not (the app joins them)
        raw_keys = store.rows_of("raw", set(repull), ["symbol", "date"])
        in_raw = set(raw_keys["symbol"])
        skipped = sorted(set(repull) - in_raw)
        if skipped:
            info["repull_not_in_raw"] = _trim(skipped)
        repull = sorted(in_raw)
        full, rej = pull_window(cl, repull, START, last_session.isoformat(), "all", workers=workers, batch_size=batch_size)
        no_adj = raw_keys.merge(full[["symbol", "date"]], on=["symbol", "date"], how="left", indicator=True).query("_merge == 'left_only'") if len(full) else raw_keys.iloc[0:0]
        if len(no_adj):
            warnings.append(f"after the re-pull {len(no_adj)} raw bars of {no_adj['symbol'].nunique()} symbols have no adjusted bar: {', '.join(_trim(sorted(set(no_adj['symbol'])), 8))}")
        if len(full):  # only (symbol, date) pairs raw holds: Alpaca flat-fills `all` on days it returns no raw bar (DDC 2026-11-27)
            full = full.merge(raw_keys.drop_duplicates(), on=["symbol", "date"], how="inner")
        rp = store.replace_symbols("all", store.to_table(full), set(repull))
        res["all_repull"].update(rows_rewritten=rp["rows_rewritten"], letters_written=rp["letters_written"])
        if rp["symbols_without_rows"]:
            info["repull_no_bars"] = _trim(rp["symbols_without_rows"])
        if rp["kept_longer"]:
            warnings.append(f"{len(rp['kept_longer'])} symbols: Alpaca's adjusted history is now shorter than the one stored (ticker change after a split?), "
                            f"kept the stored rows (possibly not split-adjusted): {', '.join(_trim(rp['kept_longer'], 8))}")
        stale = _settle_actions(pending, applied, full, last_session)
        if stale:
            warnings.append(f"{len(stale)} corporate actions not yet reflected in Alpaca's adjusted bars (retried tomorrow): {'; '.join(_trim(stale, 5))}")
    cutoff = (last_session - timedelta(days=LOOKBACK_DAYS + 30)).isoformat()
    st["actions_applied"] = {k: v for k, v in applied.items() if v >= cutoff}
    st["repull_pending"] = []
    st["backfill_pending"] = []
    st["updated_utc"] = _now()
    save_state(st)

    res.update(last_date=(st["last_date"]), warnings=warnings, info=info, symbols_requested=plan_symbols,
               api=dict(cl.stats), sessions_behind=len([d for d in cal_days if st["last_date"] < d <= last_session.isoformat()]))
    return res


def _settle_actions(pending: list[dict], applied: dict[str, str], full_all: pd.DataFrame, last_session: date) -> list[str]:
    """Mark pending actions as handled once `all` shows them; return descriptions of those older than STALE_ACTION_DAYS
    that it still does not."""
    syms = {a["symbol"] for a in pending}
    stale: list[str] = []
    raw_all = store.rows_of("raw", syms, ["symbol", "date", "close"])
    raw_hist = {s: g for s, g in raw_all.groupby("symbol")} if len(raw_all) else {}
    adj_hist = {s: g for s, g in full_all.groupby("symbol")} if len(full_all) else {}
    for a in pending:
        r, p = raw_hist.get(a["symbol"]), adj_hist.get(a["symbol"])
        ok = None
        if r is not None and p is not None:
            h = r[["date", "close"]].rename(columns={"close": "raw"}).merge(p[["date", "close"]].rename(columns={"close": "adj"}), on="date").sort_values("date")
            ok = action_reflected(a, h)
        if ok is False and (last_session - a["ex"]).days <= STALE_ACTION_DAYS:
            continue  # give Alpaca a few days; retried tomorrow
        if ok is False:
            stale.append(f"{a['symbol']} {a['kind']} {a['ex']}")
            continue
        applied[a["id"]] = a["ex"].isoformat()
    return stale


def _write_flags(flags: list[dict], end: str) -> None:
    daily_dir().mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(flags, columns=["kind", "symbol", "date", "detail"])
    p = daily_dir() / f"flags_{end}.csv"
    tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
    df.to_csv(tmp, index=False)
    tmp.replace(p)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
