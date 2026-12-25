"""Two sources, one price: FinzData wins, Yahoo fills older days only where the two agree."""
from _pricing import bar, stored, yrow

from mich_futures.prices import resolve as r

CONFIRMED = {"ES": "confirmed", "E6": "confirmed"}


def days(n, start=1):
    return [f"2026-12-{d:02d}" for d in range(start, start + n)]


def finz_bars(closes, **kw):
    return stored(*[bar(d=d, close=c, **kw) for d, c in zip(days(len(closes), 10), closes)])


def test_finzdata_wins_where_both_have_a_bar_and_yahoo_fills_the_older_days():
    f = finz_bars([100, 101, 102, 103])                                   # 12-10 .. 12-13
    y = [yrow(d=d, close=c) for d, c in zip(days(6, 7), [97, 98, 99, 100, 101, 102])]         # 12-07 .. 12-12
    res = r.resolve(f, y, CONFIRMED)
    c = res.contracts["ES"]["2027-03"]
    assert sorted(c.bars) == days(7, 7)
    assert c.bars["2026-12-07"]["source"] == "yahoo" and c.bars["2026-12-10"]["source"] == "finzdata"
    assert c.bars["2026-12-12"]["close"] == 102 and res.conflict_count == 0
    assert res.sources["ES"] == {"finzdata", "yahoo"}


def test_a_close_that_differs_is_a_conflict_finzdata_is_used_and_nothing_is_blended():
    closes = [100 + i for i in range(10)]
    f = finz_bars(closes)
    y = [yrow(d=d, close=c) for d, c in zip(days(10, 10), closes[:2] + [102.5] + closes[3:])]
    res = r.resolve(f, y, CONFIRMED)
    assert res.conflict_count == 1 and res.yahoo_rejected == []
    assert res.conflicts[0] == {"symbol": "ES", "contract": "ESH27", "date": "2026-12-12", "finzdata": 102, "yahoo": 102.5}
    assert res.contracts["ES"]["2027-03"].bars["2026-12-12"]["close"] == 102


def test_a_contract_whose_yahoo_prices_disagree_is_left_out_whole():
    f = finz_bars([100, 101, 102, 103, 104])
    y = [yrow(d=d, close=c * 0.28) for d, c in zip(days(8, 7), [97, 98, 99, 100, 101, 102, 103, 104])]       # a different scale
    res = r.resolve(f, y, CONFIRMED)
    assert sorted(res.contracts["ES"]["2027-03"].bars) == days(5, 10) and res.sources["ES"] == {"finzdata"}
    assert res.yahoo_rejected == [{"symbol": "ES", "expiry_month": "2027-03", "shared": 5, "agree": 0}]


def test_one_odd_day_in_twelve_does_not_reject_the_contract():
    closes = [100 + i for i in range(12)]
    f = finz_bars(closes)
    y = [yrow(d=d, close=c) for d, c in zip(days(12, 10), closes[:-1] + [150])]
    res = r.resolve(f, y, CONFIRMED)
    assert res.yahoo_rejected == [] and res.conflict_count == 1


def test_yahoo_snapshots_and_spikes_are_never_used():
    f = finz_bars([100, 101, 102])
    y = [yrow(d="2026-12-05", close=95, flag="partial"), yrow(d="2026-12-06", close=96, flag="ohlc,spike"), yrow(d="2026-12-07", close=97, flag="ohlc")]
    res = r.resolve(f, y, CONFIRMED)
    assert sorted(res.contracts["ES"]["2027-03"].bars) == ["2026-12-07", "2026-12-10", "2026-12-11", "2026-12-12"]


def test_a_partial_yahoo_bar_does_not_count_as_a_conflict_or_a_disagreement():
    f = finz_bars([100, 101, 102, 103])
    y = [yrow(d=d, close=c) for d, c in zip(days(4, 10), [100, 101, 102, 103])] + [yrow(d="2026-12-13", close=50, flag="partial")]
    res = r.resolve(f, y, CONFIRMED)
    assert res.conflict_count == 0 and res.yahoo_rejected == []


def test_contracts_are_joined_on_expiry_month_not_on_the_vendors_code():
    price = lambda d: 1.1 + int(d[-2:]) / 1000
    f = stored(*[bar(sym="E6", contract="E6H27", d=d, close=price(d)) for d in days(4, 10)])
    y = [yrow(sym="E6", contract="6EH27", d=d, close=price(d)) for d in days(6, 7)]
    res = r.resolve(f, y, CONFIRMED)
    c = res.contracts["E6"]["2027-03"]
    assert len(res.contracts["E6"]) == 1 and len(c.bars) == 7 and c.code == "E6H27"


