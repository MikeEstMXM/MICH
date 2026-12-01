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
    return problems
