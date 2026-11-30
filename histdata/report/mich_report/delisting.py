"""Last bar vs known delisting date, OTC cut-offs and flat tails (report sections 4 and 5).

`delist_date` is the Form 25 effective date (or Nasdaq's status-update date): a *later bound* on the last trade, so most names end *before* it.
Population: terminal delistings with an exact date (basis form25_effective_date or nasdaq_status_updates), a symbol with >= 1 bar and
delist_date on or after the first day Alpaca serves. "Clean" = the symbol belongs to exactly one universe row and has no bridge, i.e. the
last bar cannot belong to a later company on a reused ticker.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .coverage import count_in_window
from .load import Bars, to_dates

BUCKETS = ["ended >30 d before", "ended 1-30 d before", "on the date", "ended 1-30 d after", "ended >30 d after"]


def _epoch(s: pd.Series) -> pd.Series:
    return ((s - pd.Timestamp("1970-01-01")).dt.days).astype("float64")


def bucketise(delta: pd.Series) -> pd.Series:
    d = delta.to_numpy()
    lab = np.select([d < -30, d < 0, d == 0, d <= 30], BUCKETS[:4], BUCKETS[4])
    return pd.Series(lab, index=delta.index)


def exact_population(rows: pd.DataFrame, b: Bars, window_start: str = config.WINDOW_START) -> pd.DataFrame:
    p = rows[(rows["group"] == "delisted_terminal") & rows["has_symbol"] & rows["has_bars"] & rows["delist_date_basis"].isin(config.EXACT_DATE_BASES)
             & rows["delist_date"].notna()].copy()
    p = p[p["delist_date"] >= pd.Timestamp(window_start)]
    dd = _epoch(p["delist_date"])
    p["delta_last_bar"] = p["last_bar_day"] - dd
    lt = p["last_traded_day"].where(p["last_traded_day"] >= 0)
    p["delta_last_traded"] = lt - dd
    p["clean"] = (p["symbol_rows_in_universe"] == 1) & (p["symbol_bridges"] == 0)
    p["bucket_last_traded"] = bucketise(p["delta_last_traded"].fillna(10**6))
    p["bucket_last_bar"] = bucketise(p["delta_last_bar"])
    # bars dated after the delist date: all, traded, flat
    code = p["code"].to_numpy()
    lo = (dd + 1).to_numpy()
    nan = np.full(len(p), np.nan)
    p["bars_after_delist"] = count_in_window(b, code, lo, nan)
    p["traded_bars_after_delist_plus_slack"] = count_in_window(b, code, (dd + 1 + config.HI_SLACK_DAYS).to_numpy(), nan, mask=b.v > 0)
    p["flat_bars_after_delist"] = count_in_window(b, code, lo, nan, mask=_flat_mask(b))
    return p


def _flat_mask(b: Bars) -> np.ndarray:
    new_sym = np.r_[True, b.sym[1:] != b.sym[:-1]]
    prev_c = np.r_[np.nan, b.c[:-1]]
    prev_c[new_sym] = np.nan
    return (b.v == 0) & (b.o == b.h) & (b.h == b.l) & (b.l == b.c) & (b.c == prev_c)


def _dist(delta: pd.Series) -> dict:
    d = delta.dropna()
    q = d.quantile([0.05, 0.25, 0.5, 0.75, 0.95])
    return {"n": int(len(d)), "min": float(d.min()), "p05": float(q[0.05]), "p25": float(q[0.25]), "median": float(q[0.5]),
            "p75": float(q[0.75]), "p95": float(q[0.95]), "max": float(d.max())}


def timing_summary(pop: pd.DataFrame) -> dict:
    out = {}
    for name, sub in (("all", pop), ("clean", pop[pop["clean"]])):
        lt = bucketise(sub["delta_last_traded"].dropna())
        lb = bucketise(sub["delta_last_bar"])
        out[name] = {
            "rows": int(len(sub)),
            "last_traded_minus_delist_days": _dist(sub["delta_last_traded"]),
            "last_bar_minus_delist_days": _dist(sub["delta_last_bar"]),
            "last_traded_buckets": {k: int((lt == k).sum()) for k in BUCKETS},
            "last_bar_buckets": {k: int((lb == k).sum()) for k in BUCKETS},
            "share_last_traded_before_delist": float((sub["delta_last_traded"] < 0).mean()),
            "share_last_traded_on_delist": float((sub["delta_last_traded"] == 0).mean()),
            "share_last_traded_after_delist": float((sub["delta_last_traded"] > 0).mean()),
            "share_last_traded_within_30d_before": float(sub["delta_last_traded"].between(-30, 0).mean()),
        }
    return out


def buckets_table(summary: dict) -> pd.DataFrame:
    rows = []
    for k in BUCKETS:
        row = {"bucket": k}
        for pop in ("clean", "all"):
            n = summary[pop]["rows"]
            rows_lt, rows_lb = summary[pop]["last_traded_buckets"][k], summary[pop]["last_bar_buckets"][k]
            row[f"{pop}_last_traded"] = rows_lt
            row[f"{pop}_last_traded_share"] = rows_lt / n if n else float("nan")
            row[f"{pop}_last_bar"] = rows_lb
            row[f"{pop}_last_bar_share"] = rows_lb / n if n else float("nan")
        rows.append(row)
    return pd.DataFrame(rows)


def by_reason(pop: pd.DataFrame, clean_only: bool = True) -> pd.DataFrame:
    sub = pop[pop["clean"]] if clean_only else pop
    out = []
    for reason, g in sub.groupby(sub["delist_reason"].fillna("none"), sort=True):
        d = g["delta_last_traded"].dropna()
        out.append({"delist_reason": reason, "rows": len(g), "median_last_traded_minus_delist": float(d.median()),
                    "p05": float(d.quantile(0.05)), "p95": float(d.quantile(0.95)),
                    "share_ended_within_3d_before": float(d.between(-3, 0).mean()),
                    "share_ended_over_30d_before": float((d < -30).mean()), "share_traded_after_delist_plus_5d": float((d > config.HI_SLACK_DAYS).mean()),
                    "share_with_flat_tail": float((g["symbol_flat_tail"] > 0).mean())})
    return pd.DataFrame(out).sort_values("rows", ascending=False).reset_index(drop=True)


def continuing(pop: pd.DataFrame, min_days: int = 30) -> pd.DataFrame:
    """Names whose bars run on more than `min_days` after the delisting date, split into 'still trading' and 'flat tail only'."""
    c = pop[pop["delta_last_bar"] > min_days].copy()
    traded = c["delta_last_traded"] > min_days
    c["kind"] = np.where(traded, "traded after delist date", "flat or zero-volume bars only after delist date")
    reused = c["symbol_rows_in_universe"] > 1
    # split traded / flat first, then guess the reason (a flat-only row is never a "move to another exchange": nothing traded)
    c["why_guess"] = np.select(
        [~traded, traded & reused, traded & (c["delist_reason"] == "voluntary")],
        ["dead ticker forward-filled by Alpaca (flat bars only)", "still trading: ticker reused (another universe row on the same symbol)",
         "still trading, voluntary Form 25: possibly a move to another exchange"],
        "still trading, single row: wrong date, undetected rename or relisting (unchecked)")
    c["last_bar"] = to_dates(c["last_bar_day"]).dt.date.values
    c["last_traded"] = to_dates(c["last_traded_day"]).dt.date.values
    c["delist_date_s"] = c["delist_date"].dt.date
    cols = ["symbol", "security_id", "security_type", "delist_reason", "delist_date_s", "last_traded", "last_bar", "delta_last_traded", "delta_last_bar",
            "kind", "why_guess", "bars_after_delist", "flat_bars_after_delist", "symbol_rows_in_universe", "symbol_bridges"]
    return c[cols].rename(columns={"delist_date_s": "delist_date"}).sort_values("delta_last_bar", ascending=False).reset_index(drop=True)


def continuing_summary(pop: pd.DataFrame, cont: pd.DataFrame) -> dict:
    n = len(pop)
    out = {"rows_over_30d_after": int(len(cont)), "share_over_30d_after": len(cont) / n if n else float("nan"),
           "by_kind": cont["kind"].value_counts().to_dict(), "by_guess": cont["why_guess"].value_counts().to_dict()}
    tr = cont[cont["kind"] == "traded after delist date"]
    out["traded_after_rows"] = int(len(tr))
    out["traded_after_clean_rows"] = int(((tr["symbol_rows_in_universe"] == 1) & (tr["symbol_bridges"] == 0)).sum())
    return out


def otc_summary(rows: pd.DataFrame, pop: pd.DataFrame) -> dict:
    allotc = rows[(rows["delist_reason"] == "moved_otc") & (rows["group"] == "delisted_terminal")]
    o = pop[pop["delist_reason"] == "moved_otc"]
    oc = o[o["clean"]]
    out = {"moved_otc_rows_terminal": int(len(allotc)), "with_symbol": int(allotc["has_symbol"].sum()), "with_bars": int(allotc["has_bars"].sum()),
           "delist_on_or_after_window": int(len(o)), "clean": int(len(oc))}
    for name, sub in (("all", o), ("clean", oc)):
        d = sub["delta_last_traded"].dropna()
        out[name] = {"rows": int(len(sub)), "median_last_traded_minus_delist": float(d.median()) if len(d) else float("nan"),
                     "p05": float(d.quantile(0.05)) if len(d) else float("nan"), "p95": float(d.quantile(0.95)) if len(d) else float("nan"),
                     "share_ended_before": float((d < 0).mean()) if len(d) else float("nan"),
                     "share_traded_after_delist_plus_5d": float((d > config.HI_SLACK_DAYS).mean()) if len(d) else float("nan"),
                     "median_last_bar_minus_delist": float(sub["delta_last_bar"].median()) if len(sub) else float("nan"),
                     "share_last_bar_after_delist": float((sub["delta_last_bar"] > 0).mean()) if len(sub) else float("nan"),
                     "share_with_flat_tail": float((sub["symbol_flat_tail"] > 0).mean()) if len(sub) else float("nan"),
                     "share_with_bars_after_delist": float((sub["bars_after_delist"] > 0).mean()) if len(sub) else float("nan")}
    return out


def tail_summary(rows: pd.DataFrame, pop: pd.DataFrame, flat_runs: pd.DataFrame, last_data_day: int) -> dict:
    """Flat / zero-volume tails after the last trade, for delisted vs still-active symbols."""
    def block(sub: pd.DataFrame) -> dict:
        n = len(sub)
        tl = sub["symbol_tail_rows"]
        ft = sub["symbol_flat_tail"]
        return {"rows": int(n), "with_tail_rows": int((tl > 0).sum()), "share_with_tail": float((tl > 0).mean()) if n else float("nan"),
                "with_flat_tail": int((ft > 0).sum()), "share_with_flat_tail": float((ft > 0).mean()) if n else float("nan"),
                "tail_ge_5": int((ft >= 5).sum()), "tail_ge_30": int((ft >= 30).sum()), "tail_ge_250": int((ft >= 250).sum()), "tail_ge_1000": int((ft >= 1000).sum()),
                "median_flat_tail_when_present": float(ft[ft > 0].median()) if (ft > 0).any() else float("nan"),
                "p90_flat_tail_when_present": float(ft[ft > 0].quantile(0.9)) if (ft > 0).any() else float("nan"),
                "max_flat_tail": int(ft.max()) if n else 0,
                "tail_not_all_flat": int(((tl > 0) & (tl != ft)).sum())}
    term = rows[(rows["group"] == "delisted_terminal") & rows["has_bars"]]
    out = {"terminal_with_bars_all_dates": block(term),
           "terminal_2016plus_exact_all": block(pop), "terminal_2016plus_exact_clean": block(pop[pop["clean"]]),
           "active_with_bars": block(rows[(rows["group"] == "active") & rows["has_bars"]]),
           "terminal_2016plus_with_flat_bars_after_delist": int((pop["flat_bars_after_delist"] > 0).sum()),
           "terminal_2016plus_with_flat_bars_after_delist_clean": int(((pop["flat_bars_after_delist"] > 0) & pop["clean"]).sum())}
    tails = flat_runs[flat_runs["is_tail"] & flat_runs["after_last_trade"]]
    ended = tails[tails["end_day"] < last_data_day]
    vc = ended["end_day"].value_counts().head(3)
    out["tails_running_to_end_of_data"] = int((tails["end_day"] >= last_data_day).sum())
    out["tails_ended_earlier"] = int(len(ended))
    out["tail_end_dates_top3"] = {str(to_dates([d]).dt.date.iloc[0]): int(c) for d, c in vc.items()}
    out["tail_runs_ending_on_top_date_share"] = float(vc.iloc[0] / len(ended)) if len(ended) else float("nan")
    out["tail_runs_total_all_symbols"] = int(len(tails))
    out["bridge_runs_total_all_symbols"] = int(flat_runs["bridge"].sum())
    return out


def tail_examples(rows: pd.DataFrame, n: int = 15) -> pd.DataFrame:
    t = rows[(rows["group"] == "delisted_terminal") & (rows["symbol_flat_tail"] > 0) & rows["has_bars"]].copy()
    t["last_traded"] = to_dates(t["last_traded_day"].where(t["last_traded_day"] >= 0)).dt.date.values
    t["last_bar"] = to_dates(t["last_bar_day"]).dt.date.values
    t["delist_date_s"] = t["delist_date"].dt.date
    cols = ["symbol", "security_type", "delist_reason", "delist_date_s", "last_traded", "last_bar", "symbol_flat_tail", "symbol_rows_in_universe"]
    return t.sort_values(["symbol_flat_tail", "symbol"], ascending=[False, True])[cols].rename(columns={"delist_date_s": "delist_date", "symbol_flat_tail": "flat_tail_bars"}).head(n).reset_index(drop=True)


def tail_by_delist_year(pop: pd.DataFrame, rows: pd.DataFrame) -> pd.DataFrame:
    """Share of terminal delistings (2016+, exact date) whose symbol keeps flat bars after its last trade, by delist year, and where those tails end."""
    p = pop.copy()
    p["year"] = p["delist_date"].dt.year
    out = []
    for y, g in p.groupby("year"):
        t = g[g["symbol_flat_tail"] > 0]
        lb = t["last_bar_day"]
        mode_day = lb.mode().iloc[0] if len(t) else np.nan
        out.append({"delist_year": int(y), "rows": len(g), "with_flat_tail": len(t), "share_with_flat_tail": len(t) / len(g),
                    "median_tail_bars": float(t["symbol_flat_tail"].median()) if len(t) else float("nan"),
                    "tails_ending_on_most_common_date": int((lb == mode_day).sum()) if len(t) else 0,
                    "most_common_tail_end_date": str(to_dates([mode_day]).dt.date.iloc[0]) if len(t) else ""})
    return pd.DataFrame(out)
