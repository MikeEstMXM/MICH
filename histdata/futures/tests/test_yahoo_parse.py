"""Chart JSON -> clean bars: unfinished day, empty/zero/duplicate bars, negative oil, flags."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from mich_futures.yahoo.parse import flag_bars, parse_chart

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc)          # 13:00 New York: session of the 24th still open


def ts(y, m, d, hh=0, mm=0):
    return int(datetime(y, m, d, hh, mm, tzinfo=NY).timestamp())


def payload(rows, tz="America/New_York", **meta):
    """rows: (timestamp, open, high, low, close, volume)."""
    q = {k: [r[i] for r in rows] for i, k in enumerate(("open", "high", "low", "close", "volume"), start=1)}
    m = {"symbol": "ESH27.CME", "currency": "USD", "exchangeName": "CME", "exchangeTimezoneName": tz, "longName": "E-Mini S&P 500 Mar 27"}
    m.update(meta)
    return {"chart": {"result": [{"meta": m, "timestamp": [r[0] for r in rows], "indicators": {"quote": [q]}}], "error": None}}


def bar(day, close=100.0, **kw):
    return (ts(2026, 12, day), kw.get("o", close), kw.get("h", close + 1), kw.get("l", close - 1), close, kw.get("v", 10))


def test_clean_bars_are_kept_in_date_order():
    p = parse_chart(payload([bar(22, 101.0), bar(21, 100.0)]), "ES", NOW)
    assert [b["date"] for b in p.bars] == ["2026-12-21", "2026-12-22"]
    assert p.bars[0]["close"] == 100.0 and p.bars[0]["volume"] == 10 and p.bars[0]["flag"] == ""
    assert p.dropped == {} and p.meta["longName"] == "E-Mini S&P 500 Mar 27"


def test_todays_unfinished_bar_is_dropped_whether_it_is_stamped_live_or_at_midnight():
    live = (ts(2026, 12, 24, 9, 30), 1, 2, 0.5, 1.5, 5)                     # how Yahoo stamps a bar that is still forming
    midnight_today = bar(24, 105.0)
    p = parse_chart(payload([bar(23), live, midnight_today]), "ES", NOW)
    assert [b["date"] for b in p.bars] == ["2026-12-23"]
    assert p.dropped == {"unfinished": 2}


def test_todays_bar_is_final_after_the_close():
    after = datetime(2026, 12, 24, 22, 30, tzinfo=timezone.utc)             # 17:30 New York
    p = parse_chart(payload([bar(23), bar(24)]), "ES", after)
    assert [b["date"] for b in p.bars] == ["2026-12-23", "2026-12-24"]


def test_a_bar_dated_in_the_future_is_dropped():
    p = parse_chart(payload([bar(23), bar(28)]), "ES", NOW)
    assert [b["date"] for b in p.bars] == ["2026-12-23"] and p.dropped == {"unfinished": 1}


def test_empty_zero_and_duplicate_bars():
    rows = [bar(21), (ts(2026, 12, 22), None, None, None, None, None), (ts(2026, 12, 23), 1, 1, 1, 0.0, 0), bar(21, 150.0), bar(18, 90.0)]
    p = parse_chart(payload(rows), "ES", NOW)
    assert [(b["date"], b["close"]) for b in p.bars] == [("2026-12-18", 90.0), ("2026-12-21", 100.0)]     # the first bar of a date wins
    assert p.dropped == {"empty": 1, "zero_close": 1, "duplicate": 1}


def test_nan_and_inf_are_empty():
    p = parse_chart(payload([bar(21), (ts(2026, 12, 22), 1, 1, 1, float("nan"), 1), (ts(2026, 12, 23), 1, 1, 1, float("inf"), 1)]), "ES", NOW)
    assert len(p.bars) == 1 and p.dropped == {"empty": 2}


def test_negative_oil_is_real_but_a_negative_corn_price_is_not():
    neg = [(ts(2020, 4, 20), -10.0, -5.0, -40.0, -37.63, 100)]
    later = datetime(2026, 12, 24, 22, 30, tzinfo=timezone.utc)
    assert parse_chart(payload(neg), "CL", later).bars[0]["close"] == -37.63
    assert parse_chart(payload(neg), "MCL", later).bars[0]["close"] == -37.63
    p = parse_chart(payload(neg), "ZC", later)
    assert p.bars == [] and p.dropped == {"negative_close": 1}


def test_exchange_timezone_decides_the_calendar_day():
    chi = ZoneInfo("America/Chicago")
    row = (int(datetime(2026, 12, 22, tzinfo=chi).timestamp()), 1, 2, 0.5, 1.5, 3)
    p = parse_chart(payload([row], tz="America/Chicago"), "ZC", NOW)
    assert p.bars[0]["date"] == "2026-12-22"


def test_ohlc_and_zero_ohl_flags():
    rows = [bar(15), (ts(2026, 12, 16), 100, 99, 101, 100, 1),                # high below low
            (ts(2026, 12, 17), 100, 101, 99, 105, 1),                         # close above high
            (ts(2026, 12, 18), 0, 0, 0, 100, 1),                              # only the close is real
            (ts(2026, 12, 21), None, 101, 99, 100, 1)]
    p = parse_chart(payload(rows), "ES", NOW)
    assert [b["flag"] for b in p.bars] == ["", "ohlc", "ohlc", "zero_ohl", "zero_ohl"]
    assert p.flags == {"ohlc": 2, "zero_ohl": 2}


def test_spike_flag_needs_a_jump_and_a_return():
    def closes(*cs):
        return [{"date": f"2026-12-{i + 1:02d}", "open": c, "high": c, "low": c, "close": c, "volume": 1, "flag": ""} for i, c in enumerate(cs)]
    spike = closes(100, 101, 160, 102, 103)
    assert flag_bars(spike) == {"spike": 1} and spike[2]["flag"] == "spike"
    step = closes(100, 101, 160, 161, 162)                                    # a real move that stays is not a spike
    assert flag_bars(step) == {} and all(b["flag"] == "" for b in step)
    small = closes(100, 101, 110, 102, 103)                                   # under 20 %: ordinary volatility
    assert flag_bars(small) == {}


def test_flags_are_recomputed_not_accumulated():
    bars = [{"date": f"2026-12-{i + 1:02d}", "open": c, "high": c, "low": c, "close": c, "volume": 1, "flag": "old"} for i, c in enumerate((100, 101, 102))]
    assert flag_bars(bars) == {} and [b["flag"] for b in bars] == ["", "", ""]


def test_a_payload_with_no_timestamps_is_an_empty_result():
    p = parse_chart({"chart": {"result": [{"meta": {"symbol": "X"}, "indicators": {"quote": [{}]}}], "error": None}}, "ES", NOW)
    assert p.bars == []


def test_shortened_sessions_are_kept_but_flagged_partial():
    half = (ts(2026, 11, 27, 9, 30), 7259.75, 7400.0, 7250.0, 7376.0, 8262)          # day after Thanksgiving: a frozen 09:30 snapshot
    p = parse_chart(payload([bar(23), half]), "ES", NOW)
    assert [(b["date"], b["flag"]) for b in p.bars] == [("2026-11-27", "partial"), ("2026-12-23", "")]
    assert p.flags == {"partial": 1} and p.dropped == {}


def test_partial_survives_a_flag_recompute_and_combines_with_other_flags():
    bars = [{"date": "2026-12-01", "open": 5, "high": 4, "low": 6, "close": 5, "volume": 1, "flag": "partial"}]
    flag_bars(bars)
    assert bars[0]["flag"] == "partial,ohlc"
    flag_bars(bars)
    assert bars[0]["flag"] == "partial,ohlc"


def test_float32_noise_is_removed_but_real_values_are_untouched():
    import struct
    from mich_futures.yahoo.parse import clean_float32
    f32 = lambda x: struct.unpack("f", struct.pack("f", x))[0]
    assert clean_float32(f32(1120.18)) == 1120.18
    assert clean_float32(f32(0.006218)) == 0.006218
    assert clean_float32(f32(1.0746)) == 1.0746
    assert clean_float32(105.890625) == 105.890625          # a 64th is exact in binary and needs all its digits
    assert clean_float32(7488.25) == 7488.25
    assert clean_float32(0.1) == 0.1                        # a real double is left alone
    assert clean_float32(-37.63) == -37.63 and clean_float32(0.0) == 0.0


def test_parse_applies_the_float32_clean_up():
    import struct
    v = struct.unpack("f", struct.pack("f", 1120.18))[0]
    p = parse_chart(payload([(ts(2026, 12, 21), v, v + 1, v - 1, v, 5)]), "ES", NOW)
    assert p.bars[0]["close"] == 1120.18 and p.bars[0]["high"] == 1121.18


def test_repeated_volume_is_flagged_only_when_it_is_large():
    def vols(*vs):
        return [{"date": f"2026-12-{i + 1:02d}", "open": 100, "high": 101, "low": 99, "close": 100, "volume": v, "flag": ""} for i, v in enumerate(vs)]
    bars = vols(5, 5, 1251148, 1251148, 1251148, None, 7)
    assert flag_bars(bars) == {"vol_repeat": 2}
    assert [b["flag"] for b in bars] == ["", "", "", "vol_repeat", "vol_repeat", "", ""]


def test_a_bar_stamped_midnight_in_the_exchange_zone_keeps_its_local_date():
    chi = ZoneInfo("America/Chicago")
    late = int(datetime(2026, 12, 22, 23, 30, tzinfo=chi).timestamp())      # 00:30 on the 23rd in New York
    p = parse_chart(payload([(late, 1, 2, 0.5, 1.5, 3)], tz="America/Chicago"), "ZC", NOW)
    assert p.bars[0]["date"] == "2026-12-22" and p.bars[0]["flag"] == "partial"      # Chicago date, and not a midnight stamp
    ny_as_chicago = parse_chart(payload([bar(22)], tz="America/Chicago"), "ZC", NOW)    # NY midnight is 23:00 the day before in Chicago
    assert ny_as_chicago.bars[0]["date"] == "2026-12-21"


def test_every_crude_oil_root_may_go_negative():
    neg = [(ts(2020, 4, 20), -10.0, -5.0, -40.0, -37.63, 100)]
    for root in ("CL", "MCL", "QM"):
        assert parse_chart(payload(neg), root, NOW).bars[0]["close"] == -37.63
    for root in ("NG", "ZW", "GC"):
        assert parse_chart(payload(neg), root, NOW).bars == []


def test_odd_payloads_do_not_crash():
    base = {"open": [1, 1], "high": [2, 2], "low": [0.5, 0.5], "close": [1.5, 1.5], "volume": [1, 1]}

    def chart(ts_, quote, meta=None):
        return {"chart": {"result": [{"meta": meta if meta is not None else {}, "timestamp": ts_, "indicators": {"quote": [quote]}}], "error": None}}
    t1, t2 = ts(2026, 12, 21), ts(2026, 12, 22)
    short = parse_chart(chart([t1, t2], {**base, "close": [1.5]}), "ES", NOW)                 # close shorter than the timestamps
    assert [b["date"] for b in short.bars] == ["2026-12-21"] and short.dropped == {"empty": 1}
    assert parse_chart(chart([t1, t2], None), "ES", NOW).bars == []                           # quote is null
    nulls = parse_chart(chart([None, t2], base), "ES", NOW)                                    # a null timestamp
    assert [b["date"] for b in nulls.bars] == ["2026-12-22"] and nulls.dropped == {"empty": 1}
    assert len(parse_chart(chart([t1, t2], base, {"exchangeTimezoneName": "Mars/Base"}), "ES", NOW).bars) == 2   # unknown zone: New York
    assert parse_chart({"chart": {"result": [{"meta": None, "indicators": None}]}}, "ES", NOW).bars == []


def test_treasury_ticks_down_to_a_256th_are_untouched():
    from mich_futures.yahoo.parse import clean_float32
    for v in (104.12890625, 119.0078125, 110.015625, 105.890625):
        assert clean_float32(v) == v


def test_a_drop_followed_by_another_drop_is_not_a_spike():
    bars = [{"date": f"2026-12-{i + 1:02d}", "open": c, "high": c, "low": c, "close": c, "volume": 1, "flag": ""} for i, c in enumerate((100, 101, 70, 50, 49))]
    assert flag_bars(bars) == {}
