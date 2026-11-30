from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mich_report import config, coverage, crosscheck, delisting, gaps, limits, reuse
from mich_report.barfacts import compute_facts
from mich_report.load import Bars, load_bars, load_calendar, load_manifest, load_universe, to_dates, to_epoch_days

from conftest import SESSIONS, _bars, _sess


def day(s: str) -> int:
    return int(to_epoch_days(pd.Series([s]))[0])


def build(world):
    cal = load_calendar()
    sessions = to_epoch_days(cal["date"])
    b = load_bars("raw")
    f = compute_facts(b, sessions)
    rows = coverage.attach_bars(load_universe(), b, f, load_manifest())
    return b, f, rows, sessions


# ---------------------------------------------------------------- bar facts (pure, tiny frames)
def _frame(symbol, sessions, **kw):
    r = _bars(symbol, sessions, **kw)
    return pd.DataFrame(r, columns=["symbol", "date", "open", "high", "low", "close", "volume", "trade_count", "vwap"])


def test_gap_runs_use_the_calendar_so_holidays_are_not_gaps():
    # 2016-01-18 is a holiday in the test calendar: a bar either side of it is NOT a gap
    s = _sess("2016-01-14", "2016-01-21")
    f = compute_facts(Bars.from_frame(_frame("X", s)), to_epoch_days(pd.Series(SESSIONS)))
    assert f.per_symbol.missing_sessions.iloc[0] == 0 and f.gap_runs.empty
    # drop two real sessions and the run is 2 long, dated correctly
    s2 = [d for d in s if d.strftime("%m-%d") not in ("01-20", "01-21")] + [pd.Timestamp("2016-01-22")]
    f2 = compute_facts(Bars.from_frame(_frame("X", s2)), to_epoch_days(pd.Series(SESSIONS)))
    assert list(f2.gap_runs["sessions"]) == [2]
    assert f2.gap_runs.first_missing_day.iloc[0] == day("2016-01-20") and f2.gap_runs.last_missing_day.iloc[0] == day("2016-01-21")
    assert f2.per_symbol.missing_sessions.iloc[0] == 2


def test_flat_bar_needs_zero_volume_and_equal_ohlc_and_previous_close():
    s = _sess("2016-02-01", "2016-02-12")
    df = _frame("X", s, flat_from="2016-02-05")
    f = compute_facts(Bars.from_frame(df), to_epoch_days(pd.Series(SESSIONS)))
    ps = f.per_symbol.iloc[0]
    n_flat = len([d for d in s if d >= pd.Timestamp("2016-02-05")])
    assert ps.flat_rows == n_flat and ps.zero_volume_rows == n_flat
    assert ps.last_traded_day == day("2016-02-04") and ps.rows_after_last_trade == n_flat and ps.flat_after_last_trade == n_flat
    # a zero-volume bar whose price moved is zero-volume but not flat
    df2 = df.copy()
    df2.loc[df2.index[-1], ["open", "high", "low", "close"]] = 99.0
    ps2 = compute_facts(Bars.from_frame(df2), to_epoch_days(pd.Series(SESSIONS))).per_symbol.iloc[0]
    assert ps2.zero_volume_rows == n_flat and ps2.flat_rows == n_flat - 1
    # a first bar is never flat even with zero volume
    one = _frame("Y", s[:1]).assign(volume=0)
    assert compute_facts(Bars.from_frame(one), to_epoch_days(pd.Series(SESSIONS))).per_symbol.flat_rows.iloc[0] == 0


def test_bridge_is_a_flat_run_of_5_then_a_10x_jump():
    s = _sess("2016-03-01", "2016-03-31")
    closes = [10.0] * 10 + [10.0] * 8 + [300.0] * (len(s) - 18)
    df = _frame("X", s, closes=closes, flat_from=None)
    # make bars 10..17 flat zero-volume at 10.0, then 300 trades
    df.loc[10:17, ["open", "high", "low", "close"]] = 10.0
    df.loc[10:17, "volume"] = 0
    f = compute_facts(Bars.from_frame(df), to_epoch_days(pd.Series(SESSIONS)))
    assert f.per_symbol.bridge_jumps.iloc[0] == 1
    run = f.flat_runs.iloc[0]
    assert run.length == 8 and bool(run.bridge) and not bool(run.is_tail)


