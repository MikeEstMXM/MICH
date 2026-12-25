"""The price board: live contracts, the most active one, daily change on the same contract, rolls, expiry, missing days."""
import json

import pytest
from _pricing import bar, stored

from mich_futures.prices import board as b
from mich_futures.prices import resolve as r


def build(*bars, sentiment=None):
    res = r.resolve(stored(*bars), [], None)
    return b.build(res, sentiment)


def es(month, d, close, volume=10.0, oi=100.0, code=None, **kw):
    letter = {"03": "H", "06": "M", "09": "U", "12": "Z"}[month[-2:]]
    return bar(contract=code or f"ES{letter}{month[2:4]}", month=month, d=d, close=close, volume=volume, oi=oi, **kw)


def item(out, sym="ES"):
    return next(m for m in out.board["markets"] if m["symbol"] == sym)


# ---- the most active contract and the change on the same contract ----

def test_board_row_is_the_most_active_contract_with_its_own_daily_change():
    out = build(es("2027-03", "2026-12-22", 100.0, 500), es("2027-03", "2026-12-23", 101.5, 800),
                es("2027-06", "2026-12-22", 103.0, 5), es("2027-06", "2026-12-23", 102.0, 9))
    m = item(out)
    assert (m["contract"], m["expiry"], m["price"], m["date"]) == ("ESH27", "2027-03", 101.5, "2026-12-23")
    assert m["change"] == 1.5 and m["change_pct"] == 1.5 and m["volume"] == 800 and m["expiries"] == 2


def test_a_roll_is_never_a_move_the_new_front_contract_is_measured_against_itself():
    # the March contract trades at 100, June at 103. Volume moves to June on the 23rd: the board shows June, up 0.5 on June's own
    # previous close, not +3 from March.
    out = build(es("2027-03", "2026-12-22", 100.0, 900), es("2027-03", "2026-12-23", 100.2, 200),
                es("2027-06", "2026-12-22", 103.0, 300), es("2027-06", "2026-12-23", 103.5, 700))
    m = item(out)
    assert m["contract"] == "ESM27" and m["price"] == 103.5 and m["change"] == 0.5
    # and the day before the roll it was March
    before = build(es("2027-03", "2026-12-22", 100.0, 900), es("2027-06", "2026-12-22", 103.0, 300))
    assert item(before)["contract"] == "ESH27"


def test_ties_on_volume_go_to_open_interest_then_the_nearest_expiry():
    d = "2026-12-23"
    assert item(build(es("2027-03", d, 1, 5, 10), es("2027-06", d, 2, 5, 50)))["contract"] == "ESM27"
    assert item(build(es("2027-03", d, 1, 5, 50), es("2027-06", d, 2, 5, 50)))["contract"] == "ESH27"


def test_a_market_with_no_volume_anywhere_shows_its_nearest_expiry():
    d = "2026-12-23"
    out = build(es("2027-06", d, 2, 0, 0), es("2027-03", d, 1, 0, 0), es("2027-09", d, 3, 0, 0))
    assert item(out)["contract"] == "ESH27" and item(out)["volume"] == 0


# ---- expiry ----

def test_a_contract_that_stopped_before_the_newest_session_in_its_expiry_month_is_gone():
    # ESZ26 expired on 12-18; the market's newest session is 12-21: the December contract has expired, not just missed a day.
    # (two contracts only: not enough for a "thin" day)
    out = build(es("2026-12", "2026-12-17", 99, 50), es("2026-12", "2026-12-18", 99.5, 50),
                es("2027-03", "2026-12-17", 100, 40), es("2027-03", "2026-12-18", 100, 40), es("2027-03", "2026-12-21", 101, 40))
    d = out.details["ES"]
    assert [e["contract"] for e in d["expiries"]] == ["ESH27"]


def test_a_contract_that_missed_one_session_but_expires_later_is_still_shown_with_its_own_date():
    out = build(es("2027-03", "2026-12-22", 100, 40), es("2027-03", "2026-12-23", 101, 40),
                es("2027-06", "2026-12-22", 103, 5))                       # no bar for June on the 23rd
    rows = {e["contract"]: e for e in out.details["ES"]["expiries"]}
    assert rows["ESM27"]["date"] == "2026-12-22" and rows["ESM27"]["price"] == 103 and rows["ESH27"]["date"] == "2026-12-23"


def test_a_contract_that_missed_two_sessions_is_dropped():
    out = build(es("2027-03", "2026-12-21", 100, 40), es("2027-03", "2026-12-22", 100, 40), es("2027-03", "2026-12-23", 101, 40),
                es("2027-06", "2026-12-21", 103, 5))
    assert [e["contract"] for e in out.details["ES"]["expiries"]] == ["ESH27"]


