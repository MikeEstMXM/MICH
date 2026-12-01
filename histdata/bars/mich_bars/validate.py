"""Validation of the compacted bars + per-symbol summary (bars/symbol_summary.parquet, reports/bars_validation.json).

Definitions (brief): "has bars" = >= 1 bar; "missing day" = exchange session between a symbol's first and last bar with no bar;
"flat" bar = O=H=L=C = previous close and volume 0; "last traded" = last bar with volume > 0 (not the Form 25 date).
Nothing here edits the data; it only measures it.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pyarrow.dataset as ds

from . import config
from .pull import load_run


def _letters(adj: str) -> list[str]:
    root = config.bars_dir() / f"adjustment={adj}"
    return sorted(p.name.split("=")[1] for p in root.glob("letter=*"))


def read_letter(adj: str, letter: str, root=None) -> pd.DataFrame:
    root = root or config.bars_dir()
    return ds.dataset(root / f"adjustment={adj}" / f"letter={letter}", format="parquet").to_table().to_pandas()


def bar_checks(df: pd.DataFrame, sessions: set, start, end) -> dict:
    """Row-level problems in one frame. `date` is a python date column."""
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    px_min = pd.concat([o, h, l, c], axis=1).min(axis=1)
    return {
        "rows": int(len(df)),
        "duplicate_symbol_date": int(df.duplicated(["symbol", "date"]).sum()),
        "date_not_a_session": int((~df["date"].isin(sessions)).sum()),
        "date_outside_window": int(((df["date"] < start) | (df["date"] > end)).sum()),
        "high_lt_low": int((h < l).sum()),
        "nonpositive_price": int((px_min <= 0).sum()),
        "nan_values": int(df[["open", "high", "low", "close", "volume", "trade_count", "vwap"]].isna().any(axis=1).sum()),
        "negative_volume": int((df["volume"] < 0).sum()),
        "ohlc_inconsistent_(high<max(o,c) or low>min(o,c))": int(((h < np.maximum(o, c) - 1e-9) | (l > np.minimum(o, c) + 1e-9)).sum()),
        "zero_volume_rows": int((df["volume"] == 0).sum()),  # Alpaca gives these vwap=0, trade_count=0: they are not trades
        "vwap_outside_low_high_(volume>0)": int((((df["vwap"] < l - 1e-9) | (df["vwap"] > h + 1e-9)) & (df["volume"] > 0)).sum()),
    }


def symbol_summary(df: pd.DataFrame, pos: dict) -> pd.DataFrame:
    """One row per symbol from raw bars: counts, first/last, last traded, flats, missing sessions, biggest one-day jump."""
    df = df.sort_values(["symbol", "date"]).reset_index(drop=True)
    g = df.groupby("symbol", sort=True)
    prev_close = g["close"].shift(1)
    flat = (df.open == df.high) & (df.high == df.low) & (df.low == df.close) & (df.close == prev_close) & (df.volume == 0)
    ratio = df.close / prev_close
    jump = np.maximum(ratio, 1 / ratio)
    df = df.assign(_flat=flat, _jump=jump, _pos=df["date"].map(pos), _traded=df.volume > 0)
    # flat run length ending at the previous bar, to spot "flat bridge then huge jump" (ticker reuse)
    run_id = (~df["_flat"]).groupby(df["symbol"]).cumsum()
    run_len = df.groupby(["symbol", run_id])["_flat"].cumsum().where(df["_flat"], 0)
    df["_prev_flat_run"] = run_len.groupby(df["symbol"]).shift(1).fillna(0)
    bridge = (df["_prev_flat_run"] >= 5) & (df["_jump"] > 10)
    df["_bridge_jump"] = bridge
    last_traded_pos = df["_pos"].where(df["_traded"]).groupby(df["symbol"]).transform("max")
    df["_after_last_trade"] = df["_pos"] > last_traded_pos
    df["_date_traded"] = df["date"].where(df["_traded"])
    out = df.groupby("symbol", sort=True).agg(
        rows=("date", "size"), first_date=("date", "min"), last_date=("date", "max"),
        first_pos=("_pos", "min"), last_pos=("_pos", "max"),
        zero_volume_rows=("volume", lambda s: int((s == 0).sum())),
        flat_rows=("_flat", "sum"), flat_after_last_trade=("_after_last_trade", "sum"),
        max_jump_ratio=("_jump", "max"), bridge_jumps=("_bridge_jump", "sum"),
        last_traded_date=("_date_traded", "max"), total_volume=("volume", "sum"),
    ).reset_index()
    out["expected_sessions"] = out.last_pos - out.first_pos + 1
    out["missing_sessions"] = out.expected_sessions - out.rows
    for c in ("flat_rows", "flat_after_last_trade", "bridge_jumps"):
        out[c] = out[c].astype(int)
    return out.drop(columns=["first_pos", "last_pos"])


def run_validation() -> dict:
    run = load_run()
    start, end = pd.Timestamp(run["start"]).date(), pd.Timestamp(run["end"]).date()
    from .update import load_state  # the daily update moves the data past the frozen bulk-pull window
    if load_state().get("last_date"):
        end = max(end, pd.Timestamp(load_state()["last_date"]).date())
    cal = pd.read_parquet(config.bars_dir() / "calendar.parquet")
    sessions_all = sorted(pd.to_datetime(cal["date"]).dt.date)
    sessions = {d for d in sessions_all if start <= d <= end}
    pos = {d: i for i, d in enumerate(sessions_all)}
    checks = {"raw": {}, "all": {}}
    corrupt = {"raw": {}, "all": {}}  # symbol -> rows with high<low or a non-positive price
    pairs = {"symbols_only_in_raw": [], "symbols_only_in_all": [], "row_count_differs": [], "dates_differ": []}
    summaries, n_symbols = [], {"raw": 0, "all": 0}
    all_letters = sorted(set(_letters("raw")) | set(_letters("all")))
    all_extra_sum = {"raw_volume_vs_all_volume_ratio_median_by_symbol": None}
    for L in all_letters:
        raw = read_letter("raw", L) if L in _letters("raw") else pd.DataFrame(columns=["symbol", "date"])
        al = read_letter("all", L) if L in _letters("all") else pd.DataFrame(columns=["symbol", "date"])
        for adj, df in (("raw", raw), ("all", al)):
            if len(df):
                part = bar_checks(df, sessions, start, end)
                for k, v in part.items():
                    checks[adj][k] = checks[adj].get(k, 0) + v
                n_symbols[adj] += df["symbol"].nunique()
                badrows = df[(df["high"] < df["low"]) | (df[["open", "high", "low", "close"]].min(axis=1) <= 0)]
                corrupt[adj].update(badrows["symbol"].value_counts().to_dict())
        rc, ac = raw.groupby("symbol").size(), al.groupby("symbol").size()
        pairs["symbols_only_in_raw"] += sorted(set(rc.index) - set(ac.index))
        pairs["symbols_only_in_all"] += sorted(set(ac.index) - set(rc.index))
        both = rc.index.intersection(ac.index)
        diff = both[rc[both].values != ac[both].values]
        pairs["row_count_differs"] += [(s, int(rc[s]), int(ac[s])) for s in diff]
        if len(raw) and len(al):
            m = raw[["symbol", "date"]].merge(al[["symbol", "date"]], how="outer", on=["symbol", "date"], indicator=True)
            pairs["dates_differ"] += [s for s in m.loc[m["_merge"] != "both", "symbol"].unique()]
        if len(raw):
            summaries.append(symbol_summary(raw, pos))
    summ = pd.concat(summaries, ignore_index=True) if summaries else pd.DataFrame()
    summ.to_parquet(config.bars_dir() / "symbol_summary.parquet", index=False)
    result = {
        "window": run, "symbols_with_bars": n_symbols, "bar_checks": checks, "symbols_with_corrupt_rows": corrupt,
        "raw_vs_all": {"symbols_only_in_raw": len(pairs["symbols_only_in_raw"]), "symbols_only_in_all": len(pairs["symbols_only_in_all"]),
                       "symbols_row_count_differs": len(pairs["row_count_differs"]), "symbols_with_differing_dates": len(set(pairs["dates_differ"])),
                       "examples": {k: v[:10] for k, v in pairs.items()}},
        "summary": {
            "symbols": int(len(summ)), "symbols_with_missing_sessions": int((summ.missing_sessions > 0).sum()),
            "missing_sessions_total": int(summ.missing_sessions.sum()), "symbols_with_flat_rows": int((summ.flat_rows > 0).sum()),
            "flat_rows_total": int(summ.flat_rows.sum()), "symbols_with_flat_after_last_trade": int((summ.flat_after_last_trade > 0).sum()),
            "symbols_with_bridge_jump(flat>=5 then >10x)": int((summ.bridge_jumps > 0).sum()),
            "symbols_zero_volume_only": int((summ.total_volume == 0).sum()),
        } if len(summ) else {},
    }
    result["coverage"] = coverage(summ)
    (config.data_dir() / "reports").mkdir(parents=True, exist_ok=True)
    (config.data_dir() / "reports" / "bars_validation.json").write_text(json.dumps(result, indent=1, default=str))
    return result


def coverage(summ: pd.DataFrame) -> dict:
    """Symbols attempted vs symbols with >= 1 raw bar, split Nasdaq-universe active / delisted / other (Alpaca-only)."""
    from .symbols import TIER_NAMES, manifest_path

    m = pd.read_parquet(manifest_path())
    have = set(summ["symbol"]) if len(summ) else set()
    m["has_bars"] = m.symbol.isin(have)
    m["group"] = "alpaca_only"
    m.loc[m.in_universe, "group"] = "universe_delisted"
    m.loc[m.in_universe & (m.universe_active_rows > 0), "group"] = "universe_active"
    att = m[m.pull]

    def split(df):
        return {"attempted": int(len(df)), "with_bars": int(df.has_bars.sum()), "zero_bars": int((~df.has_bars).sum())}

    out = {"symbols_in_plan": int(len(m)), "skipped": m[~m.pull].skip_reason.value_counts().to_dict(), "attempted": split(att),
           "by_group": {g: split(d) for g, d in att.groupby("group")},
           "by_tier": {TIER_NAMES[t]: split(d) for t, d in att.groupby("tier")},
           "universe_weak_symbols": split(att[att.weak_symbol]), "universe_reused_tickers": split(att[att.reused_ticker])}
    term = att[att.in_universe & (att.universe_terminal_rows > 0)]
    out["universe_with_terminal_delisting"] = split(term)
    out["terminal_delisting_rows_by_delist_date"] = terminal_by_bucket(have)
    if len(summ):
        out["date_range"] = {"first_bar": str(summ.first_date.min()), "last_bar": str(summ.last_date.max())}
    return out


def terminal_by_bucket(have: set) -> dict:
    """Universe rows with terminal_delisting and a symbol, by delist date: Alpaca only serves 2016-01-04 on, so pre-2016 rows are expected to be empty."""
    from .symbols import load_universe

    u = load_universe()
    u = u[u.terminal_delisting & u.symbol.notna()].copy()
    u["has_bars"] = u.symbol.str.upper().isin(have)
    u["bucket"] = u.delist_date.map(lambda d: "no_delist_date" if not isinstance(d, str) else ("before_2016" if d < "2016-01-04" else "2016_or_later"))
    return {b: {"rows": int(len(g)), "symbol_has_bars": int(g.has_bars.sum())} for b, g in u.groupby("bucket")}
