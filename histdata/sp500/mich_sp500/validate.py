"""Checks on the built tables (run after every build; also exercised by tests/test_real_data.py)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from . import config
from .build import bars_window, expand, match_bars, members_per_session

COUNT_RANGE = (500, 507)  # members on any session of 2016-01-04 .. last bar (the owner's sanity range)


def read_tables(out: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    spans = pd.read_parquet(out / config.SPANS_FILE)
    daily = pd.read_parquet(out / config.DAILY_FILE)
    return spans, daily


def check(out: Path | None = None, nasdaq: Path | None = None) -> list[str]:
    """Return a list of problems (empty = fine)."""
    out, nasdaq = out or config.out_dir(), nasdaq or config.nasdaq_dir()
    spans, daily = read_tables(out)
    sessions, _ = bars_window(nasdaq)
    problems: list[str] = []
    per = members_per_session(spans, sessions)
    bad = per[(per < COUNT_RANGE[0]) | (per > COUNT_RANGE[1])]
    if len(bad):
        problems.append(f"{len(bad)} sessions have a member count outside {COUNT_RANGE}: first {bad.index[0]} = {bad.iloc[0]}")
    if daily.duplicated(["index_id", "symbol", "date"]).any():
        problems.append("duplicate (index_id, symbol, date) in the daily table")
    want = match_bars(expand(spans, sessions, basis="bars"), nasdaq)
    key = ["symbol", "date", "spell_id"]
    norm = lambda df: df[key].assign(date=pd.to_datetime(df["date"])).sort_values(key).reset_index(drop=True)  # noqa: E731
    if len(want) != len(daily) or (norm(want) != norm(daily)).any().any():  # (not .equals: date resolution differs)
        problems.append(f"daily table does not match spans + bars ({len(daily)} rows, expected {len(want)})")
    if spans["from_date"].isna().any() or (spans["to_date"].notna() & (spans["to_date"] < spans["from_date"])).any():
        problems.append("a span ends before it starts")
    problems += suspect_bars(daily, nasdaq)
    return problems


def suspect_bars(daily: pd.DataFrame, nasdaq: Path) -> list[str]:
    """A mapped symbol whose bars look like a different security: more than 5% zero-volume (carried-forward) days inside
    its tagged days, or a median close under $3 (the PARA mistake). A real member can trip this; then check it and add a
    ``map_overrides.csv`` row, or accept it here on purpose."""
    import duckdb

    pat = f"{nasdaq}/bars/adjustment=raw/letter=*/*.parquet"
    con = duckdb.connect()
    if "volume" not in {r[0] for r in con.execute(f"describe select * from read_parquet('{pat}')").fetchall()}:
        return []  # (tiny test worlds have no volume)
    con.register("d", daily[["symbol", "date", "spell_id"]])
    rows = con.execute(f"""select d.spell_id, d.symbol, count(*) n, avg((b.volume = 0)::int) z, median(b.close) m
                           from d join read_parquet('{pat}') b on b.symbol = d.symbol and b.date = d.date
                           group by 1, 2 having avg((b.volume = 0)::int) > 0.05 or median(b.close) < 3 order by 1, 2""").fetchall()
    return [f"{sp} {sym}: {n} tagged days, {z:.0%} zero-volume, median close {m:.2f}: do the bars belong to this company?"
            for sp, sym, n, z, m in rows if sym not in ACCEPTED_THIN]


ACCEPTED_THIN: set[str] = set()  # symbols checked by hand and left as they are