def test_a_thin_back_month_on_the_newest_session_does_not_take_the_front_contracts_place():
    # the vendor sent only a back month for the 24th: the front stays the most active, with its own date and its own change
    out = build(es("2027-03", "2026-12-22", 5000, 1_000_000), es("2027-03", "2026-12-23", 5010, 1_000_000), es("2027-06", "2026-12-22", 5030, 4),
                es("2027-06", "2026-12-23", 5040, 5), es("2027-06", "2026-12-24", 5031, 5))
    m = item(out)
    assert (m["contract"], m["price"], m["date"], m["change"]) == ("ESH27", 5010, "2026-12-23", 10)


def test_a_preliminary_newest_bar_with_no_volume_yet_is_ranked_by_the_bar_before_it():
    out = build(es("2027-03", "2026-12-22", 100, 900), es("2027-03", "2026-12-23", 101, 0, status="preliminary"),
                es("2027-06", "2026-12-22", 103, 3), es("2027-06", "2026-12-23", 104, 40, status="preliminary"))
    assert item(out)["contract"] == "ESH27"


def test_one_month_ahead_survives_a_missed_session_only_on_a_thin_day():
    """Eight contracts: the newest session has two of them (the vendor sent part of the day). The December contract's month is the
    current one and the January one is next month: January is kept, December is not."""
    months = ["2026-12", "2027-01", "2027-02", "2027-03", "2027-04", "2027-05", "2027-06", "2027-09"]
    bars = [bar(contract=f"ES{m}", month=m, d="2026-12-22", close=100, volume=5) for m in months]
    bars += [bar(contract=f"ES{m}", month=m, d="2026-12-23", close=101, volume=5) for m in months[-2:]]
    live = [e["expiry"] for e in build(*bars).details["ES"]["expiries"]]
    assert "2026-12" not in live and "2027-01" in live and "2027-09" in live
    full = [bar(contract=f"ES{m}", month=m, d="2026-12-22", close=100, volume=5) for m in months]
    full += [bar(contract=f"ES{m}", month=m, d="2026-12-23", close=101, volume=5) for m in months[2:]]       # a normal day: January is gone
    assert "2027-01" not in [e["expiry"] for e in build(*full).details["ES"]["expiries"]]


def test_a_contract_that_stops_in_the_month_before_its_name_is_dropped_at_once():
    # CLF27 (January) stopped trading on 12-21; on the 22nd every other contract has a bar
    months = ["2027-01", "2027-02", "2027-03", "2027-04", "2027-05", "2027-06"]
    bars = [bar(sym="CL", contract=f"CL{m}", month=m, d=d, close=80, volume=5) for m in months for d in ("2026-12-21",)]
    bars += [bar(sym="CL", contract=f"CL{m}", month=m, d="2026-12-22", close=81, volume=5) for m in months[1:]]
    assert "2027-01" not in [e["expiry"] for e in build(*bars).details["CL"]["expiries"]]


def test_a_hole_in_a_contracts_bars_means_no_daily_change_not_a_two_day_change():
    out = build(es("2027-03", "2026-12-21", 100, 9), es("2027-03", "2026-12-22", 101, 9), es("2027-03", "2026-12-23", 102, 9),
                es("2027-06", "2026-12-21", 200, 5), es("2027-06", "2026-12-23", 210, 5))       # June has no bar on the 22nd
    rows = {e["contract"]: e for e in out.details["ES"]["expiries"]}
    assert rows["ESH27"]["change"] == 1 and rows["ESM27"]["change"] is None and rows["ESM27"]["price"] == 210


def test_a_market_that_stopped_trading_long_ago_is_not_published():
    out = build(bar(sym="JB", contract="JBH27", month="2027-03", d="2026-02-06"), es("2027-03", "2026-12-23", 100))
    assert [m["symbol"] for m in out.board["markets"]] == ["ES"] and out.ended == ["JB"] and "JB" not in out.details


def test_a_market_that_is_a_few_days_behind_is_still_published_with_its_own_date():
    out = build(bar(sym="FDAX", contract="FDAXH27", d="2026-12-21"), es("2027-03", "2026-12-23", 100))
    assert item(out, "FDAX")["date"] == "2026-12-21" and out.ended == []


# ---- missing days ----

def test_change_is_measured_over_a_weekend_and_over_a_missing_day():
    out = build(es("2027-03", "2026-12-18", 100.0, 9), es("2027-03", "2026-12-23", 102.0, 9))          # Fri -> Wed, nothing between
    assert item(out)["change"] == 2.0


