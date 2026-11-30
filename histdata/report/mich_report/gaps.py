"""Missing sessions (report section 3): where a symbol has no bar on an exchange session between its first and last bar.

Alpaca's own calendar (`/v2/calendar`) is the reference, so holidays and early closes are never counted as gaps.
Runs of missing sessions are split into *dormant* (>= LONG_GAP_SESSIONS in a row: a ticker that went quiet and came back, usually
another company) and *short* (a hole of a few sessions: a no-trade day or a data hole).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .load import to_dates


def distribution(ps: pd.DataFrame, gap_runs: pd.DataFrame) -> dict:
    n = len(ps)
    with_gap = ps[ps["missing_sessions"] > 0]
    long_ = gap_runs[gap_runs["sessions"] >= config.LONG_GAP_SESSIONS]
    short = gap_runs[gap_runs["sessions"] < config.LONG_GAP_SESSIONS]
    out = {
        "symbols_with_bars": n,
        "symbols_zero_gaps": int((ps["missing_sessions"] == 0).sum()),
        "share_zero_gaps": float((ps["missing_sessions"] == 0).mean()),
        "symbols_with_gaps": len(with_gap),
        "missing_sessions_total": int(ps["missing_sessions"].sum()),
        "gap_runs_total": len(gap_runs),
        "median_missing_all_symbols": float(ps["missing_sessions"].median()),
        "p90_missing_all_symbols": float(ps["missing_sessions"].quantile(0.9)),
        "p99_missing_all_symbols": float(ps["missing_sessions"].quantile(0.99)),
        "max_missing": int(ps["missing_sessions"].max()),
        "median_missing_among_gap_symbols": float(with_gap["missing_sessions"].median()) if len(with_gap) else float("nan"),
        "p90_missing_among_gap_symbols": float(with_gap["missing_sessions"].quantile(0.9)) if len(with_gap) else float("nan"),
        "dormant_runs": len(long_), "dormant_sessions": int(long_["sessions"].sum()),
        "dormant_symbols": int(long_["symbol"].nunique()),
        "short_runs": len(short), "short_sessions": int(short["sessions"].sum()),
        "short_symbols": int(short["symbol"].nunique()),
        "single_session_runs": int((gap_runs["sessions"] == 1).sum()),
        "long_gap_threshold_sessions": config.LONG_GAP_SESSIONS,
    }
    out["symbols_with_only_short_gaps"] = int(len(set(short["symbol"]) - set(long_["symbol"])))
    out["symbols_with_dormant_gap"] = int(len(set(long_["symbol"])))
    out["share_missing_sessions_in_dormant_runs"] = out["dormant_sessions"] / out["missing_sessions_total"] if out["missing_sessions_total"] else float("nan")
    return out


def run_length_classes(gap_runs: pd.DataFrame) -> pd.DataFrame:
    bins = [0, 1, 5, 20, config.LONG_GAP_SESSIONS - 1, 250, 10**9]
    labels = ["1 session", "2-5", "6-20", f"21-{config.LONG_GAP_SESSIONS - 1}", f"{config.LONG_GAP_SESSIONS}-250 (dormant)", ">250 (dormant)"]
    cls = pd.cut(gap_runs["sessions"], bins=bins, labels=labels)
    t = gap_runs.groupby(cls, observed=False).agg(runs=("sessions", "size"), missing_sessions=("sessions", "sum"), symbols=("symbol", "nunique"))
    return t.rename_axis("run_length").reset_index()


def worst_offenders(ps: pd.DataFrame, gap_runs: pd.DataFrame, rows: pd.DataFrame, n: int = 25) -> pd.DataFrame:
    """Symbols with the most missing sessions, with what the universe says about them."""
    g = ps[ps["missing_sessions"] > 0].copy()
    runs = gap_runs.groupby("symbol").agg(longest_run=("sessions", "max"), runs=("sessions", "size"))
    g = g.merge(runs, left_on="symbol", right_index=True, how="left")
    uni = rows[rows["has_symbol"]].groupby("symbol").agg(
        universe_rows=("security_id", "size"), types=("security_type", lambda s: ",".join(sorted(set(s)))),
        statuses=("status", lambda s: ",".join(sorted(set(s)))), n_ciks=("cik", lambda s: s.nunique()))
    g = g.merge(uni, left_on="symbol", right_index=True, how="left")
    g["first_bar"] = to_dates(g["first_day"]).dt.date.values
    g["last_bar"] = to_dates(g["last_day"]).dt.date.values
    cols = ["symbol", "missing_sessions", "runs", "longest_run", "rows", "first_bar", "last_bar", "bridge_jumps", "universe_rows", "n_ciks", "types", "statuses"]
    return g.sort_values(["missing_sessions", "symbol"], ascending=[False, True])[cols].head(n if n else None).reset_index(drop=True)


def runs_table(gap_runs: pd.DataFrame, ps: pd.DataFrame) -> pd.DataFrame:
    t = gap_runs.copy()
    for c in ("prev_day", "next_day", "first_missing_day", "last_missing_day"):
        t[c] = to_dates(t[c]).dt.date.values
    t["price_ratio_across_gap"] = t["next_close"] / t["prev_close"]
    t["kind"] = np.where(t["sessions"] >= config.LONG_GAP_SESSIONS, "dormant", "short")
    return t.sort_values(["sessions", "symbol"], ascending=[False, True]).reset_index(drop=True)


def clustering(gap_runs: pd.DataFrame, ps: pd.DataFrame, session_days: np.ndarray, facts_rows: pd.DataFrame) -> dict:
    """Do the short holes cluster (in time, on the same company, in thin names)? Dormant runs are reported separately."""
    short = gap_runs[gap_runs["sessions"] < config.LONG_GAP_SESSIONS].copy()
    out: dict = {}
    # --- by year of the first missing session
    yr = to_dates(short["first_missing_day"]).dt.year
    out["short_runs_by_year"] = yr.value_counts().sort_index().rename_axis("year").reset_index(name="short_runs")
    # --- dates shared by several symbols (a feed outage would hit many symbols on the same session)
    sd = np.asarray(session_days)
    exp = []
    for r in short.itertuples():
        i0, i1 = np.searchsorted(sd, r.first_missing_day), np.searchsorted(sd, r.last_missing_day)
        exp.append(sd[i0:i1 + 1])
    if exp:
        days = np.concatenate(exp)
        per_day = pd.Series(days).value_counts().rename_axis("day").reset_index(name="symbols_missing")
        per_day["date"] = to_dates(per_day["day"]).dt.date.values
        # symbols alive that session (between first and last bar)
        first, last = ps["first_day"].to_numpy(), ps["last_day"].to_numpy()
        alive = np.array([int(((first <= d) & (last >= d)).sum()) for d in per_day["day"].to_numpy()])
        per_day["symbols_alive"] = alive
        per_day["share_of_alive"] = per_day["symbols_missing"] / per_day["symbols_alive"]
        out["worst_dates"] = per_day.sort_values(["symbols_missing", "day"], ascending=[False, True]).head(10)[["date", "symbols_missing", "symbols_alive", "share_of_alive"]].reset_index(drop=True)
        out["max_symbols_missing_one_session"] = int(per_day["symbols_missing"].max())
        out["max_share_alive_missing_one_session"] = float(per_day["share_of_alive"].max())
        out["session_days_with_a_short_hole"] = int(len(per_day))
    else:
        out["worst_dates"] = pd.DataFrame(columns=["date", "symbols_missing", "symbols_alive", "share_of_alive"])
        out["max_symbols_missing_one_session"] = 0
        out["max_share_alive_missing_one_session"] = 0.0
        out["session_days_with_a_short_hole"] = 0
    # --- same company (root of the ticker): warrants/units/rights share the date of their common
    root = short["symbol"].str.replace(r"(WW|W|U|R|RW|WS)$", "", regex=True)
    same = short.assign(root=root).groupby(["root", "first_missing_day"]).size()
    out["short_runs_sharing_date_with_sibling_symbol"] = int((same[same > 1]).sum())
    # --- thin names: median traded volume of symbols with short holes vs everyone else
    thin = ps.copy()
    thin["has_short_hole"] = thin["symbol"].isin(set(short["symbol"]))
    thin = thin[thin["median_traded_volume"].notna() & (thin["rows"] >= 250)]
    labels = ["Q1 thinnest", "Q2", "Q3", "Q4", "Q5 most liquid"]
    k = min(5, len(thin))
    if k:  # rank first so ties cannot collapse bins
        thin["volume_quintile"] = pd.qcut(thin["median_traded_volume"].rank(method="first"), k, labels=labels[:k - 1] + labels[-1:] if k > 1 else labels[:1])
    else:
        thin["volume_quintile"] = pd.Series(dtype="object")
    q = thin.groupby("volume_quintile", observed=True).agg(symbols=("symbol", "size"), with_short_hole=("has_short_hole", "sum"),
                                                          median_volume=("median_traded_volume", "median")).reset_index()
    q["share_with_short_hole"] = q["with_short_hole"] / q["symbols"]
    out["by_liquidity"] = q
    # --- what kind of security are the short-gap symbols, and the rate per type (symbols with bars)
    if len(facts_rows):
        t = facts_rows[facts_rows["has_symbol"]].drop_duplicates("symbol").set_index("symbol")["security_type"]
        typ_all = ps["symbol"].map(t).fillna("not in universe").value_counts().rename("symbols_with_bars")
        typ_hole = short["symbol"].drop_duplicates().map(t).fillna("not in universe").value_counts().rename("symbols_with_short_hole")
        tt = pd.concat([typ_hole, typ_all], axis=1).fillna(0).astype(int)
        tt["rate"] = tt["symbols_with_short_hole"] / tt["symbols_with_bars"]
        out["short_hole_symbols_by_type"] = tt[tt["symbols_with_short_hole"] > 0].sort_values("symbols_with_short_hole", ascending=False).rename_axis("security_type").reset_index()
    return out


def dormant_breakdown(gap_runs: pd.DataFrame, rows: pd.DataFrame, manifest: pd.DataFrame) -> dict:
    """Who are the symbols with a dormant gap: known reused tickers, or something the universe did not flag?"""
    d = gap_runs[gap_runs["sessions"] >= config.LONG_GAP_SESSIONS]
    syms = pd.Index(d["symbol"].unique())
    m = manifest.set_index("symbol")
    in_uni = syms.isin(m.index[m["in_universe"]])
    sym_rows = rows[rows["has_symbol"]].groupby("symbol").agg(n_rows=("security_id", "size"), n_ciks=("cik", "nunique"))
    nr = syms.map(sym_rows["n_rows"]).fillna(0)
    reused = syms.isin(m.index[m["reused_ticker"]])
    ratio = d["next_close"] / d["prev_close"]
    jump = np.fmax(ratio, 1 / ratio)
    return {
        "dormant_symbols": int(len(syms)),
        "in_nasdaq_universe": int(in_uni.sum()), "not_in_nasdaq_universe": int((~in_uni).sum()),
        "flagged_reused_ticker_by_cik": int(reused.sum()),
        "universe_symbol_with_2plus_rows": int((nr >= 2).sum()),
        "universe_symbol_single_row_not_flagged": int(((nr == 1) & ~reused).sum()),
        "dormant_runs_price_changes_over_2x": int((jump > 2).sum()), "dormant_runs": int(len(d)),
        "dormant_runs_median_price_ratio": float(np.median(jump)),
        "dormant_runs_start_year_counts": to_dates(d["first_missing_day"]).dt.year.value_counts().sort_index().to_dict(),
    }
