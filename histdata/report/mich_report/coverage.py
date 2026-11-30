"""Universe rows -> what Alpaca returned for them (report sections 1, 2 and 8).

One universe row = one security (symbol + company + dates). Bars are stored per *symbol*, so a row "has bars" when its symbol has >= 1 bar
(the brief's definition). Because tickers get reused, a second, stricter test is added: does the symbol have *traded* bars (volume > 0) inside
the row's own listing window [list_date - 60 d, delist_date + 5 d]? That is what a simulation engine would actually pick up for the row.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .barfacts import BarFacts
from .load import VALID_SHAPE, Bars, to_epoch_days

OUTCOMES = ["no_symbol", "not_pulled", "pulled_no_bars", "has_bars"]
GROUPS = ["active", "delisted_terminal", "delisted_not_terminal"]


def row_groups(u: pd.DataFrame) -> pd.Series:
    g = np.where(u["status"] == "active", "active", np.where(u["terminal_delisting"], "delisted_terminal", "delisted_not_terminal"))
    return pd.Series(g, index=u.index)


def window_bounds(u: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Per row: bar window [lo, hi] in epoch days; NaN = open. hi falls back to the first absent date for delisted rows without a date."""
    lo = u["list_date"] - pd.Timedelta(days=config.LO_SLACK_DAYS)
    hi_src = u["delist_date"].where(u["delist_date"].notna(), u["first_absent_date"].where(u["status"] == "delisted"))
    hi = hi_src + pd.Timedelta(days=config.HI_SLACK_DAYS)
    f = lambda s: ((s - pd.Timestamp("1970-01-01")).dt.days).astype("float64")
    return f(lo), f(hi)