def test_no_change_is_shown_across_a_gap_longer_than_a_week():
    out = build(es("2027-03", "2026-12-01", 100.0, 9), es("2027-03", "2026-12-23", 102.0, 9))
    m = item(out)
    assert m["change"] is None and m["change_pct"] is None and m["price"] == 102.0


def test_a_contract_with_one_bar_has_no_change():
    assert item(build(es("2027-03", "2026-12-23", 100.0, 9)))["change"] is None


def test_float_noise_does_not_reach_the_change():
    out = build(bar(sym="J1", contract="J1H27", d="2026-12-22", close=0.0063, volume=5), bar(sym="J1", contract="J1H27", d="2026-12-23", close=0.0064, volume=5))
    assert item(out, "J1")["change"] == 0.0001


def test_a_negative_previous_close_gives_a_percentage_on_its_absolute_value():
    out = build(bar(sym="CL", contract="CLH27", d="2026-12-22", close=-10.0), bar(sym="CL", contract="CLH27", d="2026-12-23", close=-5.0))
    assert item(out, "CL")["change_pct"] == 50.0


# ---- the documents ----

def test_detail_has_every_live_expiry_in_expiry_order_the_history_of_the_most_active_and_a_curve():
    out = build(*[es(m, d, p + i, v) for m, p, v in (("2027-06", 103, 5), ("2027-03", 100, 50)) for i, d in enumerate(["2026-12-21", "2026-12-22", "2026-12-23"])])
    d = out.details["ES"]
    assert [e["expiry"] for e in d["expiries"]] == ["2027-03", "2027-06"] and d["most_active"] == "ESH27"
    assert d["history"] == {"contract": "ESH27", "dates": ["2026-12-21", "2026-12-22", "2026-12-23"], "close": [100, 101, 102], "volume": [50, 50, 50]}
    assert d["curve"]["dates"] == ["2026-12-21", "2026-12-22", "2026-12-23"] and d["curve"]["contracts"]["ESM27"] == [103, 104, 105]
    assert d["as_of"] == "2026-12-23" and d["version"] == out.board["version"]


def test_curve_has_a_null_where_a_contract_had_no_bar():
    out = build(es("2027-03", "2026-12-22", 100, 9), es("2027-03", "2026-12-23", 101, 9), es("2027-06", "2026-12-23", 103, 5))
    assert out.details["ES"]["curve"]["contracts"]["ESM27"] == [None, 103]


def test_curve_is_capped_to_the_last_year_of_sessions():
    bars = [es("2027-03", f"2026-{m:02d}-{d:02d}", 100 + m + d / 100, 9) for m in range(1, 13) for d in range(1, 29)]
    out = build(*bars)
    assert len(out.details["ES"]["curve"]["dates"]) == b.HISTORY_SESSIONS and len(out.details["ES"]["history"]["dates"]) == len(bars)


def test_prices_are_exactly_as_received_no_rounding_of_treasury_fractions():
    out = build(bar(sym="ZN", contract="ZNH27", month="2027-03", d="2026-12-23", close=105.890625))
    assert item(out, "ZN")["price"] == 105.890625


def test_names_group_unit_currency_and_positioning_come_with_the_market():
    pos = {"side": "long", "net_pct": 12.5, "percentile": 80, "change_pts": 1.5, "report_date": "2026-12-21", "participant": "Asset Manager"}
    served = {**pos}
    pos = {**pos, "stale": False, "dataset": "gpe5-46if", "code": "13874A", "reports": 156}           # the job's own fields: not served
    sentiment = {"markets": [{"symbol": "ES", "positioning": pos}, {"symbol": "CL", "positioning": None}]}
    out = build(es("2027-03", "2026-12-23", 7441.5), bar(sym="CL", contract="CLG27", month="2027-02", d="2026-12-23", close=81.29), sentiment=sentiment)
    m = item(out)
    assert (m["name"], m["group"], m["etf"], m["currency"], m["unit"], m["headline"]) == ("S&P 500", "Stocks", "SPY", "USD", "index points", True)
    assert item(out, "CL")["unit"] == "US dollars per barrel" and out.details["CL"]["positioning"] is None
    assert out.details["ES"]["positioning"] == served and out.board["positioning_as_of"] == "2026-12-21"


def test_an_unknown_market_flows_through_with_its_code_as_the_name():
    out = build(bar(sym="ZZZ", contract="ZZZH27", d="2026-12-23"))
    m = item(out, "ZZZ")
    assert m["name"] == "ZZZ" and m["currency"] is None and m["unit"] is None and m["headline"] is False


