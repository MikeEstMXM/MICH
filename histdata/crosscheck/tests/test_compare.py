import numpy as np
import pandas as pd

from mich_crosscheck import compare


def frame(rows, tiingo=False):
    """rows: (date, open, high, low, close, volume[, adj_close, div, split])"""
    cols = ["date", "open", "high", "low", "close", "volume"]
    if tiingo:
        cols += ["adj_close", "div_cash", "split_factor"]
        rows = [tuple(r) + (r[4], 0.0, 1.0)[len(r) - 6:] for r in rows]
    df = pd.DataFrame(rows, columns=cols)
    df["date"] = pd.to_datetime(df["date"])
    return df


def run(a_rows, t_rows, a_all_rows=None):
    a, t = frame(a_rows), frame(t_rows, tiingo=True)
    aa = frame(a_all_rows) if a_all_rows else a
    return compare.flag_causes(compare.add_metrics(compare.merge_days(a, aa, t)))


def test_flat_fill_definition():
    df = frame([("2020-01-02", 5, 6, 4, 5, 100), ("2020-01-03", 5, 5, 5, 5, 0), ("2020-01-06", 5, 5, 5, 5, 0),
                ("2020-01-07", 5, 5, 5, 5, 10)])
    assert list(compare.flat_fill_mask(df)) == [False, True, True, False]  # volume>0 is not a fill


def test_flat_fill_needs_previous_close_match():
    df = frame([("2020-01-02", 5, 6, 4, 5.5, 100), ("2020-01-03", 5, 5, 5, 5, 0)])
    assert not compare.flat_fill_mask(df).any()  # O=H=L=C but != prev close


def test_longest_run():
    assert compare.longest_run(pd.Series([False, True, True, False, True])) == 2
    assert compare.longest_run(pd.Series([], dtype=bool)) == 0


