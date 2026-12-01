"""Checks on the real tables in ~/data/mich/sp500 (skipped when they have not been built)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from mich_sp500 import config
from mich_sp500.build import bars_window, members_per_session
from mich_sp500.validate import check

OUT, NAS = config.out_dir(), config.nasdaq_dir()
pytestmark = pytest.mark.skipif(not (OUT / config.SPANS_FILE).exists() or not (NAS / "bars" / "calendar.parquet").exists(),
                                reason="real data not available")


@pytest.fixture(scope="module")
def spans():
    return pd.read_parquet(OUT / config.SPANS_FILE)


@pytest.fixture(scope="module")
def daily():
    d = pd.read_parquet(OUT / config.DAILY_FILE)
    d["date"] = pd.to_datetime(d["date"])
    return d


def member(daily, sym, day):
    return bool(((daily.symbol == sym) & (daily.date == pd.Timestamp(day))).any())


def test_member_count_is_500_to_507_on_every_session(spans):
    sessions, _ = bars_window(NAS)
    per = members_per_session(spans, sessions)
    assert sessions[0] == date(2016, 1, 4)
    assert per.min() >= 500 and per.max() <= 507, (per.min(), per.max())


def test_validate_finds_nothing():
    assert check() == []


def test_additions_start_on_their_effective_date(daily):
    assert not member(daily, "TSLA", "2020-12-18") and member(daily, "TSLA", "2020-12-21")  # TSLA joined Mon 21 Dec 2020
    assert not member(daily, "PLTR", "2024-09-20") and member(daily, "PLTR", "2024-09-23")
    assert not member(daily, "OKTA", "2026-11-03") and member(daily, "OKTA", "2026-11-04")  # S&P release date, not the wiki's 10-30


def test_removals_end_the_day_before(daily, spans):
    ilmn = spans[(spans.symbol == "ILMN")].sort_values("from_date")
    assert len(ilmn) == 2  # removed in 2024, back in 2026: two spells, not one long one
    assert member(daily, "ILMN", "2024-06-20") and not member(daily, "ILMN", "2024-06-24") and not member(daily, "ILMN", "2025-06-02")
    assert member(daily, "ILMN", "2026-11-27")


def test_dual_class_shares_are_two_members(daily):
    for day in ("2016-01-04", "2021-06-01", "2026-11-27"):
        assert member(daily, "GOOG", day) and member(daily, "GOOGL", day)
    for day in ("2016-01-04", "2026-11-27"):
        assert member(daily, "FOX", day) and member(daily, "FOXA", day)


def test_rename_follows_the_company(daily):
    # Facebook -> Meta (ticker change 2022-06-09): the bars carry the history under META, and it is a member throughout
    assert member(daily, "META", "2016-06-01") and member(daily, "META", "2022-06-08") and member(daily, "META", "2022-06-09")
    assert not member(daily, "FB", "2020-01-02")  # FB is not a separate member
    # Mylan -> Viatris: MYL bars before 2020-11-12, VTRS after
    assert member(daily, "MYL", "2019-06-03") and not member(daily, "VTRS", "2019-06-03")
    assert member(daily, "VTRS", "2021-06-01") and not member(daily, "MYL", "2021-06-01")


def test_reused_ticker_ir_is_not_the_old_company(daily):
    # IR before 2020-03-03 is Gardner Denver in the bars; Ingersoll-Rand plc (now TT) was the member
    assert not member(daily, "IR", "2019-06-03") and member(daily, "TT", "2019-06-03")
    assert not member(daily, "IR", "2020-03-02") and member(daily, "IR", "2020-03-03")


def test_pending_replacement_is_not_applied_before_its_date(spans):
    # SN replaces AES from 2026-12-02. While the build date is earlier AES stays a member and SN is absent.
    info = pd.read_json(OUT / config.BUILD_FILE, typ="series")
    if date.fromisoformat(info["as_of"]) < date(2026, 12, 2):
        assert spans[spans.symbol == "AES"].iloc[0].to_date is None and "SN" not in set(spans.symbol)
    else:
        assert spans[spans.symbol == "AES"].iloc[0].to_date == date(2026, 12, 1)
        assert spans[spans.symbol == "SN"].iloc[0].from_date == date(2026, 12, 2)


def test_bars_coverage_is_in_the_expected_band():
    info = pd.read_json(OUT / config.BUILD_FILE, typ="series")
    assert 95.0 <= info["coverage_pct"] <= 100.0  # 96.2% at the first build (companies with no bars account for the gap)
    assert info["member_days_with_bar"] == len(pd.read_parquet(OUT / config.DAILY_FILE, columns=["symbol"]))


def test_paramount_lineage_is_not_tagged_on_the_wrong_PARA_bars(daily, spans):
    """SP0127's mapped PARA bars are a different (penny, mostly zero-volume) security; VIAC holds the real series."""
    assert not (daily.symbol == "PARA").any()
    assert member(daily, "VIAC", "2020-06-01") and not member(daily, "VIAC", "2019-12-04")
    assert member(daily, "SKYD", "2026-11-27")
    gap = spans[(spans.spell_id == "SP0127") & (spans.symbol_basis == "asof")]
    assert len(gap) == 1  # 2022-02-17..2025-08-06 (CBS bars fill the time before VIAC's first bar)


def test_nyse_gap_names_are_tagged_after_the_2026_12_01_pull(daily, spans):
    """48 NYSE members were never requested from Alpaca; map_overrides.csv ties their spells to the bars pulled later."""
    for sym, day in (("AVB", "2020-06-01"), ("HES", "2019-06-03"), ("K", "2024-06-03"), ("IPG", "2017-06-01"), ("GAP", "2018-06-01"),
                     ("FBIN", "2019-06-03"), ("DINO", "2019-06-03"), ("BFH", "2018-06-01"), ("COG", "2019-06-03"), ("CTRA", "2023-06-01"),
                     ("TSO", "2016-06-01"), ("CBS", "2018-06-01"), ("CDAY", "2022-06-01"), ("DAY", "2024-06-03")):
        assert member(daily, sym, day), (sym, day)
    assert not member(daily, "CTRA", "2019-06-03")           # Contura Energy's bars under the reused ticker
    assert not member(daily, "AA", "2016-11-02")             # Alcoa Corp, not Arconic Inc
    assert not member(daily, "GPS", "2018-06-01") and not member(daily, "FBHS", "2019-06-03")   # the renamed series is tagged once, on the successor
