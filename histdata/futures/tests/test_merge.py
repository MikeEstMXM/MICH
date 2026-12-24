"""Roll re-basing: the vendor rewrites a block of recent bars at a roll and leaves older ones; the series must not jump."""
import pytest

from mich_futures import bars


def dates(n, start=1):
    return [f"2026-{(i - 1) // 28 + 1:02d}-{(i - 1) % 28 + 1:02d}" for i in range(start, start + n)]


def raw(prices):
    return {d: (p, p * 1.01, p * 0.99, p, 1000.0) for d, p in zip(dates(len(prices)), prices)}


def stored_of(raw_bars):
    return {d: (b, 1.0) for d, b in raw_bars.items()}


def closes(st):
    return {d: st[d][0][3] * st[d][1] for d in st}


def rewrite(raw_bars, first_idx, last_idx, factor):
    """What the vendor serves after a roll: bars first..last multiplied by `factor` (rounded to cents), the rest untouched."""
    ds = sorted(raw_bars)
    out = dict(raw_bars)
    for d in ds[first_idx:last_idx + 1]:
        o, h, l, c, v = raw_bars[d]
        out[d] = tuple(round(x * factor, 2) for x in (o, h, l, c)) + (v,)
    return out


PRICES = [100.0 + (i % 7) * 0.5 + i * 0.1 for i in range(60)]


def test_first_load_is_just_the_vendor_values():
    st, ev = bars.merge_symbol("X", {}, raw(PRICES))
    assert ev is None and len(st) == 60 and all(g == 1.0 for _, g in st.values())


def test_roll_rewrite_rebases_older_bars_so_the_series_is_continuous():
    old = raw(PRICES)
    stored = stored_of(old)
    fresh = rewrite(old, 30, 55, 1.01)                                 # vendor multiplied bars 30..55; 56..59 are the new contract
    st, ev = bars.merge_symbol("X", stored, fresh)
    assert ev is not None and ev.factor == pytest.approx(1.01, abs=1e-4) and ev.kind == "roll"
    assert ev.block_from == dates(60)[30] and ev.block_to == dates(60)[55] and ev.bars_scaled == 30
    c = closes(st)
    ds = sorted(c)
    # older bars were lifted by R: no step between bar 29 and bar 30 any more
    assert c[ds[29]] == pytest.approx(PRICES[29] * 1.01, rel=1e-6)
    assert c[ds[30]] / c[ds[29]] == pytest.approx(PRICES[30] / PRICES[29], rel=2e-4)
    assert c[ds[59]] == PRICES[59]                                     # newest bars untouched


def test_rebase_also_reaches_bars_that_left_the_window():
    old = raw(PRICES)
    stored = stored_of(old)
    window = {d: b for d, b in old.items() if d >= dates(60)[10]}      # vendor's window starts at bar 10
    fresh = rewrite(window, 20, 45, 0.98)
    st, ev = bars.merge_symbol("X", stored, fresh)
    c = closes(st)
    ds = sorted(c)
    assert len(st) == 60                                               # nothing dropped
    assert c[ds[0]] == pytest.approx(PRICES[0] * 0.98, rel=1e-6)       # a bar outside the new window
    assert ev.bars_scaled == 10 + 20                                   # 10 out of the window + 20 un-rewritten ones inside it


def test_second_night_after_a_rebase_changes_nothing():
    """The vendor's raw bars are compared with the raw we stored, not with our adjusted ones, so a re-base is not undone."""
    old = raw(PRICES)
    fresh = rewrite(old, 30, 55, 1.01)
    st, ev = bars.merge_symbol("X", stored_of(old), fresh)
    st2, ev2 = bars.merge_symbol("X", st, fresh)
    assert ev2 is None and st2 == st


def test_next_day_appends_without_events():
    old = raw(PRICES)
    st, _ = bars.merge_symbol("X", stored_of(old), rewrite(old, 30, 55, 1.01))
    nxt = dict(rewrite(old, 30, 55, 1.01))
    nxt["2026-03-05"] = (101.0, 102.0, 100.0, 101.5, 900.0)
    st2, ev2 = bars.merge_symbol("X", st, nxt)
    assert ev2 is None and len(st2) == 61 and st2["2026-03-05"][1] == 1.0


def test_second_roll_stacks_on_the_first():
    old = raw(PRICES)
    st, _ = bars.merge_symbol("X", stored_of(old), rewrite(old, 30, 55, 1.01))
    # a later roll: the vendor now rewrites bars 40..59 by 1.02 (raw level of those bars as the vendor serves them)
    fresh2 = rewrite({d: b[0] for d, b in st.items()}, 40, 59, 1.02)
    fresh2 = {d: b for d, b in fresh2.items()}
    st2, ev2 = bars.merge_symbol("X", st, fresh2)
    assert ev2 is not None and ev2.factor == pytest.approx(1.02, abs=1e-3)
    assert st2[dates(60)[0]][1] == pytest.approx(1.01 * 1.02, rel=1e-3)        # oldest bar carries both
    assert st2[dates(60)[45]][1] == pytest.approx(1.0)                          # a rewritten bar keeps its own g


def test_a_single_changed_bar_is_a_correction_not_a_rebase():
    old = raw(PRICES)
    fresh = dict(old)
    d = dates(60)[20]
    fresh[d] = (150.0, 151.0, 149.0, 150.0, 1000.0)
    st, ev = bars.merge_symbol("X", stored_of(old), fresh)
    assert ev is None and st[d][0][3] == 150.0
    assert st[dates(60)[0]][1] == 1.0                                          # older bars untouched


