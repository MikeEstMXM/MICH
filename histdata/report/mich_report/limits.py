"""Gaps and limits of the foundation (report section 8): numbers behind the plain-language list."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .load import read_table, to_dates


def unpullable(rows: pd.DataFrame) -> dict:
    t = rows[rows["group"] == "delisted_terminal"]
    y = t["delist_year"]
    d_all = rows[rows["status"] == "delisted"]
    d0607 = d_all[d_all["delist_year"].isin([2006, 2007])]
    in_0607 = t[(y == 2006) | (y == 2007)]
    pre = t[t["delist_date"] < pd.Timestamp(config.WINDOW_START)]
    ts = t[t["has_symbol"]]
    return {
        "universe_rows": int(len(rows)),
        "rows_without_symbol": int((~rows["has_symbol"]).sum()),
        "rows_without_symbol_terminal": int((~t["has_symbol"]).sum()),
        "rows_without_symbol_dated_before_window": int((~t["has_symbol"] & (t["delist_date"] < pd.Timestamp(config.WINDOW_START))).sum()),
        "rows_without_symbol_dated_2016_plus": int((~t["has_symbol"] & (t["delist_date"] >= pd.Timestamp(config.WINDOW_START))).sum()),
        "rows_without_symbol_undated": int((~t["has_symbol"] & t["delist_date"].isna()).sum()),
        "delisted_rows_2006_2007": int(len(d0607)), "delisted_rows_2006_2007_without_symbol": int((~d0607["has_symbol"]).sum()),
        "delisted_rows_2006_2007_with_symbol_all_non_terminal": bool(d0607.loc[d0607["has_symbol"], "terminal_delisting"].eq(False).all()),
        "delisted_rows_2006_2007_common_adr": int(d0607["security_type"].isin(["common", "adr"]).sum()),
        "delisted_rows_2006_2007_common_adr_without_symbol": int((d0607["security_type"].isin(["common", "adr"]) & ~d0607["has_symbol"]).sum()),
        "terminal_rows_2006_2007": int(len(in_0607)), "terminal_rows_2006_2007_without_symbol": int((~in_0607["has_symbol"]).sum()),
        "terminal_rows_2006_2007_common_adr": int(in_0607["security_type"].isin(["common", "adr"]).sum()),
        "terminal_rows_2006_2007_common_adr_without_symbol": int((in_0607["security_type"].isin(["common", "adr"]) & ~in_0607["has_symbol"]).sum()),
        "rows_with_symbol_not_pulled_invalid_or_test": int((rows["has_symbol"] & ~rows["pulled"]).sum()),
        "terminal_rows": int(len(t)), "terminal_rows_with_symbol": int(len(ts)),
        "terminal_rows_with_date": int(t["delist_date"].notna().sum()),
        "terminal_rows_dated_before_window": int(len(pre)),
        "terminal_rows_dated_before_window_with_symbol": int(pre["has_symbol"].sum()),
        "terminal_rows_dated_2008_2015_with_symbol": int((t["has_symbol"] & (y >= 2008) & (y <= 2015)).sum()),
        "share_of_dated_terminal_with_symbol_before_window": float((ts["delist_date"] < pd.Timestamp(config.WINDOW_START)).sum() / ts["delist_date"].notna().sum()),
        "terminal_rows_no_delist_date": int(t["delist_date"].isna().sum()),
        "delisted_rows": int((rows["status"] == "delisted").sum()),
        "delisted_rows_no_delist_date": int(((rows["status"] == "delisted") & rows["delist_date"].isna()).sum()),
        "delisted_rows_reason_unknown": int(((rows["status"] == "delisted") & (rows["delist_reason"] == "unknown")).sum()),
        "terminal_rows_reason_unknown": int(((rows["group"] == "delisted_terminal") & (rows["delist_reason"] == "unknown")).sum()),
        "delisted_reason_counts": rows.loc[rows["status"] == "delisted", "delist_reason"].value_counts().to_dict(),
        "rows_delist_date_from_status_updates": int((rows["delist_date_basis"] == "nasdaq_status_updates").sum()),
        "rows_delist_date_from_form25": int((rows["delist_date_basis"] == "form25_effective_date").sum()),
        "terminal_rows_pre2016_symbol_has_bars": int((pre["has_symbol"] & pre["has_bars"]).sum()),
        "terminal_rows_pre2016_with_symbol": int(pre["has_symbol"].sum()),
        "no_cik_rows": int(rows["cik"].isna().sum()),
    }


def universe_recall(manifest: pd.DataFrame, summary: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    """Alpaca's own asset lists name NASDAQ symbols (active and inactive). How many of them are in our universe? A recall check from an independent list."""
    m = manifest.copy()
    have = set(summary["symbol"])
    m["has_bars"] = m["symbol"].isin(have)
    nas = m[m["alpaca_exchanges"].fillna("").str.contains("NASDAQ")]
    missing = nas[~nas["in_universe"]]
    first = summary.set_index("symbol")
    out = {
        "alpaca_nasdaq_symbols": int(len(nas)), "in_universe": int(nas["in_universe"].sum()),
        "not_in_universe": int(len(missing)), "not_in_universe_with_bars": int(missing["has_bars"].sum()),
        "alpaca_nasdaq_with_bars": int(nas["has_bars"].sum()), "alpaca_nasdaq_with_bars_in_universe": int((nas["has_bars"] & nas["in_universe"]).sum()),
        "alpaca_only_with_bars_by_exchange": m.loc[(~m["in_universe"]) & m["has_bars"], "alpaca_exchanges"].fillna("(none)").str.split(",").explode().value_counts().head(8).to_dict(),
        "not_in_universe_with_bars_valid_shape": int((missing["has_bars"] & missing["valid_shape"]).sum()),
        "alpaca_only_symbols_attempted": int(((~m["in_universe"]) & m["pull"]).sum()),
        "alpaca_only_symbols_with_bars": int(((~m["in_universe"]) & m["has_bars"]).sum()),
        "alpaca_nasdaq_active_not_in_universe": int((~nas["in_universe"] & nas["in_alpaca_active"]).sum()),
    }
    ex = missing[missing["has_bars"]].copy()
    ex["last_bar"] = ex["symbol"].map(first["last_day"])
    ex["first_bar"] = ex["symbol"].map(first["first_day"])
    ex["bars"] = ex["symbol"].map(first["rows"])
    ex["last_traded"] = ex["symbol"].map(first["last_traded_day"])
    ex["first_bar"] = to_dates(ex["first_bar"]).dt.date.values
    ex["last_bar"] = to_dates(ex["last_bar"]).dt.date.values
    return out, ex[["symbol", "origin", "in_alpaca_active", "in_alpaca_inactive", "alpaca_exchanges", "first_bar", "last_bar", "bars"]].sort_values("bars", ascending=False).reset_index(drop=True)


