"""Glue: fetch the sample from both sources, build per-day and per-symbol results, write them under reports/."""
from __future__ import annotations

import pandas as pd

from . import alpaca, compare, config, sample, tiingo

START = "2016-01-01"
END = "2026-11-29"


def fetch_alpaca(symbols: list[str]) -> None:
    for s in symbols:
        for adj in ("raw", "all"):
            e = alpaca.fetch_bars(s, START, END, adjustment=adj)
            print(f"alpaca {s:6s} {adj:3s} status={e['status']} bars={len((e['body'] or {}).get('bars', []))}", flush=True)
    e = alpaca.fetch_calendar(START, END)
    print("alpaca calendar status", e["status"], flush=True)


def fetch_tiingo(symbols: list[str]) -> bool:
    """One request per symbol. Stops at the first 429 and returns False."""
    for s in symbols:
        try:
            e = tiingo.fetch_prices(s, START, END)
        except tiingo.RateLimited as ex:
            print("STOPPED, rate-limited:", ex, flush=True)
            return False
        b = e["body"]
        print(f"tiingo {s:6s} status={e['status']} bars={len(b) if isinstance(b, list) else str(b)[:120]}", flush=True)
    return True


def sessions_from_cache() -> pd.DatetimeIndex:
    """Exchange sessions: Alpaca /v2/calendar if cached, else the union of large-cap bar dates (flagged)."""
    cal = alpaca.calendar_dates(alpaca.fetch_calendar(START, END, live=False))
    if len(cal):
        return cal
    dates: set = set()
    for p in sample.SAMPLE:
        if p.kind == "large_cap":
            dates |= set(alpaca.to_frame(alpaca.fetch_bars(p.symbol, START, END, "raw", live=False)).date)
    return pd.DatetimeIndex(sorted(dates))


def analyse() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (symbols_table, days_table). Reads only the cache."""
    sessions = sessions_from_cache()
    meta = sample.sample_frame()
    sym_rows, day_frames = [], []
    for m in meta.to_dict("records"):
        s = m["symbol"]
        a_raw = alpaca.to_frame(alpaca.fetch_bars(s, START, END, "raw", live=False))
        a_all = alpaca.to_frame(alpaca.fetch_bars(s, START, END, "all", live=False))
        try:
            t = tiingo.to_frame(tiingo.fetch_prices(s, START, END, live=False))
            t_status = "ok"
        except LookupError:
            t, t_status = tiingo.to_frame({}), "not fetched"
        d = compare.flag_causes(compare.add_metrics(compare.merge_days(a_raw, a_all, t)))
        d.insert(0, "symbol", s)
        row = compare.summarise_symbol(d, sessions, a_raw, t)
        row = {"symbol": s, "kind": m["kind"], "u_delist_date": m.get("u_delist_date"),
               "u_delist_reason": m.get("u_delist_reason"), "u_delist_date_basis": m.get("u_delist_date_basis"),
               "tiingo_fetch": t_status, **row}
        dd = pd.to_datetime(row["u_delist_date"]) if row["u_delist_date"] else pd.NaT
        for src, frame in (("alpaca", a_raw), ("tiingo", t)):
            cut = compare.delist_cutoff(frame, dd)
            row[f"{src}_last_traded"] = cut["last_traded"]
            row[f"{src}_last_traded_minus_delist_days"] = (
                (cut["last_traded"] - dd).days if pd.notna(cut["last_traded"]) else None)
            row[f"{src}_traded_after_delist"] = cut["traded_after"]
            row[f"{src}_flat_after_last_trade"] = cut["flat_after_trade"]
            row[f"{src}_first_after_price_ratio"] = cut["first_after_ratio"]
        row["flags"] = "; ".join(compare.symbol_flags(row, m))
        sym_rows.append(row)
        day_frames.append(d)
    return pd.DataFrame(sym_rows), pd.concat(day_frames, ignore_index=True)


def write_results(symbols: pd.DataFrame, days: pd.DataFrame) -> dict[str, str]:
    out = config.reports_dir()
    paths = {"symbols": out / "symbols.csv", "days": out / "days.parquet", "disagreements": out / "disagreements.csv",
             "sample": out / "sample.csv"}
    symbols.to_csv(paths["symbols"], index=False)
    days.to_parquet(paths["days"], index=False)
    cols = ["symbol", "date", "cause", "a_close", "t_close", "close_rel_diff", "a_volume", "t_volume", "adj_ratio"]
    # both sources have the bar but disagree (coverage differences at the edges are counted in symbols.csv)
    both = days.in_alpaca & days.in_tiingo
    days.loc[both & (days.cause != ""), cols].to_csv(paths["disagreements"], index=False)
    sample.sample_frame().to_csv(paths["sample"], index=False)
    return {k: str(v) for k, v in paths.items()}
