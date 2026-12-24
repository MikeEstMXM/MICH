"""Merging a night's FinzData bars into what we keep."""
from _pricing import bar, stored

from mich_futures.prices import store as s


def test_new_bars_are_added_and_nothing_is_ever_dropped_when_the_window_moves_on():
    old = stored(bar(d="2026-11-24"), bar(d="2026-11-25"))
    merged, st = s.merge(old, [bar(d="2026-11-25"), bar(d="2026-12-23")])        # the vendor no longer sends the 24th
    assert sorted(k[2] for k in merged) == ["2026-11-24", "2026-11-25", "2026-12-23"]
    assert st.new == 1 and st.revised == 0


def test_the_stored_dict_is_not_modified():
    old = stored(bar(close=1.0, status="preliminary"))
    s.merge(old, [bar(close=2.0)])
    assert next(iter(old.values()))["close"] == 1.0


def test_a_preliminary_bar_is_replaced_by_the_next_answer_and_becomes_final():
    old = stored(bar(close=100.0, status="preliminary"))
    merged, st = s.merge(old, [bar(close=100.25, status="final")])
    b = next(iter(merged.values()))
    assert b["close"] == 100.25 and b["status"] == "final"
    assert st.finalised == 1 and st.replaced == 1 and st.revised == 0


def test_a_preliminary_bar_that_does_not_change_is_not_news():
    old = stored(bar(status="preliminary"))
    merged, st = s.merge(old, [bar(status="preliminary")])
    assert merged == old and (st.new, st.replaced, st.finalised, st.revised) == (0, 0, 0, 0)


def test_a_final_bar_that_is_corrected_by_the_vendor_is_replaced_and_counted():
    old = stored(bar(close=100.0))
    merged, st = s.merge(old, [bar(close=101.0)])
    assert next(iter(merged.values()))["close"] == 101.0 and st.revised == 1 and "ESH27 2026-12-23: 100.0 -> 101.0" in st.revisions


def test_a_preliminary_answer_never_replaces_a_final_bar():
    old = stored(bar(close=100.0))
    merged, st = s.merge(old, [bar(close=999.0, status="preliminary")])
    assert next(iter(merged.values()))["close"] == 100.0 and st.ignored == 1


def test_the_same_final_bar_twice_changes_nothing():
    old = stored(bar())
    merged, st = s.merge(old, [bar()])
    assert merged == old and st.revised == 0 and st.new == 0


def test_float_noise_is_not_a_revision():
    old = stored(bar(close=0.1 + 0.2))
    _, st = s.merge(old, [bar(close=0.3)])
    assert st.revised == 0


def test_parquet_round_trip_keeps_every_column(tmp_path):
    b = stored(bar(), bar(contract="ESM27", month="2027-06", d="2026-12-22", status="preliminary", close=7.5))
    p = tmp_path / "x.parquet"
    p.write_bytes(s.to_bytes(b))
    assert s.load(p) == b
    assert s.load(tmp_path / "none.parquet") == {}


def test_serialised_bytes_do_not_depend_on_insertion_order():
    a, b = bar(d="2026-12-22"), bar(d="2026-12-23")
    assert s.to_bytes(stored(a, b)) == s.to_bytes(stored(b, a))


def test_a_final_bar_with_the_same_close_takes_a_volume_or_open_interest_the_vendor_filled_in_later():
    old = stored(bar(volume=100.0, oi=0.0))
    merged, st = s.merge(old, [bar(volume=120.0, oi=777.0)])
    b = next(iter(merged.values()))
    assert (b["volume"], b["open_interest"]) == (120.0, 777.0) and st.revised == 0