def adjusted_checks() -> dict:
    """adjustment=all vs raw, read letter by letter (rows are the same keys, validated): negative prices, high<low, absurd magnitudes, volume zeroed by rounding."""
    import pyarrow.dataset as ds
    root = config.data_dir() / "bars"
    letters = sorted(p.name.split("=")[1] for p in (root / "adjustment=raw").glob("letter=*"))
    bad_neg, bad_hl, big, volz = {}, {}, {}, {}
    n_rows = 0
    key_mismatch = 0
    for L in letters:
        cols = ["symbol", "date", "open", "high", "low", "close", "volume"]
        raw = ds.dataset(root / "adjustment=raw" / f"letter={L}", format="parquet").to_table(columns=cols).to_pandas()
        al = ds.dataset(root / "adjustment=all" / f"letter={L}", format="parquet").to_table(columns=cols).to_pandas()
        n_rows += len(al)
        if len(raw) != len(al) or not (raw["symbol"].to_numpy() == al["symbol"].to_numpy()).all() or not (raw["date"].to_numpy() == al["date"].to_numpy()).all():
            key_mismatch += 1
            continue
        mn = al[["open", "high", "low", "close"]].min(axis=1)
        for s, c in al.loc[mn <= 0, "symbol"].value_counts().items():
            bad_neg[s] = bad_neg.get(s, 0) + int(c)
        for s, c in al.loc[al["high"] < al["low"], "symbol"].value_counts().items():
            bad_hl[s] = bad_hl.get(s, 0) + int(c)
        for s, c in al.loc[al["close"] > 1e6, "symbol"].value_counts().items():
            big[s] = big.get(s, 0) + int(c)
        z = (al["volume"] == 0) & (raw["volume"] > 0)
        for s, c in al.loc[z, "symbol"].value_counts().items():
            volz[s] = volz.get(s, 0) + int(c)
    return {"letters_compared": len(letters), "letters_with_key_mismatch": key_mismatch, "rows_all": int(n_rows),
            "nonpositive_price_rows": int(sum(bad_neg.values())), "nonpositive_price_symbols": sorted(bad_neg),
            "high_lt_low_rows": int(sum(bad_hl.values())), "high_lt_low_symbols": sorted(bad_hl),
            "close_gt_1e6_rows": int(sum(big.values())), "close_gt_1e6_symbols": len(big),
            "volume_zero_in_all_but_positive_in_raw_rows": int(sum(volz.values())), "volume_zero_in_all_symbols": len(volz)}


def disk_sizes() -> dict:
    root = config.data_dir() / "bars"
    f = lambda p: int(sum(x.stat().st_size for x in p.rglob("*") if x.is_file()))
    return {"raw_bytes": f(root / "adjustment=raw"), "all_bytes": f(root / "adjustment=all")}
