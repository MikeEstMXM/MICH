"""The definitions, one by one: moves, trend edges, quality flags, percentile, positioning, summary line."""
import pytest

from mich_futures import compute


# ---- moves
def test_moves_are_close_against_1_5_21_sessions_earlier():
    closes = [100.0 + i for i in range(30)]               # 100 .. 129
    m = compute.moves(closes)
    assert m["d1"] == pytest.approx((129 / 128 - 1) * 100, abs=1e-3)
    assert m["d5"] == pytest.approx((129 / 124 - 1) * 100, abs=1e-3)
    assert m["d21"] == pytest.approx((129 / 108 - 1) * 100, abs=1e-3)


def test_moves_need_enough_bars():
    assert compute.moves([1.0, 2.0]) == {"d1": 100.0, "d5": None, "d21": None}
    assert compute.moves([5.0]) == {"d1": None, "d5": None, "d21": None}


# ---- trend
def _series(n, last, ma20_target, ma50_target):
    """n closes ending at `last` whose 20-day and 50-day averages are exactly the targets (built by solving two blocks)."""
    # last 20 bars: 19 at a, then `last`; previous 30 bars at b
    a = (ma20_target * 20 - last) / 19
    b = (ma50_target * 50 - ma20_target * 20) / 30
    return [b] * (n - 20) + [a] * 19 + [last]


def test_trend_up_down_flat():
    assert compute.trend(_series(60, 110, 105, 100)) == "up"
    assert compute.trend(_series(60, 90, 95, 100)) == "down"
    assert compute.trend(_series(60, 100, 105, 100)) == "flat"      # close below the 20-day, 20-day above the 50-day


def test_trend_edges_are_strict():
    up = _series(60, 105, 105, 100)                                   # close == 20-day average
    assert compute.sma(up, 20) == pytest.approx(105) and compute.trend(up) == "flat"
    up2 = _series(60, 110, 100, 100)                                  # 20-day == 50-day
    assert compute.trend(up2) == "flat"
    dn = _series(60, 95, 95, 100)                                     # close == 20-day average, below the 50-day
    assert compute.trend(dn) == "flat"
    assert compute.trend([1.0] * 60) == "flat"                         # nothing moves


def test_trend_needs_50_bars():
    assert compute.trend([float(i) for i in range(49)]) is None
    assert compute.trend([float(i) for i in range(50)]) == "up"        # 50 bars is enough


# ---- quality: a stale price must not read as a calm "flat"
def test_quality_trailing_run_is_stale():
    closes = [1.0, 2.0, 3.0, 4.0, 4.0, 4.0, 4.0]                       # three unchanged steps at the end
    q = compute.quality(closes, [1000] * 7, "2026-12-22", "2026-12-22")
    assert q["unchanged_run"] == 3 and q["stale"] and q["repeats"]


def test_quality_two_in_a_row_is_not_stale():
    q = compute.quality([1.0, 2.0, 2.0, 2.0], [1000] * 4, "2026-12-22", "2026-12-22")
    assert q["unchanged_run"] == 2 and not q["stale"]


def test_quality_repeats_with_real_volume_is_not_stale():
    closes = [95.0 if i % 3 else 95.01 for i in range(60)]             # rate-like: many repeats, ends on a change
    closes[-1] = 95.02
    q = compute.quality(closes, [50000] * 60, "2026-12-22", "2026-12-22")
    assert q["repeats"] and not q["stale"] and not q["no_volume"]


def test_quality_repeats_without_volume_is_stale():
    closes = [92.2 if i % 3 else 92.4 for i in range(60)]
    closes[-1] = 92.5
    q = compute.quality(closes, [0] * 60, "2026-12-22", "2026-12-22")
    assert q["stale"] and q["no_volume"]


def test_quality_ended():
    assert compute.quality([1.0, 2.0], [1, 1], "2026-02-06", "2026-12-22")["ended"]
    assert not compute.quality([1.0, 2.0], [1, 1], "2026-12-18", "2026-12-22")["ended"]


# ---- percentile and positioning
def test_percentile_rank_mid_rank():
    vals = [1.0, 2.0, 3.0, 4.0]
    assert compute.percentile_rank(vals, 4.0) == 87.5                  # 3 below + half of itself, of 4
    assert compute.percentile_rank(vals, 1.0) == 12.5
    assert compute.percentile_rank([5.0] * 10, 5.0) == 50.0            # all equal -> middle


def _reports(nets, oi=1000.0):
    return [{"date": f"2026-01-{i + 1:02d}", "oi": oi, "long": max(n, 0) * 10 + 500, "short": max(-n, 0) * 10 + 500}
            for i, n in enumerate(nets)]                               # net% = n


def test_positioning_side_change_percentile():
    nets = list(range(-50, 106))                                       # 156 reports (net % -50 .. 105), latest is the highest
    p = compute.positioning(_reports(nets), 156)
    assert p["side"] == "long" and p["net_pct"] == 105.0
    assert p["percentile"] == pytest.approx((155 + 0.5) / 156 * 100, abs=0.05)
    assert p["change_pts"] == 1.0                                      # 105 - 104
    assert p["reports"] == 156 and p["report_date"] == "2026-01-156"


