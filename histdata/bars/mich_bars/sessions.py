"""Exchange trading calendar from Alpaca /v2/calendar (cached by the client; also saved as bars/calendar.parquet)."""
from __future__ import annotations

import pandas as pd

from . import config
from .client import AlpacaClient


def get_calendar(cl: AlpacaClient, start: str = "2016-01-01", end: str = "2026-12-31", *, save: bool = True, refresh: bool = False) -> pd.DataFrame:
    """One row per NYSE/Nasdaq session: date, open, close (local NY HH:MM; early closes show 13:00), settlement_date."""
    rows = cl.get_ok("/v2/calendar", {"start": start, "end": end}, api="trading", source="alpaca_probe", refresh=refresh).body
    df = pd.DataFrame(rows)[["date", "open", "close", "settlement_date"]]
    df["early_close"] = df["close"] != "16:00"
    if save:
        d = config.bars_dir()
        d.mkdir(parents=True, exist_ok=True)
        df.to_parquet(d / "calendar.parquet", index=False)
    return df
