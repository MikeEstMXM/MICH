"""Pure comparison logic: two daily-bar frames in, per-day and per-symbol results out. No network, no files.

Frames: columns date (datetime64), open, high, low, close, volume (+ Alpaca trade_count/vwap, Tiingo adj_close,
div_cash, split_factor). Definitions follow the project brief:
  missing day = exchange session between a source's own first and last bar with no bar
  flat fill   = bar with O=H=L=C equal to the previous close and volume 0
"""
from __future__ import annotations

import numpy as np
import pandas as pd

CLOSE_TOL = 0.005          # "within 0.5%"
SPLIT_TOL = 0.03           # how close a close ratio must be to a split factor to be called a split


def flat_fill_mask(df: pd.DataFrame) -> pd.Series:
    """True on bars that look forward-filled: O=H=L=C=previous close and volume 0."""
    if df.empty:
        return pd.Series(dtype=bool)
    prev = df["close"].shift(1)
    m = (df.open == df.high) & (df.high == df.low) & (df.low == df.close) & (df.close == prev) & (df.volume == 0)
    return m.fillna(False)


def missing_sessions(df: pd.DataFrame, sessions: pd.DatetimeIndex) -> list[pd.Timestamp]:
    """Sessions between the frame's first and last bar that have no bar."""
    if df.empty or len(sessions) == 0:
        return []
    inside = sessions[(sessions >= df.date.min()) & (sessions <= df.date.max())]
    return sorted(set(inside) - set(df.date))