def test_bar_outside_calendar_is_refused():
    df = _frame("X", _sess("2016-01-04", "2016-01-08"))
    df.loc[0, "date"] = pd.Timestamp("2016-01-09").date()  # a Saturday
    with pytest.raises(ValueError):
        compute_facts(Bars.from_frame(df), to_epoch_days(pd.Series(SESSIONS)))


def test_count_in_window_is_per_symbol_and_inclusive():
    df = pd.concat([_frame("A", _sess("2016-01-04", "2016-01-15")), _frame("B", _sess("2016-01-04", "2016-01-08"))])
    b = Bars.from_frame(df)
    code = np.array([0, 1, -1])
    lo = np.array([day("2016-01-06")] * 3, dtype=float)
    hi = np.array([day("2016-01-08"), np.nan, np.nan], dtype=float)
    out = coverage.count_in_window(b, code, lo, hi)
    assert list(out) == [3, 3, 0]   # A: 6,7,8 Jan; B: 6,7,8 Jan (open end); unknown symbol: 0
    assert list(coverage.count_in_window(b, np.array([0]), np.array([np.nan]), np.array([np.nan]))) == [len(_sess("2016-01-04", "2016-01-15"))]


# ---------------------------------------------------------------- coverage on the synthetic world
def test_row_outcomes_and_headline_shares(world):
    b, f, rows, _ = build(world)
    out = rows.set_index("security_id")["outcome"]
    assert out["UNRESOLVED:7:2015"] == "no_symbol"
    assert out["ZXYZ:9:2010"] == "not_pulled"
    assert out["GGG:8:2010"] == "pulled_no_bars" and out["DEAD:13:2010"] == "pulled_no_bars"
    assert rows["outcome"].value_counts().to_dict() == {"has_bars": 9, "pulled_no_bars": 2, "no_symbol": 1, "not_pulled": 1}
    g = coverage.by_group(rows).set_index("group")
    assert g.loc["all_rows", "rows"] == 13 and g.loc["all_rows", "rows_with_bars"] == 9
    assert g.loc["active", "rows"] == 7  # AAA DDD EEE GGG ZXYZ NEWX HHH


def test_reused_ticker_old_row_has_bars_but_none_inside_its_own_dates(world):
    _, _, rows, _ = build(world)
    old = rows.set_index("security_id").loc["EEE:5:2005"]
    new = rows.set_index("security_id").loc["EEE:6:2016"]
    assert old["has_bars"] and not old["has_traded_bars_in_window"] and old["traded_bars_in_window"] == 0
    assert new["has_traded_bars_in_window"] and new["traded_bars_in_window"] == len(SESSIONS)
    assert old["symbol_rows_in_universe"] == 2


def test_by_delist_year_marks_pre_2016_as_outside_window(world):
    _, _, rows, _ = build(world)
    t = coverage.by_delist_year(rows).set_index("delist_year")
    assert bool(t.loc["2015", "outside_alpaca_window"]) and t.loc["2015", "rows_with_bars"] == 1   # EEE old: symbol has (foreign) bars
    assert t.loc["2015", "rows_with_traded_bars_in_window"] == 0
    assert not bool(t.loc["2016", "outside_alpaca_window"]) and t.loc["2016", "rows"] == 3  # BBB CCC DEAD
    w = coverage.by_window(rows)
    assert w[(w.window.str.startswith("outside")) & (w.kind == "terminal")].rows.iloc[0] == 2  # EEE old, UNRESOLVED


# ---------------------------------------------------------------- gaps
def test_gap_distribution_splits_short_holes_from_dormant_runs(world):
    b, f, rows, sessions = build(world)
    d = gaps.distribution(f.per_symbol, f.gap_runs)
    assert d["symbols_with_bars"] == 9 and d["symbols_with_gaps"] == 2 and d["symbols_zero_gaps"] == 7
    assert d["short_runs"] == 1 and d["short_sessions"] == 3 and d["dormant_runs"] == 1
    assert d["dormant_sessions"] == len(_sess("2016-01-16", "2016-06-30"))
    assert d["missing_sessions_total"] == d["short_sessions"] + d["dormant_sessions"]
    c = gaps.clustering(f.gap_runs, f.per_symbol, sessions, rows)
    assert c["max_symbols_missing_one_session"] == 1