def test_positioning_net_is_long_minus_short_over_open_interest():
    r = [{"date": "2026-01-01", "oi": 200.0, "long": 150.0, "short": 50.0}, {"date": "2026-01-08", "oi": 400.0, "long": 100.0, "short": 300.0}]
    p = compute.positioning(r, 156)
    assert p["net_pct"] == -50.0 and p["side"] == "short" and p["change_pts"] == -100.0
    assert p["percentile"] is None and p["reports"] == 2             # fewer than 156 reports: no percentile, still the rest


def test_positioning_window_is_the_latest_156():
    nets = [1000] * 50 + [0] * 155 + [10]                              # old extreme values fall outside the window
    p = compute.positioning(_reports(nets), 156)
    assert p["reports"] == 156 and p["percentile"] == pytest.approx((155 + 0.5) / 156 * 100, abs=0.05)


def test_positioning_skips_zero_open_interest_and_empty():
    assert compute.positioning([], 156) is None
    assert compute.positioning([{"date": "2026-01-01", "oi": 0.0, "long": 0.0, "short": 0.0}], 156) is None


def test_positioning_flat_side():
    p = compute.positioning([{"date": "2026-01-01", "oi": 10.0, "long": 5.0, "short": 5.0}], 156)
    assert p["side"] == "flat" and p["net_pct"] == 0 and p["change_pts"] is None


# ---- summary line
def T(**kw):
    base = dict.fromkeys(["ES", "NQ", "YM", "RTY", "HG", "ZN", "US", "GC", "DX", "VX"], "flat")
    base.update(kw)
    return base


def test_summary_risk_on_and_safety_formulas():
    s = compute.summary(T(ES="up", NQ="up", YM="up", RTY="up", HG="up", ZN="down", US="down", GC="down", DX="down"))
    assert (s["risk"], s["safety"], s["lean"], s["state"]) == (1.0, -1.0, 2.0, "risk")
    assert s["text"] == "Leaning to risk"
    s = compute.summary(T(ZN="up", US="up", GC="up", DX="up", ES="down", NQ="down", YM="down", RTY="down", HG="down"))
    assert (s["risk"], s["safety"], s["lean"], s["state"]) == (-1.0, 1.0, -2.0, "safety")


def test_summary_stock_mean_and_copper_weigh_half_each():
    s = compute.summary(T(ES="up", NQ="up", YM="flat", RTY="flat"))           # stocks mean 0.5, copper 0 -> risk 0.25
    assert s["risk"] == 0.25 and s["safety"] == 0.0 and s["state"] == "mixed"


def test_summary_thresholds_are_inclusive():
    s = compute.summary(T(ES="up", NQ="up", YM="up", RTY="up", HG="flat"))   # risk 0.5, safety 0 -> lean 0.5
    assert s["lean"] == 0.5 and s["state"] == "risk"
    s = compute.summary(T(ZN="up", US="flat", GC="up", DX="flat"))           # safety (0.5+1+0)/3 -> lean -0.5
    assert s["lean"] == -0.5 and s["state"] == "safety"
    s = compute.summary(T(ES="up", NQ="up", YM="up", RTY="flat", HG="flat"))  # risk 0.375 -> mixed
    assert s["state"] == "mixed"


def test_summary_vix_is_shown_not_counted():
    a = compute.summary(T(VX="up"))
    b = compute.summary(T(VX="down"))
    assert a["lean"] == b["lean"] and a["vix_trend"] == "up" and "VX" not in a["inputs"]


def test_summary_unavailable_when_an_input_has_no_trend():
    s = compute.summary(T(HG=None, GC=None))
    assert s["state"] == "unavailable" and s["missing"] == ["HG", "GC"] and s["lean"] is None
    assert compute.summary({})["state"] == "unavailable"


# ---- vendor spikes
def test_bad_bars_finds_an_isolated_spike():
    closes = [88.0, 87.5, 1229.87, 88.0, 87.9]                         # G, 2026-11-09
    assert compute.bad_bars(closes) == [2]
    assert compute.bad_bars([10.0, 10.0, 1.0, 10.0]) == [2]            # a dip too


def test_bad_bars_ignores_real_moves():
    assert compute.bad_bars([100.0, 140.0, 100.0]) == []               # under 1.5x
    assert compute.bad_bars([100.0, 200.0, 210.0, 205.0]) == []        # a jump that holds
    assert compute.bad_bars([100.0, 300.0, 150.0]) == []               # neighbours disagree
    assert compute.bad_bars([5.0]) == [] and compute.bad_bars([]) == []


def test_side_follows_the_rounded_net():
    p = compute.positioning([{"date": "2026-01-01", "oi": 1e6, "long": 500001.0, "short": 500000.0}], 156)
    assert p["net_pct"] == 0.0 and p["side"] == "flat"
