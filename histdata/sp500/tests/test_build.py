from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd
import pytest

from mich_sp500 import build as B
from mich_sp500.validate import check
from .conftest import S, seg, spell, write_bars


def run_build(w, as_of=date(2024, 1, 17), pending=None, tmp=None, overrides=None):
    pf = tmp / "pending.csv" if tmp else None
    if pf is not None:
        (pending if pending is not None else pd.DataFrame(columns=["index_id", "effective_date", "remove_ticker", "add_ticker",
                                                               "add_company_name", "add_bars_symbol"])).to_csv(pf, index=False)
    of = w["out"].parent / "overrides.csv"  # absent unless a test writes one: the real overrides must not leak in
    if overrides is not None:
        overrides.to_csv(of, index=False)
    return B.build(as_of=as_of, out=w["out"], nasdaq=w["nasdaq"], source=w["source"], pending_file=pf, overrides_file=of)


def tables(w):
    return pd.read_parquet(w["out"] / "index_membership_spans.parquet"), pd.read_parquet(w["out"] / "index_membership_daily.parquet")


def days(daily, sym):
    return sorted(pd.to_datetime(daily[daily.symbol == sym]["date"]).dt.date)


def test_member_from_added_date_through_the_day_before_removal(world, tmp_path):
    run_build(world, tmp=tmp_path)
    spans, daily = tables(world)
    ccc = spans[spans.spell_id == "SP0005"].iloc[0]
    assert ccc.from_date == S[5] and ccc.to_date == S[9] - timedelta(days=1)  # S[9] is the removal day
    assert days(daily, "CCC") == S[5:9]  # S[8] is the last member day; the removal day is out


def test_open_ended_membership_has_no_end_date(world, tmp_path):
    run_build(world, tmp=tmp_path)
    spans, daily = tables(world)
    assert spans[spans.spell_id == "SP0001"].iloc[0].to_date is None
    assert days(daily, "AAA") == S


def test_rename_follows_the_bars_symbol_not_the_ticker(world, tmp_path):
    run_build(world, tmp=tmp_path)
    spans, daily = tables(world)
    assert days(daily, "OLD") == S[:3] and days(daily, "NEW") == S[3:]
    two = spans[spans.spell_id == "SP0003"].sort_values("from_date")
    assert list(two.symbol) == ["OLD", "NEW"] and list(two.symbol_basis) == ["bars", "bars"]
    assert two.iloc[0].to_date == S[3] - timedelta(days=1)  # no hole between the two pieces


def test_reused_ticker_is_never_tagged_outside_the_map(world, tmp_path):
    info = run_build(world, tmp=tmp_path)
    spans, daily = tables(world)
    assert days(daily, "ZZZ") == []  # ZZZ has bars on S[0], S[1] and later, but the map gives this spell none
    z = spans[spans.spell_id == "SP0004"]
    assert list(z.symbol_basis) == ["asof"] and info["spans_asof_only"] == 1


def test_membership_without_bars_is_still_counted(world, tmp_path):
    info = run_build(world, tmp=tmp_path)
    # member-days: AAA 12, BBB 6 (S[0]..S[5]), OLD/NEW 12, ZZZ 2024-01-02..04 = 3, CCC 4  -> bars cover all but ZZZ's 3 and BBB's 0
    assert info["member_days"] == 12 + 6 + 12 + 3 + 4 and info["member_days_with_bar"] == 12 + 6 + 12 + 4


def test_gap_between_segments_with_sessions_becomes_an_asof_span(world, tmp_path):
    members = pd.DataFrame([spell("SP0009", "AAA", S[0])])
    m = pd.DataFrame([seg("SP0009", "AAA", S[0], S[2]), seg("SP0009", "AAA", S[6], S[-1])])
    spans = B.make_spans(members, m, S)
    assert [(r.symbol_basis, r.from_date, r.to_date) for r in spans.itertuples()] == [
        ("bars", S[0], S[2]), ("asof", S[3], S[6] - timedelta(days=1)), ("bars", S[6], None)]


