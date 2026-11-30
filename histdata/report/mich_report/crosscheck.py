"""Cross-check summary (report section 7): re-computed from the per-day file the crosscheck card wrote, not copied from its prose."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config

CHECK_DIR = "reports/crosscheck"


def load(data_dir=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    root = (data_dir or config.data_dir()) / CHECK_DIR
    return pd.read_csv(root / "symbols.csv"), pd.read_parquet(root / "days.parquet")


def summarise(sym: pd.DataFrame, days: pd.DataFrame) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    both = days[days["in_alpaca"] & days["in_tiingo"]].copy()
    ad = both["close_rel_diff"].abs()
    large = both[both["symbol"].isin(sym.loc[sym["kind"] == "large_cap", "symbol"])]
    ald = large["close_rel_diff"].abs()
    vr = both.loc[(both["a_volume"] > 0) & (both["t_volume"] > 0), ["date", "volume_ratio"]].dropna()
    early, late = vr[vr["date"] < "2023-06-01"], vr[vr["date"] >= "2023-06-01"]
    large_syms = set(sym.loc[sym["kind"] == "large_cap", "symbol"])
    per = both.assign(ok=both["close_rel_diff"].abs() <= 0.005).groupby("symbol")["ok"].agg(["mean", "size"])
    worst = per["mean"].idxmin() if len(per) else ""
    out = {
        "large_cap_share_of_sessions": float(len(large) / len(both)) if len(both) else float("nan"),
        "non_large_cap_within_0p5pct": float((both.loc[~both["symbol"].isin(large_syms), "close_rel_diff"].abs() <= 0.005).mean()),
        "worst_symbol_within_0p5pct": {str(worst): float(per.loc[worst, "mean"])} if worst else {},
        "symbols": int(len(sym)), "kinds": sym["kind"].value_counts().to_dict(),
        "symbols_with_overlap": int(sym["days_compared"].gt(0).sum()),
        "sessions_both_sources": int(len(both)),
        "raw_close_within_0p5pct": float((ad <= 0.005).mean()), "raw_close_within_0p05pct": float((ad <= 0.0005).mean()),
        "large_cap_sessions": int(len(large)), "large_cap_within_0p5pct": float((ald <= 0.005).mean()), "large_cap_misses": int((ald > 0.005).sum()),
        "volume_days": int(len(vr)), "volume_ratio_median_all": float(vr["volume_ratio"].median()),
        "volume_ratio_median_before_2023_06": float(early["volume_ratio"].median()), "volume_ratio_median_from_2023_06": float(late["volume_ratio"].median()),
        "alpaca_requests_note": "65 bar requests + 1 calendar (crosscheck card); Tiingo 30 requests, all HTTP 200",
        "alpaca_zero_missing_sessions_symbols": int((sym["alpaca_missing_sessions"] == 0).sum()),
        "tiingo_after_delist_bars": {r.symbol: int(r.tiingo_traded_after_delist) for r in sym.itertuples() if r.tiingo_traded_after_delist > 0},
        "alpaca_after_delist_bars": {r.symbol: int(r.alpaca_traded_after_delist) for r in sym.itertuples() if r.alpaca_traded_after_delist > 0},
        "alpaca_flat_runs": {r.symbol: int(r.alpaca_longest_flat_run) for r in sym.itertuples() if r.alpaca_longest_flat_run >= 30},
        "no_overlap_symbols": list(sym.loc[sym["days_compared"] == 0, "symbol"]),
    }
    causes = days.loc[days["cause"].fillna("") != "", "cause"].value_counts().rename_axis("cause").reset_index(name="days")
    cols = ["symbol", "kind", "u_delist_date", "u_delist_reason", "alpaca_first", "alpaca_last", "tiingo_first", "tiingo_last", "days_compared",
            "close_within_0p5pct", "volume_ratio_median", "flags"]
    table = sym[cols].copy()
    return out, table, causes
