"""Run every computation once and collect numbers (dict) and tables (name -> DataFrame). Rendering is a separate step (render.py)."""
from __future__ import annotations

import time
from datetime import date

import numpy as np
import pandas as pd

from . import config, coverage, crosscheck, delisting, gaps, limits, reuse
from .barfacts import compute_facts
from .load import load_bars, load_calendar, load_manifest, load_run_window, load_universe, read_table, to_dates, to_epoch_days


def _say(msg: str, t0: float) -> None:
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)


def compute(with_adjusted: bool = True) -> tuple[dict, dict]:
    t0 = time.time()
    N: dict = {}
    T: dict = {}
    cal = load_calendar()
    sessions = to_epoch_days(cal["date"])
    run = load_run_window()
    win_end = pd.Timestamp(run.get("end", cal["date"].max()))
    sessions_in_window = int(((cal["date"] >= config.WINDOW_START) & (cal["date"] <= win_end)).sum())
    _say("loading raw bars", t0)
    b = load_bars("raw")
    facts = compute_facts(b, sessions)
    ps = facts.per_symbol
    _say(f"{len(b):,} bars, {len(ps):,} symbols", t0)
    u = load_universe()
    manifest = load_manifest()
    rows = coverage.attach_bars(u, b, facts, manifest)

    # ---------------------------------------------------------------- 1. headline
    summ_all = coverage.summarise(rows)
    N["headline"] = {
        "run_window": run, "calendar_sessions_in_window": sessions_in_window,
        "universe_rows": int(len(rows)), "universe_active": int((rows["status"] == "active").sum()), "universe_delisted": int((rows["status"] == "delisted").sum()),
        "universe_terminal": int((rows["group"] == "delisted_terminal").sum()),
        "distinct_symbols_in_universe": int(rows["symbol"].nunique()),
        "rows_with_symbol": summ_all["with_symbol"], "share_rows_with_symbol": summ_all["share_with_symbol"],
        "rows_with_bars": summ_all["rows_with_bars"], "share_rows_with_bars": summ_all["share_rows_with_bars"],
        "share_rows_with_symbol_with_bars": summ_all["share_of_rows_with_symbol_with_bars"],
        "rows_with_traded_bars_in_window": summ_all["rows_with_traded_bars_in_window"],
        "share_rows_with_traded_bars_in_window": summ_all["share_rows_with_traded_bars_in_window"],
        "outcomes": rows["outcome"].value_counts().to_dict(),
        "first_bar": str(to_dates([ps["first_day"].min()]).dt.date.iloc[0]), "last_bar": str(to_dates([ps["last_day"].max()]).dt.date.iloc[0]),
        "bar_rows_raw": int(len(b)), "symbols_with_bars": int(len(ps)),
        "symbols_attempted": int(manifest["pull"].sum()), "symbols_in_plan": int(len(manifest)),
        "symbols_with_bars_in_universe": int(ps["symbol"].isin(set(rows["symbol"].dropna())).sum()),
        "symbols_with_bars_not_in_universe": int((~ps["symbol"].isin(set(rows["symbol"].dropna()))).sum()),
        "zero_volume_rows": int(ps["zero_volume_rows"].sum()), "flat_rows": int(ps["flat_rows"].sum()),
        "total_traded_rows": int(len(b) - ps["zero_volume_rows"].sum()),
    }
    N["headline"].update(limits.disk_sizes())

    # ---------------------------------------------------------------- 2. coverage tables
    T["coverage_by_group"] = coverage.by_group(rows)
    T["coverage_terminal_by_delist_year"] = coverage.by_delist_year(rows)
    T["coverage_by_window"] = coverage.by_window(rows)
    T["coverage_by_type_active"] = coverage.by_security_type(rows, "active")
    live_terminal = rows["group"].eq("delisted_terminal") & (rows["delist_date"] >= pd.Timestamp(config.WINDOW_START))
    T["coverage_by_type_terminal_2016plus"] = coverage.by_security_type(rows, "delisted_terminal", extra_mask=live_terminal)
    T["coverage_by_type_terminal_before_2016"] = coverage.by_security_type(rows, "delisted_terminal", extra_mask=rows["group"].eq("delisted_terminal") & (rows["delist_date"] < pd.Timestamp(config.WINDOW_START)))
    T["coverage_by_type_terminal_no_date"] = coverage.by_security_type(rows, "delisted_terminal", extra_mask=rows["group"].eq("delisted_terminal") & rows["delist_date"].isna())
    t = rows[rows["group"] == "delisted_terminal"]
    pre = t[t["delist_date"] < pd.Timestamp(config.WINDOW_START)]
    n16 = t[t["delist_date"] >= pd.Timestamp(config.WINDOW_START)]
    nod = t[t["delist_date"].isna()]
    N["terminal_buckets"] = {
        "terminal_rows": int(len(t)), "dated_before_window": coverage.summarise(pre), "dated_2016_on": coverage.summarise(n16), "no_date": coverage.summarise(nod),
        "pre2016_rows_with_symbol_and_bars": int((pre["has_symbol"] & pre["has_bars"]).sum()),
        "pre2016_rows_symbol_shared_with_other_row": int((pre["has_bars"] & (pre["symbol_rows_in_universe"] > 1)).sum()),
        "pre2016_rows_single_row_symbol_with_bars": int((pre["has_bars"] & (pre["symbol_rows_in_universe"] == 1)).sum()),
        "pre2016_rows_with_bars_and_traded_in_window": int(pre["has_traded_bars_in_window"].sum()),
    }
    N["list_date_lateness"] = coverage.list_date_lateness(rows)
    N["terminal_buckets"]["dated_2016_on_plus_undated"] = coverage.summarise(pd.concat([n16, nod]))
    T["terminal_by_security_type_group"] = pd.concat([
        coverage.by_security_type(rows, "delisted_terminal", extra_mask=live_terminal).assign(period="2016 on"),
        coverage.by_security_type(rows, "active").assign(period="active")])

    # ---------------------------------------------------------------- 3. gaps
    _say("gaps", t0)
    N["gaps"] = gaps.distribution(ps, facts.gap_runs)
    N["gaps"]["dormant_breakdown"] = gaps.dormant_breakdown(facts.gap_runs, rows, manifest)
    T["gaps_run_lengths"] = gaps.run_length_classes(facts.gap_runs)
    T["gaps_worst_offenders"] = gaps.worst_offenders(ps, facts.gap_runs, rows, n=25)
    T["gaps_by_symbol"] = gaps.worst_offenders(ps, facts.gap_runs, rows, n=0)
    T["gaps_runs"] = gaps.runs_table(facts.gap_runs, ps)
    cl = gaps.clustering(facts.gap_runs, ps, sessions, rows)
    N["gaps"]["clustering"] = {k: v for k, v in cl.items() if not isinstance(v, pd.DataFrame)}
    for k, v in cl.items():
        if isinstance(v, pd.DataFrame):
            T["gaps_cluster_" + k] = v

    # ---------------------------------------------------------------- 4/5. delisting date vs last bar, OTC, tails
    _say("delisting timing", t0)
    pop = delisting.exact_population(rows, b)
    N["delist_timing"] = delisting.timing_summary(pop)
    T["delist_timing_buckets"] = delisting.buckets_table(N["delist_timing"])
    T["delist_timing_by_reason"] = delisting.by_reason(pop)
    cont = delisting.continuing(pop)
    N["delist_continuing"] = delisting.continuing_summary(pop, cont)
    N["delist_population"] = {"rows": int(len(pop)), "clean": int(pop["clean"].sum()), "basis_counts": pop["delist_date_basis"].value_counts().to_dict(),
                              "terminal_2016plus_dated_rows_without_exact_basis": int(len(n16) - len(pop)),
                              "terminal_2016plus_dated_rows": int(len(n16)), "terminal_2016plus_rows_with_symbol": int(n16["has_symbol"].sum())}
    N["otc"] = delisting.otc_summary(rows, pop)
    N["tails"] = delisting.tail_summary(rows, pop, facts.flat_runs, int(ps["last_day"].max()))
    T["tail_by_delist_year"] = delisting.tail_by_delist_year(pop, rows)
    T["tail_examples"] = delisting.tail_examples(rows, 15)
    T["delist_vs_last_bar"] = _pop_csv(pop)
    T["bars_after_delisting"] = cont
    otc = pop[pop["delist_reason"] == "moved_otc"]
    T["otc_rows"] = _pop_csv(otc)
    fl = facts.flat_runs
    N["flat_runs"] = {
        "runs_total": int(len(fl)), "symbols_with_flat_rows": int((ps["flat_rows"] > 0).sum()), "flat_rows": int(ps["flat_rows"].sum()),
        "zero_volume_rows": int(ps["zero_volume_rows"].sum()), "zero_volume_not_flat": int(ps["zero_volume_rows"].sum() - ps["flat_rows"].sum()),
        "tail_runs": int((fl["is_tail"] & fl["after_last_trade"]).sum()), "bridge_runs": int(fl["bridge"].sum()),
        "bridge_symbols": int(fl.loc[fl["bridge"], "symbol"].nunique()), "runs_ge_5": int((fl["length"] >= 5).sum()), "runs_ge_30": int((fl["length"] >= 30).sum()),
        "longest_run": int(fl["length"].max()), "symbols_with_rows_after_last_trade": int((ps["rows_after_last_trade"] > 0).sum()),
        "rows_after_last_trade": int(ps["rows_after_last_trade"].sum()),
    }

    # ---------------------------------------------------------------- 6. reuse / rename
    _say("reuse and rename", t0)
    eras = pd.read_parquet(config.data_dir() / "bars" / "reuse_eras.parquet")
    N["reuse_affected"] = reuse.affected_rows(rows, eras)
    asof = reuse.load_asof_traded("raw")
    N["reuse_eras"], e = reuse.era_contamination(rows, eras, asof)
    N["reuse_eras"]["asof_pairs_loaded"] = len(asof)
    N["reuse_eras"]["era_ok_true"] = int(eras["era_ok"].fillna(False).sum())
    N["reuse_eras"]["asof_changes_era_true"] = int(eras["asof_changes_era"].fillna(False).sum())
    ren, pairs = reuse.rename_pairs(rows, b, facts)
    N["rename"] = ren
    same_old = pairs.loc[pairs["pair_class"].str.startswith("both tickers return the same"), "old_symbol"]
    cik_of = rows[rows["has_symbol"]].drop_duplicates("symbol").set_index("symbol")["cik"]
    ciks = same_old.map(cik_of)
    N["rename"]["identical_pairs_distinct_companies_by_cik"] = int(ciks.nunique())
    N["rename"]["identical_pairs_without_cik"] = int(ciks.isna().sum())
    T["reuse_rows"] = e.drop(columns=["window_lo", "window_hi"], errors="ignore")
    T["rename_pairs"] = pairs
    _say("crosscheck", t0)

    # ---------------------------------------------------------------- 7. cross-check
    sym, days = crosscheck.load()
    N["crosscheck"], T["crosscheck_symbols"], T["crosscheck_causes"] = crosscheck.summarise(sym, days)

    # ---------------------------------------------------------------- 8. limits
    N["limits"] = limits.unpullable(rows)
    rec, ex = limits.universe_recall(manifest, ps)
    N["universe_recall"] = rec
    T["nasdaq_symbols_not_in_universe_with_bars"] = ex
    if with_adjusted:
        _say("adjusted vs raw", t0)
        N["adjusted"] = limits.adjusted_checks()
    N["raw_vs_validation"] = _reconcile(ps, N)
    T["universe_rows"] = _rows_csv(rows)
    _say("done", t0)
    return N, T