def test_a_market_whose_mapping_is_a_mismatch_is_not_used_at_all():
    f = finz_bars([100, 101, 102, 103])
    y = [yrow(sym="ES", d=d, close=c) for d, c in zip(days(6, 4), [96, 97, 98, 99, 100, 101])]
    res = r.resolve(f, y, {"ES": "mismatch"})
    assert len(res.contracts["ES"]["2027-03"].bars) == 4 and res.yahoo_markets_skipped == ["ES"]


def test_without_days_to_compare_yahoo_is_used_only_for_a_confirmed_market():
    # an expired contract FinzData never had: no shared days
    y = [yrow(contract="ESZ25", month="2025-12", d=d, close=c) for d, c in zip(days(4), [1, 2, 3, 4])]
    ok = r.resolve({}, y, {"ES": "confirmed"})
    assert len(ok.contracts["ES"]["2025-12"].bars) == 4
    weak = r.resolve({}, y, {"ES": "weak"})
    assert "2025-12" not in weak.contracts.get("ES", {}) and weak.yahoo_rejected[0]["shared"] == 0


def test_with_one_or_two_shared_days_every_one_must_agree():
    f = finz_bars([100, 101, 102])
    for shared_close, kept in ((101.0, True), (150.0, False)):
        y = [yrow(d="2026-12-09", close=99), yrow(d="2026-12-10", close=100), yrow(d="2026-12-11", close=shared_close)]
        res = r.resolve(f, y, CONFIRMED)
        assert (len(res.contracts["ES"]["2027-03"].bars) == 4) is kept and bool(res.yahoo_rejected) is not kept


def test_one_disagreeing_day_in_21_is_tolerated_but_one_in_five_is_not():
    closes = [100 + i for i in range(21)]
    f = finz_bars(closes)
    y = [yrow(d=d, close=c + (3 if i == 4 else 0)) for i, (d, c) in enumerate(zip(days(21, 10), closes))]
    assert r.resolve(f, y, CONFIRMED).yahoo_rejected == []
    f5, y5 = finz_bars(closes[:5]), [yrow(d=d, close=c + (3 if i == 2 else 0)) for i, (d, c) in enumerate(zip(days(5, 10), closes))]
    assert r.resolve(f5, y5, CONFIRMED).yahoo_rejected


def test_two_vendor_contracts_in_one_month_keep_one_the_same_one_in_any_order():
    bars = [bar(contract="VXF27", month="2027-01", d=d, close=15 + i) for i, d in enumerate(days(3, 10))]
    bars += [bar(contract="VX01F27", month="2027-01", d=days(1, 12)[0], close=30)]
    one = r.resolve(stored(*bars), [], None)
    other = r.resolve(stored(*reversed(bars)), [], None)
    for res in (one, other):
        assert res.contracts["ES"]["2027-01"].code == "VXF27" and len(res.contracts["ES"]["2027-01"].bars) == 3
        assert res.duplicate_months == [{"symbol": "ES", "expiry_month": "2027-01", "codes": ["VX01F27", "VXF27"]}]


def test_yahoo_bars_carry_no_open_interest():
    res = r.resolve(finz_bars([100, 101, 102]), [yrow(d="2026-12-09", close=99)], CONFIRMED)
    assert res.contracts["ES"]["2027-03"].bars["2026-12-09"]["open_interest"] is None


def test_a_weak_market_is_used_for_a_contract_that_FinzData_can_check():
    f = finz_bars([100, 101, 102, 103])
    y = [yrow(d=d, close=c) for d, c in zip(days(6, 7), [97, 98, 99, 100, 101, 102])]
    res = r.resolve(f, y, {"ES": "weak"})
    assert len(res.contracts["ES"]["2027-03"].bars) == 7


def test_conflict_list_is_capped_but_counted():
    months = [("ESH27", "2027-03"), ("ESM27", "2027-06"), ("ESU27", "2027-09"), ("ESZ27", "2027-12")]
    f = stored(*[bar(contract=c, month=m, d=d, close=100.0) for c, m in months for d in days(10, 10)])
    y = [yrow(contract=c, month=m, d=d, close=100.5 if d == "2026-12-12" else 100.0) for c, m in months for d in days(10, 10)]
    res = r.resolve(f, y, None, max_conflicts=3)
    assert res.conflict_count == 4 and len(res.conflicts) == 3 and res.yahoo_rejected == []