# ---------------------------------------------------------------- delisting timing
def test_last_bar_vs_delist_date_and_flat_tail(world):
    b, f, rows, _ = build(world)
    pop = delisting.exact_population(rows, b).set_index("symbol")
    assert set(pop.index) == {"BBB", "CCC"}                       # DEAD has no bars, EEE old is pre-2016
    assert pop.loc["BBB", "delta_last_traded"] == -1 and pop.loc["BBB", "bucket_last_traded"] == "ended 1-30 d before"
    assert pop.loc["CCC", "delta_last_traded"] == day("2016-02-10") - day("2016-03-24")
    assert pop.loc["CCC", "bucket_last_traded"] == "ended >30 d before"
    assert pop.loc["CCC", "delta_last_bar"] == day("2016-04-29") - day("2016-03-24")
    n_after = len(_sess("2016-03-25", "2016-04-29"))
    assert pop.loc["CCC", "flat_bars_after_delist"] == n_after and pop.loc["CCC", "bars_after_delist"] == n_after
    assert bool(pop.loc["BBB", "clean"]) and bool(pop.loc["CCC", "clean"])
    cont = delisting.continuing(pop.reset_index())
    assert list(cont.symbol) == ["CCC"] and cont.kind.iloc[0].startswith("flat or zero-volume")
    ts = delisting.tail_summary(rows, pop.reset_index(), f.flat_runs, int(f.per_symbol.last_day.max()))
    assert ts["terminal_2016plus_exact_all"]["with_flat_tail"] == 1
    assert ts["terminal_2016plus_exact_all"]["max_flat_tail"] == len(_sess("2016-02-11", "2016-04-29"))
    assert ts["tails_running_to_end_of_data"] == 0 and ts["tails_ended_earlier"] == 1


def test_bucketise_edges():
    s = pd.Series([-31, -30, -1, 0, 1, 30, 31])
    assert list(delisting.bucketise(s)) == ["ended >30 d before", "ended 1-30 d before", "ended 1-30 d before", "on the date", "ended 1-30 d after", "ended 1-30 d after", "ended >30 d after"]


# ---------------------------------------------------------------- reuse and rename
def test_rename_pair_with_identical_history_is_flagged(world):
    b, f, rows, _ = build(world)
    out, t = reuse.rename_pairs(rows, b, f)
    assert out["pairs"] == 1
    r = t.iloc[0]
    assert r.pair_class.startswith("both tickers return the same history")
    assert r.overlap_days == len(_sess("2016-01-04", "2016-06-30")) == r.overlap_identical_close


def test_rename_pair_with_different_prices_is_not_called_identical(world):
    b, f, rows, _ = build(world)
    rows = rows.copy()
    b2 = Bars(names=b.names, sym=b.sym, day=b.day, o=b.o, h=b.h, l=b.l, c=b.c.copy(), v=b.v)
    code = list(b.names).index("OLDX")
    s, e = f.start[code], f.end[code]
    b2.c[s:e] = b2.c[s:e] * 1.5
    _, t = reuse.rename_pairs(rows, b2, f)
    assert t.iloc[0].pair_class == "both return bars on the same dates, different prices (under 1% identical)"


def test_reuse_counts_and_asof_effect(world):
    b, f, rows, _ = build(world)
    eras = pd.read_parquet(config.data_dir() / "bars" / "reuse_eras.parquet")
    a = reuse.affected_rows(rows, eras)
    assert a["reuse_rows_by_cik"] == 2 and a["rename_old_rows"] == 1 and a["rename_new_rows"] == 1
    out, e = reuse.era_contamination(rows, eras, reuse.load_asof_traded("raw"))
    assert out["reuse_rows_end_before_2016"] == 1 and out["pre2016_rows_symbol_has_bars"] == 1
    assert out["reuse_rows_2016plus"] == 1 and out["plain_2016plus_with_foreign_bars"] == 0 and out["plain_2016plus_clean"] == 1
    assert out["asof_pulled_rows"] == 1 and out["asof_clean_after"] == 1 and out["asof_skipped_rows"] == 1