def _by_date(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date")


def merge_days(alp_raw: pd.DataFrame, alp_all: pd.DataFrame, tii: pd.DataFrame) -> pd.DataFrame:
    """Outer join on date; one row per session seen by either source."""
    a = _by_date(alp_raw)[["open", "high", "low", "close", "volume"]].add_prefix("a_")
    aa = _by_date(alp_all)[["close"]].rename(columns={"close": "a_adj_close"})
    t = _by_date(tii)[["open", "high", "low", "close", "volume", "adj_close", "div_cash", "split_factor"]]
    t = t.add_prefix("t_")
    d = a.join(aa, how="outer").join(t, how="outer").sort_index()
    d["in_alpaca"] = d["a_close"].notna()
    d["in_tiingo"] = d["t_close"].notna()
    d.index.name = "date"
    return d.reset_index()


def add_metrics(d: pd.DataFrame) -> pd.DataFrame:
    """Per-day derived columns on the merged frame (rel close diff, volume ratio, normalised adjusted ratio)."""
    d = d.copy()
    both = d.in_alpaca & d.in_tiingo
    d["close_rel_diff"] = np.where(both, (d.a_close - d.t_close) / d.t_close, np.nan)
    both_vol = both & (d.a_volume > 0) & (d.t_volume > 0)
    d["volume_ratio"] = np.where(both_vol, d.a_volume / d.t_volume, np.nan)
    # adjusted agreement: factor = adjusted/raw in each source, normalised to its value on the last common day
    # (so a different adjustment base date does not matter), then ratio of the two factors.
    fa = d.a_adj_close / d.a_close
    ft = d.t_adj_close / d.t_close
    ok = both & fa.notna() & ft.notna()
    d["adj_ratio"] = np.nan
    if ok.any():
        base = d.index[ok][-1]
        d.loc[ok, "adj_ratio"] = (fa[ok] / fa[base]) / (ft[ok] / ft[base])
    return d


def _flat_on(d: pd.DataFrame, p: str) -> pd.Series:
    """flat_fill_mask for one source's columns (prefix a_/t_), aligned back onto the merged frame."""
    out = pd.Series(False, index=d.index)
    have = d[p + "close"].notna()
    if have.any():
        sub = d.loc[have, [p + c for c in ("open", "high", "low", "close", "volume")]]
        sub.columns = ["open", "high", "low", "close", "volume"]
        out[have] = flat_fill_mask(sub).values
    return out


def flag_causes(d: pd.DataFrame) -> pd.DataFrame:
    """Label every disagreeing day with a probable cause (heuristic, one line). Empty string = agreement.

    Days only one source has are split by position: inside the common date range (a real gap) versus before the
    other source's first bar / after its last bar (a coverage difference, e.g. OTC trading or a reused ticker).
    """
    d = d.copy()
    d["a_flat_fill"] = _flat_on(d, "a_")
    d["t_flat_fill"] = _flat_on(d, "t_")
    a_dates, t_dates = d.loc[d.in_alpaca, "date"], d.loc[d.in_tiingo, "date"]
    split_days = set(d.loc[(d.t_split_factor.fillna(1.0) != 1.0), "date"])
    div_days = set(d.loc[(d.t_div_cash.fillna(0.0) != 0.0), "date"])
    near = lambda dt, days, k=3: any(abs((dt - x).days) <= k for x in days)  # noqa: E731

    def only_one(r, have, other_dates, other, flat) -> str:
        if len(other_dates) == 0:
            return f"{have}-only: {other} has no bars"
        if r.date < other_dates.min():
            where = f"before {other}'s first bar"
        elif r.date > other_dates.max():
            where = f"after {other}'s last bar"
        else:
            return f"gap in {other} (session inside its range)"
        return f"{have}-only, {where}" + (" (flat-fill, no trades)" if flat else "")

    def ohl_agree(r) -> bool:
        return all(abs(getattr(r, "a_" + k) - getattr(r, "t_" + k)) <= CLOSE_TOL * abs(getattr(r, "t_" + k))
                   for k in ("open", "high", "low"))

    causes = []
    for r in d.itertuples():
        c = ""
        if r.in_alpaca and not r.in_tiingo:
            c = only_one(r, "Alpaca", t_dates, "Tiingo", r.a_flat_fill)
        elif r.in_tiingo and not r.in_alpaca:
            c = only_one(r, "Tiingo", a_dates, "Alpaca", r.t_flat_fill)
        elif abs(r.close_rel_diff) > CLOSE_TOL:
            if r.a_flat_fill or r.t_flat_fill:
                c = "flat-filled bar in " + ("Alpaca" if r.a_flat_fill else "Tiingo") + " (other source saw trades)"
            elif near(r.date, split_days):
                c = "split handling (raw close around a split date)"
            elif abs(r.a_close - r.t_close) <= 0.0051 and r.t_close < 5:
                c = "sub-$5 price rounded to cents in one source"
            elif ohl_agree(r):
                c = "closing print differs (open/high/low agree)"
            else:
                c = "unexplained raw close difference"
        elif pd.notna(r.adj_ratio) and abs(r.adj_ratio - 1) > CLOSE_TOL:
            later = any(x > r.date for x in div_days | split_days)
            c = ("adjusted close differs, raw agrees (dividend/split adjustment method)" if later
                 else "adjusted close differs, raw agrees, no later dividend/split")
        causes.append(c)
    d["cause"] = causes
    return d


def longest_run(mask: pd.Series) -> int:
    """Longest run of consecutive True values."""
    best = cur = 0
    for v in mask.tolist():
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def delist_cutoff(df: pd.DataFrame, delist_date) -> dict:
    """How a source's bars relate to a known delisting date (all NaN/0 when there is no date).

    last_traded       last bar with volume>0 on or before delist_date (excludes flat-filled tails and later reuse)
    traded_after      bars with volume>0 after delist_date (OTC trading, transfer to another exchange, ticker reuse)
    first_after_ratio close of the first such bar / close of last_traded (near 1 = same security continues)
    flat_after_trade  zero-volume bars after last_traded, before the next real bar (the carried-forward tail)
    """
    out = {"last_traded": pd.NaT, "traded_after": 0, "flat_after_trade": 0, "first_after_ratio": np.nan}
    if df.empty or pd.isna(delist_date):
        return out
    dd = pd.Timestamp(delist_date)
    traded = df[(df.volume > 0) & (df.date <= dd)]
    if len(traded):
        out["last_traded"] = traded.date.max()
        after = df[df.date > out["last_traded"]]
        nxt = after[after.volume > 0]
        gap_end = nxt.date.min() if len(nxt) else pd.Timestamp.max
        out["flat_after_trade"] = int((after.date < gap_end).sum())
    later = df[(df.volume > 0) & (df.date > dd)]
    out["traded_after"] = len(later)
    if len(later) and len(traded):
        out["first_after_ratio"] = float(later.iloc[0].close / traded.iloc[-1].close)
    return out


def _stats(s: pd.Series, qs=(0.1, 0.5, 0.9)) -> list[float]:
    s = s.dropna()
    return [float(s.quantile(q)) for q in qs] if len(s) else [np.nan] * len(qs)


def summarise_symbol(d: pd.DataFrame, sessions: pd.DatetimeIndex, alp_raw: pd.DataFrame, tii: pd.DataFrame) -> dict:
    """One result row for a symbol from its merged/flagged day frame."""
    both = d.in_alpaca & d.in_tiingo
    n_both = int(both.sum())
    cr = d.loc[both, "close_rel_diff"].abs()
    out = {
        "alpaca_first": alp_raw.date.min() if len(alp_raw) else pd.NaT,
        "alpaca_last": alp_raw.date.max() if len(alp_raw) else pd.NaT,
        "alpaca_bars": len(alp_raw),
        "tiingo_first": tii.date.min() if len(tii) else pd.NaT,
        "tiingo_last": tii.date.max() if len(tii) else pd.NaT,
        "tiingo_bars": len(tii),
        "days_compared": n_both,
        "only_alpaca_days": int((d.in_alpaca & ~d.in_tiingo).sum()),
        "only_tiingo_days": int((d.in_tiingo & ~d.in_alpaca).sum()),
        "gap_in_tiingo_days": int(d.cause.str.startswith("gap in Tiingo").sum()),
        "gap_in_alpaca_days": int(d.cause.str.startswith("gap in Alpaca").sum()),
        "close_within_0p5pct": float((cr <= CLOSE_TOL).mean()) if n_both else np.nan,
        "close_abs_diff_max": float(cr.max()) if n_both else np.nan,
        "alpaca_missing_sessions": len(missing_sessions(alp_raw, sessions)),
        "tiingo_missing_sessions": len(missing_sessions(tii, sessions)),
        "alpaca_flat_fill_bars": int(flat_fill_mask(alp_raw).sum()) if len(alp_raw) else 0,
        "tiingo_flat_fill_bars": int(flat_fill_mask(tii).sum()) if len(tii) else 0,
        "alpaca_longest_flat_run": longest_run(flat_fill_mask(alp_raw)) if len(alp_raw) else 0,
        "tiingo_longest_flat_run": longest_run(flat_fill_mask(tii)) if len(tii) else 0,
    }
    p10, p50, p90 = _stats(d.volume_ratio)
    out.update(volume_ratio_p10=p10, volume_ratio_median=p50, volume_ratio_p90=p90,
               volume_within_5pct=float(((d.volume_ratio - 1).abs() <= 0.05).sum() / d.volume_ratio.notna().sum())
               if d.volume_ratio.notna().any() else np.nan)
    ar = (d.adj_ratio - 1).abs()
    out["adj_within_0p5pct"] = float((ar.dropna() <= CLOSE_TOL).mean()) if ar.notna().any() else np.nan
    out["adj_abs_diff_max"] = float(ar.max()) if ar.notna().any() else np.nan
    out["disagreement_days"] = int((d.cause != "").sum())
    out["disagreement_days_both_sources"] = int(((d.cause != "") & both).sum())
    return out


def symbol_flags(row: dict, meta: dict) -> list[str]:
    """Short human flags for the results table. row: summarise_symbol + delist_cutoff columns; meta: kind."""
    f: list[str] = []
    if row["alpaca_bars"] == 0:
        f.append("no Alpaca bars")
    if row["tiingo_bars"] == 0:
        f.append("no Tiingo bars")
    if row["alpaca_bars"] and row["tiingo_bars"]:
        if row["days_compared"] == 0:
            f.append("NO OVERLAP (different entity under the ticker?)")
        for name, k in (("first", "first"), ("last", "last")):
            gap = (row[f"alpaca_{k}"] - row[f"tiingo_{k}"]).days
            if abs(gap) > 7:
                f.append(f"{name} bar Alpaca {gap:+d}d vs Tiingo")
    for src in ("alpaca", "tiingo"):
        if row[f"{src}_longest_flat_run"] >= 5:
            f.append(f"{src.title()} flat-fill run of {row[f'{src}_longest_flat_run']} bars")
    if meta["kind"] != "large_cap":
        for src in ("alpaca", "tiingo"):
            if row.get(f"{src}_traded_after_delist", 0) > 0:
                f.append(f"{src.title()} trades after delist_date: {row[f'{src}_traded_after_delist']} bars")
    return f