def _pop_csv(pop: pd.DataFrame) -> pd.DataFrame:
    p = pop.copy()
    p["last_bar"] = to_dates(p["last_bar_day"]).dt.date.values
    p["last_traded"] = to_dates(p["last_traded_day"].where(p["last_traded_day"] >= 0)).dt.date.values
    p["delist_date"] = p["delist_date"].dt.date
    cols = ["symbol", "security_id", "security_type", "delist_reason", "delist_date_basis", "delist_date", "last_traded", "last_bar", "delta_last_traded",
            "delta_last_bar", "bucket_last_traded", "clean", "symbol_rows_in_universe", "symbol_bridges", "symbol_flat_tail", "bars_after_delist", "flat_bars_after_delist"]
    return p[cols].sort_values(["delist_date", "symbol"]).reset_index(drop=True)


def _rows_csv(rows: pd.DataFrame) -> pd.DataFrame:
    r = rows.copy()
    for c in ("list_date", "delist_date"):
        r[c] = r[c].dt.date
    r["first_bar"] = to_dates(r["first_bar_day"]).dt.date.values
    r["last_bar"] = to_dates(r["last_bar_day"]).dt.date.values
    r["last_traded"] = to_dates(r["last_traded_day"].where(r["last_traded_day"] >= 0)).dt.date.values
    cols = ["security_id", "symbol", "name", "status", "terminal_delisting", "security_type", "delist_reason", "list_date", "delist_date", "delist_date_basis",
            "outcome", "symbol_bars", "first_bar", "last_bar", "last_traded", "traded_bars_in_window", "symbol_rows_in_universe", "symbol_bridges", "symbol_flat_tail",
            "symbol_missing_sessions"]
    return r[cols]


def _reconcile(ps: pd.DataFrame, N: dict) -> dict:
    """Compare this report's recomputation with the numbers the bulk-pull card saved (reports/bars_validation.json)."""
    import json
    p = config.data_dir() / "reports" / "bars_validation.json"
    if not p.exists():
        return {"available": False}
    v = json.loads(p.read_text())["summary"]
    mine = {"symbols": len(ps), "symbols_with_missing_sessions": int((ps["missing_sessions"] > 0).sum()), "missing_sessions_total": int(ps["missing_sessions"].sum()),
            "symbols_with_flat_rows": int((ps["flat_rows"] > 0).sum()), "flat_rows_total": int(ps["flat_rows"].sum()),
            "symbols_with_flat_after_last_trade": int((ps["rows_after_last_trade"] > 0).sum()), "symbols_with_bridge_jump(flat>=5 then >10x)": int((ps["bridge_jumps"] > 0).sum())}
    return {"available": True, "compared": {k: {"report": mine[k], "bars_validation": v.get(k)} for k in mine},
            "all_equal": all(mine[k] == v.get(k) for k in mine)}