# ---------------------------------------------------------------- cross-check, limits
def test_crosscheck_summary_is_recomputed_from_the_day_file(world):
    sym, days = crosscheck.load()
    out, table, causes = crosscheck.summarise(sym, days)
    assert out["sessions_both_sources"] == 7
    assert out["raw_close_within_0p5pct"] == pytest.approx(6 / 7)
    assert out["large_cap_sessions"] == 4 and out["large_cap_misses"] == 1
    assert out["no_overlap_symbols"] == ["PTRA"] and out["tiingo_after_delist_bars"] == {"BBB": 2}
    assert "closing print differs" in set(causes.cause)


def test_limits_counts(world):
    b, f, rows, _ = build(world)
    u = limits.unpullable(rows)
    assert u["rows_without_symbol"] == 1 and u["terminal_rows"] == 5 and u["terminal_rows_with_symbol"] == 4
    assert u["terminal_rows_dated_before_window"] == 2 and u["terminal_rows_dated_before_window_with_symbol"] == 1
    assert u["rows_with_symbol_not_pulled_invalid_or_test"] == 1
    rec, ex = limits.universe_recall(load_manifest(), f.per_symbol)
    assert rec["alpaca_nasdaq_symbols"] == 11 and rec["not_in_universe"] == 0 and rec["alpaca_only_symbols_with_bars"] == 1
    adj = limits.adjusted_checks()
    assert adj["nonpositive_price_rows"] == 0 and adj["letters_with_key_mismatch"] == 0 and adj["rows_all"] == len(load_bars("all"))


# ---------------------------------------------------------------- review follow-ups
def test_outside_window_counts_add_up_and_an_inverted_window_counts_nothing(world):
    b, f, rows, _ = build(world)
    r = rows[rows["has_bars"]]
    total = r["traded_bars_before_window"] + r["traded_bars_in_window"] + r["traded_bars_after_window"]
    assert (total == r["symbol_traded_bars"]).all()
    old = rows.set_index("security_id").loc["EEE:5:2005"]
    assert old["traded_bars_after_window"] == old["symbol_traded_bars"] > 0 and old["traded_bars_in_window"] == 0
    df = _frame("A", _sess("2016-01-04", "2016-01-15"))
    out = coverage.count_in_window(Bars.from_frame(df), np.array([0]), np.array([day("2016-01-12")], dtype=float), np.array([day("2016-01-06")], dtype=float))
    assert list(out) == [0]


def test_rename_pair_with_partly_identical_closes_gets_its_own_class(world):
    b, f, rows, _ = build(world)
    b2 = Bars(names=b.names, sym=b.sym, day=b.day, o=b.o, h=b.h, l=b.l, c=b.c.copy(), v=b.v)
    code = list(b.names).index("OLDX")
    s, e = f.start[code], f.end[code]
    half = s + (e - s) // 2
    b2.c[half:e] = b2.c[half:e] * 1.5
    out, t = reuse.rename_pairs(rows, b2, f)
    assert t.iloc[0].pair_class == "both return bars on the same dates, closes identical on 1-99% of them"
    assert out["identical_pairs_ge_60_shared_days"] == 0


def test_continuing_guess_splits_traded_from_flat_first(world):
    b, f, rows, _ = build(world)
    pop = delisting.exact_population(rows, b)
    pop = pop[pop.symbol == "CCC"].copy()
    pop["delist_reason"] = "voluntary"   # a flat-only row must not be called a move to another exchange
    c = delisting.continuing(pop)
    assert c.why_guess.iloc[0].startswith("dead ticker forward-filled")


def test_era_contamination_separates_after_end_from_before_start(world):
    b, f, rows, _ = build(world)
    eras = pd.read_parquet(config.data_dir() / "bars" / "reuse_eras.parquet")
    out, e = reuse.era_contamination(rows, eras, reuse.load_asof_traded("raw"))
    assert out["plain_2016plus_after_end"] == 0 and out["plain_2016plus_only_before_start"] == 0
    assert set(out["sensitivity_foreign_rows"]) == {"lower_slack_60d", "lower_slack_365d", "no_lower_bound_after_end_only"}
    assert out["asof_rows_missing_from_asof_data"] == 0


def test_list_date_lateness_flags_a_first_bar_far_before_the_list_date(world):
    _, _, rows, _ = build(world)
    ll = coverage.list_date_lateness(rows)
    assert ll["first_bar_over_60d_before_list_date"] == 1   # NEWX: list date 2016-06-30, first bar 2016-01-04