def test_board_order_puts_the_headline_markets_first_in_plan_order():
    out = build(bar(sym="ZC", contract="ZCH27", d="2026-12-23"), bar(sym="NQ", contract="NQH27", d="2026-12-23"), bar(sym="ES", contract="ESH27", d="2026-12-23"))
    assert [m["symbol"] for m in out.board["markets"]][:2] == ["ES", "NQ"] and out.board["markets"][-1]["symbol"] == "ZC"


def test_the_version_is_stable_and_changes_with_any_served_number():
    a = build(es("2027-03", "2026-12-23", 100, 9), es("2027-06", "2026-12-23", 103, 5))
    again = build(es("2027-03", "2026-12-23", 100, 9), es("2027-06", "2026-12-23", 103, 5))
    other = build(es("2027-03", "2026-12-23", 100, 9), es("2027-06", "2026-12-23", 103.25, 5))
    assert a.board["version"] == again.board["version"] and a.board["version"] != other.board["version"]


def test_documents_carry_no_flag_or_warning_fields_and_survive_strict_json():
    out = build(es("2027-03", "2026-12-22", 100, 9, status="preliminary"), es("2027-03", "2026-12-23", 101, 9, status="preliminary"))
    text = (b.dumps(out.board) + b.dumps(out.details["ES"])).decode()
    for word in ("flag", "warn", "stale", "disclaim", "caution"):
        assert word not in text
    json.loads(text[: len(b.dumps(out.board))])


def test_board_is_small_for_a_phone():
    bars = [bar(sym=f"M{i:03d}", contract=f"M{i:03d}H27", d="2026-12-23", close=1234.5678) for i in range(130)]
    assert len(b.dumps(build(*bars).board)) < 60_000


def test_open_interest_is_none_until_the_vendor_publishes_it():
    prelim = build(es("2027-03", "2026-12-23", 100, volume=50, oi=0, status="preliminary"), es("2027-06", "2026-12-23", 103, volume=0, oi=0, status="preliminary"))
    rows = {e["contract"]: e for e in prelim.details["ES"]["expiries"]}
    assert rows["ESH27"]["open_interest"] is None and rows["ESM27"]["open_interest"] is None and item(prelim)["open_interest"] is None
    assert item(build(es("2027-03", "2026-12-23", 100, volume=50, oi=0)))["open_interest"] == 0                       # final: a real zero
    assert item(build(es("2027-03", "2026-12-23", 100, volume=50, oi=1234, status="preliminary")))["open_interest"] == 1234
    assert item(build(es("2027-03", "2026-12-23", 100, volume=50, oi=None)))["open_interest"] is None                  # the vendor sent none (Yahoo has none)


# -- how many decimals the page shows (the page does not guess: the job says) -------------------------------------------------
@pytest.mark.parametrize("price,closes,want", [
    (7441.5, [7400.25, 7441.5], 2),                        # quarter-point ticks
    (28142.5, [28100.5, 28142.5], 1),                      # only halves seen in the last 20 closes
    (50484.0, [50400.0, 50484.0], 0),                      # whole-point ticks
    (3618.6, [3600.1, 3618.6], 1),
    (105.890625, [105.5, 105.890625], 3),                  # 105.890625 -> 105.891 (6 significant figures)
    (101.72265625, [101.5, 101.72265625], 3),
    (1.07415, [1.07, 1.07415], 5),
    (0.0062195, [0.0062, 0.0062195], 7),                   # leading zeros do not count towards the 6
    (0.0007476, [0.0007476], 7),
    (95.205, [95.2, 95.205], 3),
    (1.5, [1.5], 1),                                       # never padded: only decimals found are kept
    (123456.789, [123456.789], 2),                         # 6 significant figures would leave none; a price of 1 or more keeps 2
    (7441.5, [], 1),                                       # no history yet: the price alone
    (0.1 + 0.2, [0.1 + 0.2], 1),                           # float noise is not a decimal place
])
def test_price_decimals(price, closes, want):
    assert b.price_decimals(price, closes) == want


def test_price_decimals_counts_the_other_expiries_prices_too():
    assert b.price_decimals(95.205, [95.2] * 20) == 3
    assert b.price_decimals(95.205, [95.2] * 20, [95.9325, 95.91]) == 4
    assert b.price_decimals(95.205, [95.2] * 20, [95.9325, None]) == 4
    assert b.price_decimals(7441.5, [7441.5] * 20, [105.890625]) == 2          # still capped at 6 significant figures of the market's own price


def test_price_decimals_looks_at_the_last_twenty_closes_only():
    old = [100.123456] + [100.5] * 25
    assert b.price_decimals(100.5, old) == 1
    assert b.price_decimals(100.5, [100.123] + [100.5] * 19) == 3