def test_stretch_with_no_session_is_absorbed_not_a_row_of_its_own(world):
    # removed on a Monday: the weekend belongs to the last piece, and a member added before the bars start keeps added_date
    members = pd.DataFrame([spell("SP0009", "AAA", "1999-03-04", removed="2024-01-08")])  # Mon 8 Jan
    m = pd.DataFrame([seg("SP0009", "AAA", S[0], date(2024, 1, 5))])  # Fri 5 Jan is the last bar
    spans = B.make_spans(members, m, S)
    assert len(spans) == 1
    r = spans.iloc[0]
    assert r.from_date == date(1999, 3, 4) and r.to_date == date(2024, 1, 7)


def test_tail_after_the_last_bar_is_absorbed_for_a_current_member(world):
    members = pd.DataFrame([spell("SP0009", "AAA", S[0])])
    spans = B.make_spans(members, pd.DataFrame([seg("SP0009", "AAA", S[0], S[-1])]), S)
    assert len(spans) == 1 and spans.iloc[0].to_date is None


def test_counts_per_session(world, tmp_path):
    run_build(world, tmp=tmp_path)
    spans, _ = tables(world)
    per = B.members_per_session(spans, S)
    # S[0..2]: AAA BBB OLD ZZZ = 4; S[3..4]: AAA BBB NEW ZZZ(until the 5th) ; later ...
    assert per.iloc[0] == 4 and per.loc[S[-1]] == 2  # AAA and NEW only at the end (CCC left on S[9])


def test_validate_passes_on_a_fresh_build_and_catches_a_tampered_table(world, tmp_path):
    run_build(world, tmp=tmp_path)
    problems = check(world["out"], world["nasdaq"])
    assert all("outside" in p for p in problems), problems  # only the 500-507 count rule fails on a 5-name world
    daily = pd.read_parquet(world["out"] / "index_membership_daily.parquet")
    daily.iloc[1:].to_parquet(world["out"] / "index_membership_daily.parquet", index=False)
    assert any("does not match" in p for p in check(world["out"], world["nasdaq"]))


def test_two_members_on_one_symbol_and_day_is_an_error(world, tmp_path):
    members = pd.concat([world["members"], pd.DataFrame([spell("SP0006", "AAA", S[0])])], ignore_index=True)
    members.to_parquet(world["source"] / "membership.parquet", index=False)
    pd.concat([world["bars_map"], pd.DataFrame([seg("SP0006", "AAA", S[0], S[-1])])]).to_parquet(
        world["source"] / "membership_bars_symbol_map.parquet", index=False)
    with pytest.raises(ValueError, match="two members"):
        run_build(world, tmp=tmp_path)


# -- announced changes ---------------------------------------------------------------------------------------------

PENDING = pd.DataFrame([dict(index_id="sp500", effective_date="2024-01-12", remove_ticker="AAA", add_ticker="NWCO",
                             add_company_name="New Co", add_bars_symbol="NWCO")])


def test_pending_change_before_its_date_is_only_reported(world, tmp_path):
    info = run_build(world, as_of=date(2024, 1, 11), pending=PENDING, tmp=tmp_path)
    spans, _ = tables(world)
    assert info["pending_applied"] == [] and info["pending_not_applied"][0]["add"] == "NWCO"
    assert "not applied" in info["pending_not_applied"][0]["note"]
    assert spans[spans.spell_id == "SP0001"].iloc[0].to_date is None and "NWCO" not in set(spans.symbol)


def test_pending_change_on_or_after_its_date_is_applied(world, tmp_path):
    write_bars(world["nasdaq"], {"NWCO": S[8:]})
    info = run_build(world, as_of=date(2024, 1, 12), pending=PENDING, tmp=tmp_path)
    spans, daily = tables(world)
    assert [a["add"] for a in info["pending_applied"]] == ["NWCO"]
    aaa = spans[spans.spell_id == "SP0001"].iloc[0]
    assert aaa.to_date == date(2024, 1, 11)  # last member day is the day before the effective date
    new = spans[spans.symbol == "NWCO"].iloc[0]
    assert new.from_date == date(2024, 1, 12) and new.to_date is None and new.symbol_basis == "bars"
    assert days(daily, "AAA")[-1] == date(2024, 1, 11)
    assert days(daily, "NWCO") == [d for d in S[8:] if d >= date(2024, 1, 12)]