def test_missing_sessions_only_inside_own_range():
    ses = pd.DatetimeIndex(pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"]))
    df = frame([("2020-01-03", 1, 1, 1, 1, 1), ("2020-01-07", 1, 1, 1, 1, 1)])
    assert [str(x)[:10] for x in compare.missing_sessions(df, ses)] == ["2020-01-06"]  # 01-02 and 01-08 are outside


def test_agreement_has_no_cause():
    rows = [("2020-01-02", 10, 11, 9, 10.0, 100), ("2020-01-03", 10, 11, 9, 10.2, 120)]
    d = run(rows, rows)
    assert (d.cause == "").all() and d.close_rel_diff.abs().max() == 0


def test_close_within_tolerance_is_not_a_disagreement():
    a = [("2020-01-02", 10, 11, 9, 10.04, 100)]
    t = [("2020-01-02", 10, 11, 9, 10.00, 100)]
    assert run(a, t).cause.iloc[0] == ""  # 0.4% < 0.5%


def test_closing_print_difference_when_ohl_agree():
    a = [("2020-01-02", 10, 11, 9, 10.9, 100)]
    t = [("2020-01-02", 10, 11, 9, 10.0, 100)]
    assert run(a, t).cause.iloc[0] == "closing print differs (open/high/low agree)"


def test_unexplained_when_ohl_also_differ():
    a = [("2020-01-02", 10, 12, 9, 11.0, 100)]
    t = [("2020-01-02", 10, 11, 9, 10.0, 100)]
    assert run(a, t).cause.iloc[0] == "unexplained raw close difference"


def test_sub_five_dollar_rounding():
    a = [("2020-01-02", 0.10, 0.12, 0.09, 0.1060, 100)]
    t = [("2020-01-02", 0.11, 0.13, 0.08, 0.1100, 100)]
    assert run(a, t).cause.iloc[0] == "sub-$5 price differs by under half a cent (one source rounds to cents)"


def test_cent_rounding_wins_over_closing_print_when_ohl_also_agree():
    a = [("2020-01-02", 0.80, 0.82, 0.79, 0.8151, 100)]
    t = [("2020-01-02", 0.80, 0.82, 0.79, 0.8200, 100)]
    assert run(a, t).cause.iloc[0] == "sub-$5 price differs by under half a cent (one source rounds to cents)"


def test_split_day_difference_labelled_split():
    a = [("2020-01-02", 100, 101, 99, 100, 10)]
    t_df = frame([("2020-01-02", 100, 101, 99, 50, 10)], tiingo=True)
    t_df["split_factor"] = 2.0
    d = compare.flag_causes(compare.add_metrics(compare.merge_days(frame(a), frame(a), t_df)))
    assert d.cause.iloc[0].startswith("split handling")


def test_edge_days_split_by_position_and_flat_fill():
    a = [("2020-01-02", 1, 1, 1, 1, 5), ("2020-01-03", 1, 1, 1, 1, 5), ("2020-01-06", 1, 1, 1, 1, 0),
         ("2020-01-07", 1, 1, 1, 1, 0)]
    t = [("2019-12-31", 1, 1, 1, 1, 5), ("2020-01-02", 1, 1, 1, 1, 5), ("2020-01-03", 1, 1, 1, 1, 5)]
    d = run(a, t).set_index("date").cause
    assert d["2019-12-31"] == "Tiingo-only, before Alpaca's first bar"
    assert d["2020-01-06"] == "Alpaca-only, after Tiingo's last bar (flat-fill, no trades)"
    assert d["2020-01-02"] == ""


def test_gap_inside_other_sources_range():
    a = [("2020-01-02", 1, 1, 1, 1, 5), ("2020-01-03", 1, 1, 1, 1, 5), ("2020-01-06", 1, 1, 1, 1, 5)]
    t = [("2020-01-02", 1, 1, 1, 1, 5), ("2020-01-06", 1, 1, 1, 1, 5)]
    d = run(a, t).set_index("date").cause
    assert d["2020-01-03"] == "gap in Tiingo (session inside its range)"


def test_source_with_no_bars():
    a = [("2020-01-02", 1, 1, 1, 1, 5)]
    d = compare.flag_causes(compare.add_metrics(compare.merge_days(frame(a), frame(a), frame([], tiingo=True))))
    assert d.cause.iloc[0] == "Alpaca-only: Tiingo has no bars"


def test_adjusted_ratio_of_ratios_normalises_base_date():
    # both adjust the earlier day for a 2:1 split (factor 0.5) but Alpaca's "all" and Tiingo's adj base differ in scale:
    a_raw = [("2020-01-02", 100, 100, 100, 100, 1), ("2020-01-03", 50, 50, 50, 50, 1)]
    a_all = [("2020-01-02", 50, 50, 50, 50, 1), ("2020-01-03", 50, 50, 50, 50, 1)]
    t_df = frame([("2020-01-02", 100, 100, 100, 100, 1), ("2020-01-03", 50, 50, 50, 50, 1)], tiingo=True)
    t_df["adj_close"] = [50.0, 50.0]
    d = compare.add_metrics(compare.merge_days(frame(a_raw), frame(a_all), t_df))
    assert np.allclose(d.adj_ratio, 1.0)
    # now Tiingo forgets to adjust: ratio of ratios exposes it
    t_df["adj_close"] = [100.0, 50.0]
    d = compare.add_metrics(compare.merge_days(frame(a_raw), frame(a_all), t_df))
    assert abs(d.adj_ratio.iloc[0] - 0.5) < 1e-9 and d.adj_ratio.iloc[-1] == 1.0


def test_adjusted_difference_is_labelled_but_cause_not_claimed():
    a_raw = [("2020-01-02", 10, 10, 10, 10, 1), ("2020-01-03", 10, 10, 10, 10, 1)]
    a_all = [("2020-01-02", 9, 9, 9, 9, 1), ("2020-01-03", 10, 10, 10, 10, 1)]
    t_df = frame(a_raw, tiingo=True)
    t_df["adj_close"] = [9.5, 10.0]
    t_df["div_cash"] = [0.0, 0.5]
    d = compare.flag_causes(compare.add_metrics(compare.merge_days(frame(a_raw), frame(a_all), t_df)))
    assert d.cause.iloc[0] == "adjusted close differs, raw agrees (adjustment factor; cause not determined)"
    assert d.cause.iloc[1] == ""


def test_volume_ratio_ignores_zero_volume_days():
    a = [("2020-01-02", 1, 1, 1, 1, 110), ("2020-01-03", 1, 1, 1, 1, 0)]
    t = [("2020-01-02", 1, 1, 1, 1, 100), ("2020-01-03", 1, 1, 1, 1, 0)]
    d = run(a, t)
    assert d.volume_ratio.iloc[0] == 1.1 and np.isnan(d.volume_ratio.iloc[1])


def test_delist_cutoff_flat_tail_and_after_bars():
    df = frame([("2020-01-02", 5, 6, 4, 5, 100), ("2020-01-03", 5, 5, 5, 5, 0), ("2020-01-06", 5, 5, 5, 5, 0),
                ("2020-06-01", 9, 9, 9, 9, 50)])
    c = compare.delist_cutoff(df, "2020-01-10")
    assert str(c["last_traded"])[:10] == "2020-01-02"
    assert c["flat_after_trade"] == 2 and c["traded_after"] == 1 and abs(c["first_after_ratio"] - 1.8) < 1e-9


def test_delist_cutoff_without_date_or_bars():
    assert compare.delist_cutoff(frame([("2020-01-02", 1, 1, 1, 1, 1)]), pd.NaT)["traded_after"] == 0
    assert pd.isna(compare.delist_cutoff(frame([]), "2020-01-01")["last_traded"])


def test_summary_and_flags_end_to_end():
    ses = pd.DatetimeIndex(pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06"]))
    a = frame([("2020-01-02", 1, 1, 1, 1, 10), ("2020-01-03", 1, 1, 1, 1, 10)])
    t = frame([("2020-01-02", 1, 1, 1, 1, 10), ("2020-01-03", 1, 1, 1, 1, 10), ("2020-01-06", 1, 1, 1, 1, 5)],
              tiingo=True)
    d = compare.flag_causes(compare.add_metrics(compare.merge_days(a, a, t)))
    row = compare.summarise_symbol(d, ses, a, t)
    assert row["days_compared"] == 2 and row["only_tiingo_days"] == 1 and row["gap_in_alpaca_days"] == 0
    assert row["close_within_0p5pct"] == 1.0 and row["volume_ratio_median"] == 1.0
    row.update(alpaca_traded_after_delist=0, tiingo_traded_after_delist=3)
    flags = compare.symbol_flags(row, {"kind": "merger"})
    assert "Tiingo trades after delist_date: 3 bars" in flags
    assert not any("NO OVERLAP" in f for f in flags)


def test_no_overlap_is_flagged():
    ses = pd.DatetimeIndex(pd.to_datetime(["2020-01-02", "2020-02-03"]))
    a = frame([("2020-01-02", 1, 1, 1, 1, 10)])
    t = frame([("2020-02-03", 1, 1, 1, 1, 10)], tiingo=True)
    d = compare.flag_causes(compare.add_metrics(compare.merge_days(a, a, t)))
    row = compare.summarise_symbol(d, ses, a, t)
    row.update(alpaca_traded_after_delist=0, tiingo_traded_after_delist=0)
    assert row["days_compared"] == 0 and np.isnan(row["close_within_0p5pct"])
    assert any("NO OVERLAP" in f for f in compare.symbol_flags(row, {"kind": "bankruptcy"}))


def test_flat_fill_label_requires_the_other_source_to_have_trades():
    # Alpaca flat bar (vol 0, carried price) vs Tiingo bar with a few shares: the other source saw trades
    a = [("2020-01-02", 1.5, 1.6, 1.4, 1.5, 100), ("2020-01-03", 1.5, 1.5, 1.5, 1.5, 0)]
    t = [("2020-01-02", 1.5, 1.6, 1.4, 1.5, 100), ("2020-01-03", 1.4, 1.4, 1.2, 1.3, 12)]
    assert run(a, t).cause.iloc[1] == "flat-filled bar in Alpaca (other source saw trades)"
    # both zero volume (e.g. different securities under one ticker): do not claim the other saw trades
    t = [("2020-01-02", 1.5, 1.6, 1.4, 1.5, 100), ("2020-01-03", 2.0, 2.0, 2.0, 2.0, 0)]
    assert run(a, t).cause.iloc[1] == "flat-filled bar in Alpaca, other source has zero volume too (different price)"


def _row(**kw):
    base = dict(alpaca_first=pd.Timestamp("2020-01-02"), alpaca_last=pd.Timestamp("2020-06-01"),
                tiingo_first=pd.Timestamp("2020-01-02"), tiingo_last=pd.Timestamp("2020-06-01"), alpaca_bars=100,
                tiingo_bars=100, days_compared=100, alpaca_longest_flat_run=0, tiingo_longest_flat_run=0,
                alpaca_traded_after_delist=0, tiingo_traded_after_delist=0)
    base.update(kw)
    return base


def test_symbol_flags_each_kind():
    assert compare.symbol_flags(_row(), {"kind": "merger"}) == []
    assert compare.symbol_flags(_row(alpaca_bars=0), {"kind": "merger"}) == ["no Alpaca bars"]
    assert compare.symbol_flags(_row(tiingo_bars=0), {"kind": "merger"}) == ["no Tiingo bars"]
    f = compare.symbol_flags(_row(tiingo_last=pd.Timestamp("2026-01-01"), alpaca_first=pd.Timestamp("2022-01-02")),
                             {"kind": "otc_noncompliance"})
    assert any(x.startswith("last bar Alpaca") for x in f) and any(x.startswith("first bar Alpaca") for x in f)
    assert "Alpaca flat-fill run of 9 bars" in compare.symbol_flags(_row(alpaca_longest_flat_run=9), {"kind": "merger"})
    assert compare.symbol_flags(_row(alpaca_longest_flat_run=4), {"kind": "merger"}) == []  # short runs are not flagged
    assert "Tiingo trades after delist_date: 7 bars" in compare.symbol_flags(
        _row(tiingo_traded_after_delist=7), {"kind": "otc_noncompliance"})
    assert compare.symbol_flags(_row(tiingo_traded_after_delist=7), {"kind": "large_cap"}) == []