def test_two_changed_bars_in_a_row_are_still_corrections():
    old = raw(PRICES)
    fresh = dict(old)
    for d in dates(60)[20:22]:
        fresh[d] = (150.0, 151.0, 149.0, 150.0, 1000.0)
    _, ev = bars.merge_symbol("X", stored_of(old), fresh)
    assert ev is None


def test_whole_history_rebase_in_pieces_resets_the_window_and_scales_older_bars():
    old = raw(PRICES)
    window = {d: b for d, b in old.items() if d >= dates(60)[10]}
    fresh = rewrite(window, 0, 20, 1.03)                               # two runs with different factors
    fresh = rewrite(fresh, 21, 40, 1.01)
    st, ev = bars.merge_symbol("X", stored_of(old), fresh)
    assert ev.kind == "whole-history"
    assert all(st[d][1] == 1.0 for d in dates(60)[10:])
    assert st[dates(60)[0]][1] == pytest.approx(1.03, abs=2e-3)


def test_rounding_noise_is_not_a_rewrite():
    old = raw(PRICES)
    # one tick (the vendor's 0.01) up or down on every bar: inside its own rounding, never a roll
    fresh = {d: (o, h, l, round(c + (0.01 if i % 2 else -0.01), 2), v) for i, (d, (o, h, l, c, v)) in enumerate(old.items())}
    assert bars.merge_symbol("X", stored_of(old), fresh)[1] is None


def test_a_few_ticks_on_a_low_priced_market_is_not_a_roll():
    cheap = [3.0 + (i % 5) * 0.01 for i in range(60)]
    old = raw(cheap)
    fresh = dict(old)
    for d in dates(60)[30:36]:                                          # six bars each +2 ticks (0.67 %) - revisions, not a roll
        o, h, l, c, v = old[d]
        fresh[d] = (o, h, l, round(c + 0.02, 2), v)
    assert bars.merge_symbol("X", stored_of(old), fresh)[1] is None


def test_a_drifting_ramp_is_not_one_constant_factor():
    old = raw(PRICES)
    fresh = dict(old)
    for k, d in enumerate(dates(60)[30:36]):                            # +0.4 % ... +1.4 %, drifting
        o, h, l, c, v = old[d]
        fresh[d] = (o, h, l, round(c * (1 + 0.004 + 0.002 * k), 2), v)
    assert bars.merge_symbol("X", stored_of(old), fresh)[1] is None


def test_a_roll_plus_an_unrelated_three_bar_correction_on_the_same_night_still_rebases():
    old = raw(PRICES)
    fresh = rewrite(old, 30, 55, 1.02)
    for d in dates(60)[5:8]:                                            # +0.7 % on three old bars
        o, h, l, c, v = old[d]
        fresh[d] = (o, h, l, round(c * 1.007, 2), v)
    st, ev = bars.merge_symbol("X", stored_of(old), fresh)
    assert ev is not None and ev.kind == "roll" and ev.factor == pytest.approx(1.02, abs=1e-3)
    c = closes(st)
    assert c[dates(60)[30]] / c[dates(60)[29]] == pytest.approx(PRICES[30] / PRICES[29], rel=5e-3)   # no step at the edge


def test_whole_history_rebase_after_an_earlier_roll_stays_continuous():
    old = raw(PRICES)
    st, _ = bars.merge_symbol("X", stored_of(old), rewrite(old, 30, 55, 1.02))       # earlier roll: older bars carry g = 1.02
    window = {d: b[0] for d, b in st.items() if d >= dates(60)[10]}
    fresh = rewrite(window, 0, 25, 1.05)                                              # vendor then re-bases the window in pieces
    fresh = rewrite(fresh, 26, 40, 1.03)
    st2, ev = bars.merge_symbol("X", st, fresh)
    assert ev.kind == "whole-history"
    c = closes(st2)
    ds = sorted(c)
    # the bars left behind (0..9) join the window's oldest bar without a step
    assert c[ds[10]] / c[ds[9]] == pytest.approx(PRICES[10] / PRICES[9], rel=1e-5)


def test_new_symbols_and_vanished_symbols():
    stored = {"A": stored_of(raw(PRICES))}
    merged, ev = bars.merge(stored, {"B": raw(PRICES)})
    assert set(merged) == {"A", "B"} and ev == [] and len(merged["A"]) == 60


def test_adjusted_applies_g_to_prices_not_volume():
    st = {"A": {"2026-01-01": ((100.0, 101.0, 99.0, 100.5, 7.0), 1.5)}}
    o, h, l, c, v = bars.adjusted(st)["A"]["2026-01-01"]
    assert (o, h, l, c, v) == (150.0, 151.5, 148.5, 150.75, 7.0)


def test_parquet_round_trip(tmp_path):
    st = {"A": stored_of(raw(PRICES[:5])), "B": stored_of(raw(PRICES[:3]))}
    st["A"][dates(5)[0]] = (st["A"][dates(5)[0]][0], 1.25)
    p = tmp_path / "b.parquet"
    p.write_bytes(bars.to_parquet_bytes(st))
    assert bars.from_parquet(p) == st
    assert bars.to_parquet_bytes(st) == bars.to_parquet_bytes(st)              # deterministic bytes (idempotent writes)
