"""Checks the *built* parquet files (skipped when the data has not been built on this machine)."""
import pandas as pd
import pytest

from mich_universe import config

UNI = config.universe_dir() / "universe.parquet"
pytestmark = pytest.mark.skipif(not UNI.exists(), reason="universe.parquet not built")

PLAN_COLS = ["security_id", "symbol", "name", "cik", "exchange", "status", "list_date", "delist_date", "delist_reason",
             "successor_symbol", "prior_symbols", "sources", "confidence"]


@pytest.fixture(scope="module")
def uni():
    return pd.read_parquet(UNI)


def test_plan_columns_present(uni):
    assert set(PLAN_COLS) <= set(uni.columns)


def test_security_id_unique_and_formatted(uni):
    assert uni.security_id.is_unique
    assert uni.security_id.str.match(r"^[^:]+:(nocik|\d+):\d{4}(#\d+)?$").all()


def test_enums(uni):
    assert set(uni.status) <= {"active", "delisted", "unknown"}
    assert set(uni.delist_reason.dropna()) <= {"merger", "bankruptcy", "moved_otc", "voluntary", "noncompliance", "unknown"}
    assert uni[uni.status == "active"].delist_reason.isna().all()


def test_every_row_has_sources_and_dates_are_ordered(uni):
    assert uni.sources.map(len).min() >= 1
    both = uni.dropna(subset=["list_date", "delist_date"])
    assert (both.list_date <= both.delist_date).mean() > 0.995   # a handful of ipo-year approximations may invert


def test_source_rows_link_to_known_ids(uni):
    src = pd.read_parquet(config.universe_dir() / "universe_source_rows.parquet", columns=["source", "security_id"])
    linked = src.security_id.dropna()
    assert linked.isin(set(uni.security_id)).all()
