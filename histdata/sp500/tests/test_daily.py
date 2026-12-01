"""Daily refresh of the membership tag: publish-if-valid, idempotence, pending changes, Wikipedia drift."""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from mich_sp500 import daily, drift, validate
from .conftest import S, write_bars

EMPTY = pd.DataFrame(columns=["index_id", "effective_date", "remove_ticker", "add_ticker", "add_company_name", "add_bars_symbol"])
WIKI = """== S&P 500 component stocks ==
{| class="wikitable sortable" id="constituents"
|-
! Symbol !! Security
|-
|| {{NyseSymbol|AAA}}
|| [[Triple A]]
|-
|| {{NasdaqSymbol|NEW}}
|| [[New Inc]]
|-
|| {{Cboe Symbol|CCC}}
|| [[Triple C]]
|}
== Selected changes ==
|| {{NyseSymbol|ZZZ}}
"""


@pytest.fixture(autouse=True)
def small_world_counts(monkeypatch):
    monkeypatch.setattr(validate, "COUNT_RANGE", (1, 10))  # the test world has 2-5 members, not ~503
    monkeypatch.setattr(drift, "MIN_EXPECTED", 2)


def go(w, tmp_path, as_of=date(2024, 1, 17), pending=EMPTY, wiki=WIKI, **kw):
    pf, of = tmp_path / "pending.csv", tmp_path / "overrides.csv"
    pending.to_csv(pf, index=False)
    return daily.run(as_of, out=w["out"], nasdaq=w["nasdaq"], pending_file=pf, overrides_file=of, wiki_text=wiki, **kw)


def mtimes(w):
    return {p.name: p.stat().st_mtime_ns for p in w["out"].glob("*") if p.is_file()}


def test_first_run_publishes_valid_tables(world, tmp_path):
    res = go(world, tmp_path)
    assert res["ok"] and sorted(res["changed"]) == ["index_membership_daily.parquet", "index_membership_spans.parquet"]
    assert (world["out"] / "BUILD.json").exists() and not list(world["out"].glob("_build*"))  # scratch folder cleaned
    assert res["members_on_last_session"] == 2  # AAA and NEW still members on the last session


def test_rerun_changes_nothing(world, tmp_path):
    go(world, tmp_path)
    before = mtimes(world)
    res = go(world, tmp_path)
    assert res["ok"] and res["changed"] == [] and mtimes(world) == before


def test_new_bars_extend_the_daily_table(world, tmp_path):
    go(world, tmp_path)
    n = len(pd.read_parquet(world["out"] / "index_membership_daily.parquet"))
    nxt = S[-1] + timedelta(days=1)  # a calendar session after the last bar (conftest lists 3 future ones)
    write_bars(world["nasdaq"], {"AAA": [nxt]})
    res = go(world, tmp_path, as_of=nxt)
    assert res["changed"] and res["bars_last_session"] == nxt.isoformat()
    daily_now = pd.read_parquet(world["out"] / "index_membership_daily.parquet")
    assert len(daily_now) == n + 1 and (daily_now.symbol.eq("AAA") & pd.to_datetime(daily_now.date).dt.date.eq(nxt)).any()


def test_invalid_build_is_not_published_and_keeps_yesterdays_tables(world, tmp_path, monkeypatch):
    go(world, tmp_path)
    before = mtimes(world)
    monkeypatch.setattr(validate, "COUNT_RANGE", (100, 200))
    res = go(world, tmp_path, as_of=date(2024, 1, 18))
    assert not res["ok"] and res["problems"] and mtimes(world) == before


def test_pending_change_is_applied_on_its_effective_date_only(world, tmp_path):
    write_bars(world["nasdaq"], {"NWCO": S[8:]})
    pend = pd.DataFrame([dict(index_id="sp500", effective_date="2024-01-12", remove_ticker="AAA", add_ticker="NWCO",
                              add_company_name="New Co", add_bars_symbol="NWCO")])
    early = go(world, tmp_path, as_of=date(2024, 1, 11), pending=pend)
    assert early["pending_applied"] == [] and any("waiting" in w for w in early["warnings"])
    late = go(world, tmp_path, as_of=date(2024, 1, 12), pending=pend)
    assert [a["add"] for a in late["pending_applied"]] == ["NWCO"] and "index_membership_spans.parquet" in late["changed"]
    again = go(world, tmp_path, as_of=date(2024, 1, 13), pending=pend)
    assert again["pending_applied"][0]["add"] == "NWCO"  # applied again from the same file, same result
    assert again["changed"] == []


def test_wikipedia_parse_handles_every_symbol_template():
    assert drift.parse_constituents(WIKI) == {"AAA", "NEW", "CCC"}


def test_drift_is_reported_as_a_warning_not_a_failure(world, tmp_path):
    res = go(world, tmp_path)  # ours on 2024-01-17: AAA, NEW (CCC left on S[9]); wiki lists AAA, NEW, CCC
    assert res["ok"] and res["wikipedia"]["only_in_wikipedia"] == ["CCC"] and res["wikipedia"]["only_in_ours"] == []
    assert any("differs from Wikipedia" in w for w in res["warnings"])


def test_failed_wikipedia_fetch_is_a_warning(world, tmp_path, monkeypatch):
    def boom(timeout=30.0):
        raise OSError("network down")
    monkeypatch.setattr(drift, "fetch_wikipedia", boom)
    res = go(world, tmp_path, wiki=None)
    assert res["ok"] and res["wikipedia"]["checked"] is False and any("skipped" in w for w in res["warnings"])


def test_layout_change_is_not_mistaken_for_drift(world, tmp_path, monkeypatch):
    monkeypatch.setattr(drift, "MIN_EXPECTED", 50)
    res = go(world, tmp_path)
    assert res["wikipedia"]["checked"] is False and "layout" in res["wikipedia"]["error"]