def test_pending_change_already_in_the_source_is_not_doubled(world, tmp_path):
    members = pd.concat([world["members"], pd.DataFrame([spell("SP0006", "NWCO", "2024-01-12")])], ignore_index=True)
    members.loc[members.ticker_current == "AAA", "removed_date"] = pd.Timestamp("2024-01-12")
    m2, _, p = B.apply_pending(members, world["bars_map"], PENDING, date(2024, 1, 20))
    assert p.applied == [] and "already" in p.skipped[0]["note"] and len(m2) == len(members)


def ov(action, symbol, f, t, spell_id="SP0001"):
    return pd.DataFrame([dict(spell_id=spell_id, action=action, symbol=symbol, from_date=f.isoformat(), to_date=t.isoformat(), reason="test")])


def test_override_drop_turns_a_mapped_stretch_into_an_asof_span_and_add_remaps_it(world, tmp_path):
    # AAA's bars are declared the wrong security for S[2]..S[5]; ZZZ's early bars (S[0..1]) stand in for S[0]..S[1]
    drop = ov("drop", "AAA", S[2], S[5])
    run_build(world, tmp=tmp_path, overrides=drop)
    spans, daily = tables(world)
    assert days(daily, "AAA") == S[:2] + S[6:]
    gap = spans[(spans.spell_id == "SP0001") & (spans.symbol_basis == "asof")]
    assert [(r.from_date, r.to_date) for r in gap.itertuples()] == [(S[2], S[5])]
    both = pd.concat([ov("drop", "AAA", S[0], S[1]), ov("add", "ZZZ", S[0], S[1])], ignore_index=True)
    run_build(world, tmp=tmp_path, overrides=both)
    _, daily = tables(world)
    assert days(daily, "ZZZ")[:2] == S[:2] and not set(days(daily, "AAA")) & set(S[:2])


def test_override_that_matches_nothing_is_an_error(world, tmp_path):
    with pytest.raises(ValueError, match="matches no map row"):
        run_build(world, tmp=tmp_path, overrides=ov("drop", "NOPE", S[0], S[1]))


def test_build_records_the_overrides_it_applied(world, tmp_path):
    info = run_build(world, tmp=tmp_path, overrides=ov("drop", "AAA", S[2], S[5]))
    assert info["map_overrides_applied"][0]["symbol"] == "AAA"


# -- the source's map stops at its last bars day ---------------------------------------------------------------------

def test_current_members_are_tagged_on_bars_that_arrive_after_the_map_ends(world, tmp_path):
    nxt = S[-1] + timedelta(days=1)
    write_bars(world["nasdaq"], {"AAA": [nxt], "NEW": [nxt], "BBB": [nxt]})
    info = run_build(world, as_of=nxt, tmp=tmp_path)
    _, daily = tables(world)
    assert days(daily, "AAA")[-1] == nxt and days(daily, "NEW")[-1] == nxt  # current members: the map's last segment is open-ended
    assert nxt not in days(daily, "BBB")                                      # removed: stays removed
    assert info["open_segments_extended"] == 2


def test_member_removed_by_a_pending_change_keeps_its_bars_until_the_day_before(world, tmp_path):
    """The map stops at the source's last bars day; AAA leaves on a later date: its bars up to the day before must stay tagged
    (found in the first real run: the AES -> SN change dropped AES's last two sessions and the member count read 502)."""
    nxt = [S[-1] + timedelta(days=i) for i in (1, 2, 3)]
    write_bars(world["nasdaq"], {"AAA": nxt, "NWCO": nxt})
    pend = pd.DataFrame([dict(index_id="sp500", effective_date=nxt[2].isoformat(), remove_ticker="AAA", add_ticker="NWCO",
                              add_company_name="New Co", add_bars_symbol="NWCO")])
    run_build(world, as_of=nxt[2], pending=pend, tmp=tmp_path)
    _, daily = tables(world)
    assert days(daily, "AAA")[-1] == nxt[1]
    assert days(daily, "NWCO") == [nxt[2]]