def count_in_window(b: Bars, code: np.ndarray, lo: np.ndarray, hi: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
    """Number of bars (optionally only those where mask is True) of symbol `code` with lo <= day <= hi. NaN lo/hi = unbounded. code -1 -> 0."""
    big, off = np.int64(1) << 20, np.int64(1) << 18  # key = code * big + (day + off); off keeps days positive
    day = b.day.astype("int64")
    sel = np.arange(len(b)) if mask is None else np.flatnonzero(mask)
    key = b.sym[sel].astype("int64") * big + (day[sel] + off)  # stays sorted: bars are sorted by (symbol, day)
    c = np.where(code < 0, 0, code).astype("int64")
    lo_k = c * big + np.where(np.isnan(lo), 0, lo + off).astype("int64")
    hi_k = c * big + np.where(np.isnan(hi), big - 1, hi + off).astype("int64")
    n = np.searchsorted(key, hi_k, side="right") - np.searchsorted(key, lo_k, side="left")
    return np.where(code < 0, 0, n)


def attach_bars(u: pd.DataFrame, b: Bars, facts: BarFacts, manifest: pd.DataFrame) -> pd.DataFrame:
    """Universe rows + what the bars say for each row's symbol. Pure function (tests feed small frames)."""
    r = u.copy()
    r["group"] = row_groups(r)
    r["has_symbol"] = r["symbol"].notna()
    sym = r["symbol"].fillna("")
    r["valid_shape"] = sym.map(lambda s: bool(VALID_SHAPE.match(s)))
    r["is_test"] = r["security_type"] == "test"
    pulled_syms = set(manifest.loc[manifest["pull"], "symbol"])
    r["pulled"] = r["has_symbol"] & sym.isin(pulled_syms)
    name_to_code = pd.Series(np.arange(len(b.names)), index=b.names)
    code = sym.map(name_to_code).fillna(-1).astype("int64").to_numpy()
    r["code"] = code
    ps = facts.per_symbol.set_index("symbol")
    for src, dst in (("rows", "symbol_bars"), ("first_day", "first_bar_day"), ("last_day", "last_bar_day"), ("last_traded_day", "last_traded_day"),
                     ("flat_after_last_trade", "symbol_flat_tail"), ("zero_volume_rows", "symbol_zero_volume_rows"), ("rows_after_last_trade", "symbol_tail_rows"), ("bridge_jumps", "symbol_bridges"),
                     ("missing_sessions", "symbol_missing_sessions")):
        r[dst] = sym.map(ps[src])
    r["symbol_bars"] = r["symbol_bars"].fillna(0).astype("int64")
    r["symbol_traded_bars"] = (r["symbol_bars"] - r["symbol_zero_volume_rows"].fillna(0)).astype("int64")
    r["has_bars"] = r["symbol_bars"] > 0
    r["symbol_rows_in_universe"] = r.groupby("symbol")["security_id"].transform("size").where(r["has_symbol"])
    lo, hi = window_bounds(r)
    r["window_lo"], r["window_hi"] = lo, hi
    r["bars_in_window"] = count_in_window(b, code, lo.to_numpy(), hi.to_numpy())
    r["traded_bars_in_window"] = count_in_window(b, code, lo.to_numpy(), hi.to_numpy(), mask=b.v > 0)
    r["has_traded_bars_in_window"] = r["traded_bars_in_window"] > 0
    r["outcome"] = np.select([~r["has_symbol"], ~r["pulled"], ~r["has_bars"]], ["no_symbol", "not_pulled", "pulled_no_bars"], "has_bars")
    r["delist_year"] = r["delist_date"].dt.year
    return r


def _share(n, d):
    return float(n) / float(d) if d else float("nan")


def summarise(g: pd.DataFrame) -> dict:
    n = len(g)
    ws = int(g["has_symbol"].sum())
    return {
        "rows": n, "with_symbol": ws, "share_with_symbol": _share(ws, n),
        "symbol_pulled": int(g["pulled"].sum()),
        "rows_with_bars": int(g["has_bars"].sum()), "share_rows_with_bars": _share(g["has_bars"].sum(), n),
        "share_of_rows_with_symbol_with_bars": _share(g["has_bars"].sum(), ws),
        "rows_with_traded_bars_in_window": int(g["has_traded_bars_in_window"].sum()),
        "share_rows_with_traded_bars_in_window": _share(g["has_traded_bars_in_window"].sum(), n),
        "share_of_rows_with_symbol_traded_in_window": _share(g["has_traded_bars_in_window"].sum(), ws),
    }


def table_by(rows: pd.DataFrame, key) -> pd.DataFrame:
    out = []
    for k, g in rows.groupby(key, dropna=False, sort=True):
        out.append({"key": k, **summarise(g)})
    return pd.DataFrame(out, columns=["key", *summarise(rows.iloc[:0]).keys()])


def by_group(rows: pd.DataFrame) -> pd.DataFrame:
    t = table_by(rows, "group").set_index("key").reindex(GROUPS).reset_index().rename(columns={"key": "group"})
    tot = pd.DataFrame([{"group": "all_rows", **summarise(rows)}])
    return pd.concat([t, tot], ignore_index=True)


def by_delist_year(rows: pd.DataFrame, window_start: str = config.WINDOW_START) -> pd.DataFrame:
    """Terminal delistings by delist year. Rows with a delist date before the window start are expected to be empty (Alpaca has nothing before it)."""
    t = rows[rows["group"] == "delisted_terminal"].copy()
    ws = pd.Timestamp(window_start)
    t["year_label"] = t["delist_year"].map(lambda y: "no date" if pd.isna(y) else str(int(y)))
    out = []
    for lab, g in t.groupby("year_label", sort=True):
        s = summarise(g)
        known = lab != "no date"
        expected_empty = known and (g["delist_date"] < ws).all()
        s["outside_alpaca_window"] = bool(known and int(lab) < ws.year)
        s["rows_delisted_before_window_start"] = int((g["delist_date"] < ws).sum())
        out.append({"delist_year": lab, **s})
    df = pd.DataFrame(out)
    # keep "no date" last
    df["_o"] = df["delist_year"].map(lambda x: 9999 if x == "no date" else int(x))
    return df.sort_values("_o").drop(columns="_o").reset_index(drop=True)


def by_security_type(rows: pd.DataFrame, group: str, extra_mask: pd.Series | None = None) -> pd.DataFrame:
    sub = rows[rows["group"] == group]
    if extra_mask is not None:
        sub = sub[extra_mask.loc[sub.index]]
    t = table_by(sub, "security_type").rename(columns={"key": "security_type"})
    return t.sort_values("rows", ascending=False).reset_index(drop=True)


def by_window(rows: pd.DataFrame, window_start: str = config.WINDOW_START) -> pd.DataFrame:
    """Rows split by whether Alpaca *can* have them: delisted before the first day Alpaca serves = outside the window (expected empty)."""
    ws = pd.Timestamp(window_start)
    d = rows["delist_date"]
    lab = np.select(
        [rows["group"] == "active", d < ws, d.isna()],
        ["active", "outside window: delisted before 2016-01-04", "delisted, no delist date (unknown)"],
        "delisted 2016-01-04 or later")
    t = rows.assign(_w=lab)
    out = []
    for w in ["active", "delisted 2016-01-04 or later", "delisted, no delist date (unknown)", "outside window: delisted before 2016-01-04"]:
        for term in (None, True, False):
            g = t[t["_w"] == w]
            if term is not None:
                g = g[g["terminal_delisting"] == term]
            if w == "active" and term is not None:
                continue
            if len(g) == 0:
                continue
            kind = "all" if term is None else ("terminal" if term else "not terminal (symbol change / transfer)")
            out.append({"window": w, "kind": kind, **summarise(g)})
    return pd.DataFrame(out)
