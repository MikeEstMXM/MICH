"""Renamed and reused tickers (report section 6).

Alpaca serves bars per *symbol*. If a ticker was used by two companies, the plain pull returns one series for both (the probe saw a flat bridge and a
huge jump between them). The bulk pull therefore also re-pulled every reused ticker with `asof` set inside each era (`bars_asof/`,
`bars/reuse_eras.parquet`). This module measures, per universe row:
  * how many rows are affected (reuse by distinct CIK, same-symbol rows the CIK test missed, rename chains),
  * how many reused rows get traded bars outside their own listing window (= another company's bars) and whether `asof` removed them,
  * for renames (old symbol -> successor symbol): do both tickers return the same history?
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .barfacts import BarFacts
from .load import Bars, read_table, to_epoch_days


def affected_rows(rows: pd.DataFrame, eras: pd.DataFrame) -> dict:
    sym_rows = rows[rows["has_symbol"]]
    cnt = sym_rows.groupby("symbol")["security_id"].transform("size")
    nciks = sym_rows.groupby("symbol")["cik"].transform("nunique")
    multi = sym_rows[cnt >= 2]
    undetected = sym_rows[(cnt >= 2) & (nciks < 2)]
    reuse_ids = set(eras["security_id"])
    succ = rows["successor_symbol"].notna() & (rows["successor_symbol"] != rows["symbol"])
    prior_has = rows["prior_symbols"].map(lambda x: bool(len(x)) if x is not None else False)
    union = set(reuse_ids) | set(rows.loc[succ, "security_id"]) | set(rows.loc[prior_has, "security_id"]) | set(undetected["security_id"])
    return {
        "universe_rows": int(len(rows)), "rows_with_symbol": int(len(sym_rows)),
        "reuse_rows_by_cik": int(len(reuse_ids)), "reuse_symbols_by_cik": int(eras["symbol"].nunique()),
        "share_of_rows_with_symbol_reuse_by_cik": len(reuse_ids) / len(sym_rows),
        "rows_on_symbols_with_2plus_rows": int(len(multi)), "symbols_with_2plus_rows": int(multi["symbol"].nunique()),
        "rows_2plus_rows_but_under_2_ciks_missed_by_cik_test": int(len(undetected)), "symbols_missed_by_cik_test": int(undetected["symbol"].nunique()),
        "rename_old_rows": int(succ.sum()), "rename_new_rows": int(prior_has.sum()),
        "rows_affected_union": len(union), "share_of_all_rows_affected": len(union) / len(rows),
        "no_cik_rows": int(rows["cik"].isna().sum()),
    }


def era_contamination(rows: pd.DataFrame, eras: pd.DataFrame, asof_traded: dict | None = None) -> tuple[dict, pd.DataFrame]:
    """Reused-ticker rows: what the plain pull returns outside the row's own window, and whether the asof re-pull removed it.

    Two kinds of outside bars. AFTER the row's end (delist date + slack): a later company, flat fill or a wrong delist date: reliable evidence.
    BEFORE its start (list date - slack): ambiguous, because list_date is the first snapshot that saw the symbol and is often years late.
    asof_traded maps (symbol, asof_date) -> int32 array of days with volume > 0 in that asof pull (None = skip the asof part).
    """
    e = eras[["security_id", "asof_date", "skip_reason", "era_ok", "asof_changes_era"]].merge(
        rows[["symbol", "security_id", "has_bars", "symbol_traded_bars", "traded_bars_in_window", "traded_bars_after_window", "traded_bars_before_window",
              "traded_bars_before_list_minus_365", "window_lo", "window_hi", "list_date", "delist_date", "symbol_bridges", "group", "security_type"]],
        on="security_id", how="left")
    e["plain_after_end"] = e["traded_bars_after_window"]
    e["plain_before_start"] = e["traded_bars_before_window"]
    e["plain_foreign_traded"] = e["plain_after_end"] + e["plain_before_start"]
    e["plain_has_foreign"] = e["plain_foreign_traded"] > 0
    e["plain_has_after_end"] = e["plain_after_end"] > 0
    e["plain_only_before_start"] = (e["plain_before_start"] > 0) & (e["plain_after_end"] == 0)
    e["plain_no_own_traded"] = e["traded_bars_in_window"] == 0
    pre2016 = e["delist_date"].notna() & (e["delist_date"] < pd.Timestamp(config.WINDOW_START))
    e["ends_before_window"] = pre2016
    out = {"reuse_rows": int(len(e)), "reuse_rows_end_before_2016": int(pre2016.sum()), "reuse_rows_with_bars": int(e["has_bars"].sum())}
    live = e[~pre2016]
    out["reuse_rows_2016plus"] = int(len(live))
    out["plain_2016plus_with_foreign_bars"] = int(live["plain_has_foreign"].sum())
    out["plain_2016plus_after_end"] = int(live["plain_has_after_end"].sum())
    out["plain_2016plus_after_end_ge_20"] = int((live["plain_after_end"] >= 20).sum())
    out["plain_2016plus_only_before_start"] = int(live["plain_only_before_start"].sum())
    out["plain_2016plus_no_own_traded_bars"] = int(live["plain_no_own_traded"].sum())
    out["plain_2016plus_clean"] = int((~live["plain_has_foreign"] & ~live["plain_no_own_traded"]).sum())
    out["plain_2016plus_bridge_symbol"] = int((live["symbol_bridges"] > 0).sum())
    out["plain_2016plus_clean_with_bridge_symbol"] = int(((live["symbol_bridges"] > 0) & ~live["plain_has_foreign"] & ~live["plain_no_own_traded"]).sum())
    out["pre2016_rows_symbol_has_bars"] = int((pre2016 & e["has_bars"]).sum())
    # sensitivity of "has foreign bars" to the lower slack (the upper side is the same in all three)
    after = live["plain_after_end"]
    out["sensitivity_foreign_rows"] = {
        "lower_slack_60d": int((live["plain_before_start"] + after > 0).sum()),
        "lower_slack_365d": int((live["traded_bars_before_list_minus_365"] + after > 0).sum()),
        "no_lower_bound_after_end_only": int((after > 0).sum())}
    # ---- asof
    pulled = e[e["skip_reason"].fillna("") == ""].copy()
    out["asof_pulled_rows"] = int(len(pulled))
    out["asof_skipped_rows"] = int((e["skip_reason"].fillna("") != "").sum())
    out["asof_skip_reasons"] = e.loc[e["skip_reason"].fillna("") != "", "skip_reason"].value_counts().to_dict()
    if asof_traded is not None and len(pulled):
        lo, hi = pulled["window_lo"].to_numpy(), pulled["window_hi"].to_numpy()
        aft, bef, own, missing = [], [], [], 0
        empty = np.empty(0, dtype="int32")
        for (sym, asof, l, h) in zip(pulled["symbol"], pulled["asof_date"], lo, hi):
            days = asof_traded.get((sym, asof))
            if days is None:
                missing += 1
                days = empty
            aft.append(0 if np.isnan(h) else int((days > h).sum()))
            bef.append(0 if np.isnan(l) else int((days < l).sum()))
            own.append(int(((np.isnan(l) | (days >= l)) & (np.isnan(h) | (days <= h))).sum()))
        pulled["asof_after_end"], pulled["asof_before_start"], pulled["asof_own_traded"] = aft, bef, own
        pulled["asof_foreign_traded"] = pulled["asof_after_end"] + pulled["asof_before_start"]
        pulled["asof_has_foreign"] = pulled["asof_foreign_traded"] > 0
        pulled["asof_has_after_end"] = pulled["asof_after_end"] > 0
        pulled["plain_own_traded"] = pulled["traded_bars_in_window"]
        pl = pulled
        out["asof_rows_missing_from_asof_data"] = int(missing)
        out["asof_rows_plain_foreign"] = int(pl["plain_has_foreign"].sum())
        out["asof_rows_asof_foreign"] = int(pl["asof_has_foreign"].sum())
        out["asof_removed_all_foreign"] = int((pl["plain_has_foreign"] & ~pl["asof_has_foreign"]).sum())
        still = pl[pl["plain_has_foreign"] & pl["asof_has_foreign"]]
        out["asof_still_foreign_unchanged"] = int((still["asof_foreign_traded"] == still["plain_foreign_traded"]).sum())
        out["asof_still_foreign_reduced"] = int((still["asof_foreign_traded"] < still["plain_foreign_traded"]).sum())
        out["asof_still_foreign_more"] = int((still["asof_foreign_traded"] > still["plain_foreign_traded"]).sum())
        out["asof_introduced_foreign"] = int((~pl["plain_has_foreign"] & pl["asof_has_foreign"]).sum())
        # after-end only (the reliable kind)
        out["asof_rows_plain_after_end"] = int(pl["plain_has_after_end"].sum())
        out["asof_removed_all_after_end"] = int((pl["plain_has_after_end"] & ~pl["asof_has_after_end"]).sum())
        out["asof_lost_own_bars"] = int((pl["asof_own_traded"] < pl["plain_own_traded"]).sum())
        out["asof_gained_own_bars"] = int((pl["asof_own_traded"] > pl["plain_own_traded"]).sum())
        out["asof_clean_after"] = int((~pl["asof_has_foreign"] & (pl["asof_own_traded"] > 0)).sum())
        out["asof_still_no_own_bars"] = int((pl["asof_own_traded"] == 0).sum())
        e = e.merge(pulled[["security_id", "asof_after_end", "asof_before_start", "asof_foreign_traded", "asof_own_traded", "asof_has_foreign"]], on="security_id", how="left")
    return out, e


def load_asof_traded(adj: str = "raw") -> dict:
    """(symbol, asof) -> days with volume > 0, from the asof re-pull."""
    t = read_table(adj, columns=["symbol", "date", "volume", "asof"], asof=True).to_pandas()
    t = t[t["volume"] > 0]
    t["day"] = to_epoch_days(t["date"])
    return {k: g["day"].to_numpy() for k, g in t.groupby(["symbol", "asof"], sort=False)}


def rename_pairs(rows: pd.DataFrame, b: Bars, facts: BarFacts, same_close_tol: float = 1e-6) -> tuple[dict, pd.DataFrame]:
    """Old symbol -> successor symbol pairs from the universe's rename chains: do both return bars, and the *same* bars?"""
    r = rows[rows["successor_symbol"].notna() & (rows["successor_symbol"] != rows["symbol"]) & rows["has_symbol"]]
    pairs = r[["symbol", "successor_symbol"]].drop_duplicates().rename(columns={"successor_symbol": "new_symbol", "symbol": "old_symbol"})
    name_to_code = pd.Series(np.arange(len(b.names)), index=b.names)
    recs = []
    for old, new in zip(pairs["old_symbol"], pairs["new_symbol"]):
        co, cn = name_to_code.get(old, -1), name_to_code.get(new, -1)
        rec = {"old_symbol": old, "new_symbol": new, "old_bars": 0, "new_bars": 0, "overlap_days": 0, "overlap_identical_close": 0}
        if co >= 0:
            rec["old_bars"] = int(facts.end[co] - facts.start[co])
        if cn >= 0:
            rec["new_bars"] = int(facts.end[cn] - facts.start[cn])
        if co >= 0 and cn >= 0:
            so, eo, sn, en = facts.start[co], facts.end[co], facts.start[cn], facts.end[cn]
            dates, io, inn = np.intersect1d(b.day[so:eo], b.day[sn:en], return_indices=True)
            rec["overlap_days"] = int(len(dates))
            if len(dates):
                co_, cn_ = b.c[so:eo][io], b.c[sn:en][inn]
                rec["overlap_identical_close"] = int((np.abs(co_ - cn_) <= same_close_tol * np.maximum(np.abs(cn_), 1e-12)).sum())
            rec["old_first_day"], rec["old_last_day"] = int(b.day[so]), int(b.day[eo - 1])
            rec["new_first_day"], rec["new_last_day"] = int(b.day[sn]), int(b.day[en - 1])
        recs.append(rec)
    t = pd.DataFrame(recs)
    if t.empty:
        return {"pairs": 0}, t
    ident = t["overlap_days"] > 0
    share = np.where(ident, t["overlap_identical_close"] / t["overlap_days"].where(t["overlap_days"] > 0, 1), np.nan)
    t["overlap_identical_share"] = share
    t["pair_class"] = np.select(
        [(t["old_bars"] == 0) & (t["new_bars"] == 0), t["old_bars"] == 0, t["new_bars"] == 0,
         (t["overlap_days"] > 0) & (t["overlap_identical_share"] >= 0.99), (t["overlap_days"] > 0) & (t["overlap_identical_share"] > 0.01), t["overlap_days"] > 0],
        ["neither ticker has bars", "only the new ticker has bars", "only the old ticker has bars",
         "both tickers return the same history (identical closes on the overlap)", "both return bars on the same dates, closes identical on 1-99% of them",
         "both return bars on the same dates, different prices (under 1% identical)"],
        "both have bars, no common dates")
    same = t["pair_class"].str.startswith("both tickers return the same")
    out = {"pairs": int(len(t)), "classes": t["pair_class"].value_counts().to_dict(),
           "pairs_both_with_bars": int(((t["old_bars"] > 0) & (t["new_bars"] > 0)).sum()),
           "identical_overlap_days_total": int(t.loc[same, "overlap_days"].sum()),
           "identical_pairs_ge_60_shared_days": int((same & (t["overlap_days"] >= 60)).sum()),
           "identical_pairs_distinct_new_tickers": int(t.loc[same, "new_symbol"].nunique()),
           "identical_pairs_distinct_old_tickers": int(t.loc[same, "old_symbol"].nunique()),
           "identical_pairs_min_overlap_days": int(t.loc[same, "overlap_days"].min()) if same.any() else 0}
    return out, t
