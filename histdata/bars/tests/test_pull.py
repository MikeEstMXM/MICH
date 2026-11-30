"""Bulk pull tests: no network, data dir redirected to tmp_path (MICH_DATA_DIR), the client is a stub."""
import json
from datetime import date

import pandas as pd
import pyarrow.dataset as ds
import pytest

from mich_bars import compact, config, eras, pull, symbols, validate
from mich_bars.client import AlpacaError, BarsResult


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("MICH_DATA_DIR", str(tmp_path))
    return tmp_path


def bar(day, o=10.0, h=11.0, l=9.0, c=10.5, v=1000, n=10, vw=10.2, est=True):
    return {"t": f"{day}T05:00:00Z", "o": o, "h": h, "l": l, "c": c, "v": v, "n": n, "vw": vw}


class StubClient:
    """Mimics AlpacaClient.get_bars: bars by symbol; a symbol in `bad` makes the whole call 400; `fail` -> retries exhausted."""

    def __init__(self, bars, bad=(), fail=None, fatal=None):
        self.bars, self.bad, self.fail, self.fatal, self.calls = bars, set(bad), fail, fatal, []
        self.stats = {"network_calls": 0, "cache_hits": 0, "retries": 0, "429": 0}

    def get_bars(self, symbols, start, end, *, adjustment="raw", asof=None, feed="sip", timeframe="1Day", **kw):
        self.calls.append((tuple(symbols), adjustment, asof))
        self.stats["network_calls"] += 1
        if self.fatal:
            raise AlpacaError(self.fatal, "plan wall")
        if self.fail:
            raise AlpacaError(None, "GET failed after 6 attempts: HTTP 500")
        if self.bad & set(symbols):
            raise AlpacaError(400, "invalid symbol")
        return BarsResult({s: self.bars[s] for s in symbols if self.bars.get(s)}, 1, 0, 0.1, [len(symbols)])


RUN = {"start": "2016-01-04", "end": "2026-11-27", "feed": "sip", "timeframe": "1Day"}
BARS = {"AAA": [bar("2016-01-04"), bar("2016-01-05")], "BBB": [bar("2016-01-04")], "CCC": []}


def test_bars_to_frame_types_and_session_date():
    df = pull.bars_to_frame({"A": [{"t": "2016-07-01T04:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2, "v": 5.0, "n": 3, "vw": 1.5}]})
    assert df.loc[0, "date"] == date(2016, 7, 1)  # 04:00Z in summer = NY midnight
    assert str(df.volume.dtype) == "int64" and str(df.open.dtype) == "float64"
    assert list(df.columns) == pull.COLUMNS


def test_fractional_volume_is_counted_not_hidden():
    assert pull.count_fractional({"A": [bar("2016-01-04", v=10.5), bar("2016-01-05", v=10)]}) == 1


def test_run_unit_writes_part_journal_and_zero_symbols(data_dir):
    p = pull.Puller(StubClient(BARS), RUN)
    p.run_unit("u1", ["AAA", "BBB", "CCC"], "raw")
    rec = p.journal.latest["u1|raw"]
    assert rec["status"] == "ok" and rec["rows"] == 3
    assert rec["per_symbol"] == {"AAA": [2, "2016-01-04", "2016-01-05"], "BBB": [1, "2016-01-04", "2016-01-04"], "CCC": [0, None, None]}  # zero kept
    assert p.part_path("raw", "u1").exists()
    units, syms = pull.journal_frames(p.journal)
    assert set(syms.symbol) == {"AAA", "BBB", "CCC"} and int(syms[syms.symbol == "CCC"].rows.iloc[0]) == 0


def test_resume_skips_done_units_and_retries_missing_part(data_dir):
    cl = StubClient(BARS)
    p = pull.Puller(cl, RUN)
    p.run_unit("u1", ["AAA"], "raw")
    p2 = pull.Puller(cl, RUN)  # fresh object reads the journal: a restart
    p2.run_unit("u1", ["AAA"], "raw")
    assert len(cl.calls) == 1
    p2.part_path("raw", "u1").unlink()  # journal says ok but the part is gone: must refetch
    p2.run_unit("u1", ["AAA"], "raw")
    assert len(cl.calls) == 2


def test_400_bisects_down_to_the_bad_symbol(data_dir):
    cl = StubClient({s: [bar("2016-01-04")] for s in "AAA BBB CCC DDD".split()}, bad={"CCC"})
    p = pull.Puller(cl, RUN)
    p.run_unit("u", ["AAA", "BBB", "CCC", "DDD"], "raw")
    st = {k: v["status"] for k, v in p.journal.latest.items()}
    assert st["u|raw"] == "split"
    assert st["u.1.0|raw"] == "rejected" and p.journal.latest["u.1.0|raw"]["per_symbol"]["CCC"][0] == 0
    ok_syms = {s for k, v in p.journal.latest.items() if v["status"] == "ok" for s in v["per_symbol"]}
    assert ok_syms == {"AAA", "BBB", "DDD"}
    assert p.counters["splits"] == 2
    calls_before = len(cl.calls)
    pull.Puller(cl, RUN).run_unit("u", ["AAA", "BBB", "CCC", "DDD"], "raw")  # restart: the split is remembered, nothing is re-asked
    assert len(cl.calls) == calls_before


def test_failed_unit_is_journalled_and_retried_on_restart(data_dir):
    p = pull.Puller(StubClient(BARS, fail=True), RUN)
    p.run_unit("u", ["AAA"], "raw")
    assert p.journal.latest["u|raw"]["status"] == "failed" and p.counters["failed"] == 1
    cl = StubClient(BARS)
    pull.Puller(cl, RUN).run_unit("u", ["AAA"], "raw")
    assert len(cl.calls) == 1


def test_auth_wall_stops_everything_and_is_not_journalled(data_dir):
    cl = StubClient(BARS, fatal=403)
    p = pull.Puller(cl, RUN, workers=1)
    res = p.run_all([("u1", ["AAA"], "raw", None, None), ("u2", ["BBB"], "raw", None, None)])
    assert "403" in res["fatal"] and len(cl.calls) == 1 and not p.journal.latest


def test_journal_survives_a_half_written_last_line(tmp_path):
    f = tmp_path / "j.jsonl"
    f.write_text(json.dumps({"unit_id": "a|raw", "status": "ok"}) + '\n{"unit_id": "b|ra')
    assert list(pull.Journal(f).latest) == ["a|raw"]


def test_last_completed_session_never_today():
    cal = pd.DataFrame({"date": ["2026-11-25", "2026-11-27", "2026-11-30"]})
    assert pull.last_completed_session(cal, date(2026, 11, 30)) == "2026-11-27"
    assert pull.last_completed_session(cal, date(2026, 11, 28)) == "2026-11-27"


def test_run_window_is_frozen(data_dir):
    cal = pd.DataFrame({"date": ["2026-11-26", "2026-11-27"]})
    first = pull.load_run(cal, date(2026, 11, 30))
    again = pull.load_run(cal, date(2026, 12, 15))
    assert first == again and first["end"] == "2026-11-27"


# ---- symbols --------------------------------------------------------------------------------------------------
def universe():
    rows = [
        # symbol, status, terminal, security_type, cik, sources, symbol_basis
        ("DEAD", "delisted", True, "common", "1", ["nasdaq_symdir"], "nasdaq_symdir"),
        ("LIVE", "active", False, "common", "2", ["nasdaq_symdir"], "nasdaq_symdir"),
        ("REN", "delisted", False, "common", "3", ["nasdaq_symdir"], "nasdaq_symdir"),
        ("TEST", "active", False, "test", None, ["nasdaq_symdir"], "nasdaq_symdir"),
        ("ZXZ~", "active", False, "common", None, ["nasdaq_symdir"], "nasdaq_symdir"),
        ("WEAK", "delisted", True, "common", "4", ["edgar_form25", "sec_ftd"], "sec_ftd_name_date"),
        ("REUSE", "delisted", True, "common", "5", ["nasdaq_symdir"], "nasdaq_symdir"),
        ("REUSE", "active", False, "common", "6", ["nasdaq_symdir"], "nasdaq_symdir"),
        (None, "delisted", True, "common", "7", ["edgar_form25"], None),
    ]
    return pd.DataFrame(rows, columns=["symbol", "status", "terminal_delisting", "security_type", "cik", "sources", "symbol_basis"])


def test_symbol_table_tiers_origins_and_skips():
    assets = pd.DataFrame({"symbol": ["LIVE", "OTCX", "OLDY", "BAD-1"], "exchange": ["NASDAQ", "OTC", "OTC", "NYSE"],
                           "alpaca_status": ["active", "active", "inactive", "active"]})
    t = symbols.build_symbol_table(universe(), assets).set_index("symbol")
    assert t.loc["DEAD", "tier"] == 1 and t.loc["REUSE", "tier"] == 1  # reused symbol with a terminal row = delisted tier
    assert t.loc["LIVE", "tier"] == 2 and t.loc["REN", "tier"] == 3 and t.loc["OTCX", "tier"] == 4
    assert t.loc["TEST", "skip_reason"] == "test_symbol" and t.loc["ZXZ~", "skip_reason"] == "invalid_shape" and t.loc["BAD-1", "skip_reason"] == "invalid_shape"
    assert bool(t.loc["WEAK", "weak_symbol"]) and not bool(t.loc["DEAD", "weak_symbol"])
    assert bool(t.loc["REUSE", "reused_ticker"]) and not bool(t.loc["DEAD", "reused_ticker"])
    assert t.loc["LIVE", "origin"] == "universe+alpaca_active" and t.loc["OLDY", "origin"] == "alpaca_inactive" and t.loc["DEAD", "origin"] == "universe"
    assert len(t) == 10 and None not in t.index  # the no-symbol universe row cannot be pulled and has no entry


def test_batches_are_stable_ordered_by_tier_and_skip_unpullable():
    t = symbols.build_symbol_table(universe(), pd.DataFrame({"symbol": ["OTCX"], "exchange": ["OTC"], "alpaca_status": ["active"]}))
    b1, b2 = symbols.make_batches(t, 2), symbols.make_batches(t.sample(frac=1, random_state=1), 2)
    assert b1 == b2
    assert [b["tier"] for b in b1] == sorted(b["tier"] for b in b1)
    flat = [s for b in b1 for s in b["symbols"]]
    assert "TEST" not in flat and "ZXZ~" not in flat and len(flat) == len(set(flat))


# ---- compact + validate ----------------------------------------------------------------------------------------
def test_compact_partitions_by_letter_with_schema(data_dir):
    p = pull.Puller(StubClient({"AAA": [bar("2016-01-05"), bar("2016-01-04")], "BBB": [bar("2016-01-04")]}), RUN)
    for adj in ("raw", "all"):
        p.run_unit("u1", ["AAA", "BBB"], adj)
    out = compact.compact("main")
    assert out["raw"]["rows"] == 3 and out["all"]["symbols"] == 2
    t = ds.dataset(config.bars_dir() / "adjustment=raw", format="parquet", partitioning="hive").to_table()
    assert str(t.schema.field("date").type) == "date32[day]" and str(t.schema.field("volume").type) == "int64"
    assert sorted(t.column("letter").to_pylist()) == ["A", "A", "B"]
    assert t.sort_by([("symbol", "ascending"), ("date", "ascending")]).column("date").to_pylist()[0] == date(2016, 1, 4)


def frame(rows):
    return pd.DataFrame(rows, columns=["symbol", "date", "open", "high", "low", "close", "volume", "trade_count", "vwap"])


def test_bar_checks_find_corrupt_rows():
    d = date
    df = frame([("A", d(2016, 1, 4), 10, 11, 9, 10, 5, 1, 10), ("A", d(2016, 1, 4), 10, 8, 9, 10, 5, 1, 10), ("B", d(2016, 1, 2), -1, 1, -1, -1, 5, 1, 1)])
    r = validate.bar_checks(df, {d(2016, 1, 4)}, d(2016, 1, 4), d(2026, 11, 27))
    assert r["duplicate_symbol_date"] == 1 and r["high_lt_low"] == 1 and r["nonpositive_price"] == 1
    assert r["date_not_a_session"] == 1 and r["date_outside_window"] == 1


def test_symbol_summary_flat_tail_missing_sessions_and_bridge():
    d = date
    days = [d(2016, 1, 4), d(2016, 1, 5), d(2016, 1, 6), d(2016, 1, 7), d(2016, 1, 8), d(2016, 1, 11), d(2016, 1, 12), d(2016, 1, 13), d(2016, 1, 14)]
    pos = {x: i for i, x in enumerate(days)}
    rows = [("A", days[0], 10, 11, 9, 10, 100, 5, 10), ("A", days[1], 10, 10, 10, 10, 0, 0, 10),  # flat after last trade
            ("A", days[2], 10, 10, 10, 10, 0, 0, 10), ("A", days[3], 10, 10, 10, 10, 0, 0, 10),
            ("A", days[4], 10, 10, 10, 10, 0, 0, 10), ("A", days[5], 10, 10, 10, 10, 0, 0, 10), ("A", days[6], 10, 10, 10, 10, 0, 0, 10),
            ("A", days[7], 200, 210, 190, 200, 50, 5, 200),  # 20x jump after 6 flat bars: reuse bridge
            ("B", days[0], 5, 6, 4, 5, 10, 1, 5), ("B", days[3], 5, 6, 4, 5, 10, 1, 5)]  # B misses 2 sessions
    s = validate.symbol_summary(frame(rows), pos).set_index("symbol")
    assert s.loc["A", "flat_rows"] == 6 and s.loc["A", "bridge_jumps"] == 1 and s.loc["A", "last_traded_date"] == days[7]
    assert s.loc["B", "missing_sessions"] == 2 and s.loc["B", "expected_sessions"] == 4 and s.loc["A", "missing_sessions"] == 0


def test_flat_tail_counts_rows_after_last_trade():
    d = date
    days = [d(2016, 1, 4) + pd.Timedelta(days=i) for i in range(4)]
    days = [x.date() if hasattr(x, "date") else x for x in days]
    pos = {x: i for i, x in enumerate(days)}
    rows = [("H", days[0], 5, 6, 4, 5, 10, 1, 5), ("H", days[1], 5, 5, 5, 5, 0, 0, 5), ("H", days[2], 5, 5, 5, 5, 0, 0, 5)]
    s = validate.symbol_summary(frame(rows), pos).set_index("symbol")
    assert s.loc["H", "flat_after_last_trade"] == 2 and s.loc["H", "last_traded_date"] == days[0]


# ---- eras ------------------------------------------------------------------------------------------------------
def test_era_table_windows_and_units():
    u = pd.DataFrame([
        ("X:1:2010", "X", "1", "delisted", True, "stock", "2010-01-01", "2014-01-01"),  # ended before 2016: skipped, kept in the table
        ("X:2:2018", "X", "2", "delisted", True, "stock", "2018-01-01", "2020-01-01"),
        ("X:3:2021", "X", "3", "active", False, "stock", "2021-01-01", None),
        ("Y:9:2018", "Y", "9", "active", False, "stock", "2018-01-01", None),  # single company: not a reuse
    ], columns=["security_id", "symbol", "cik", "status", "terminal_delisting", "security_type", "list_date", "delist_date"])
    e = eras.era_table(u, RUN)
    assert list(e.symbol) == ["X", "X", "X"]
    assert list(e.skip_reason) == ["era_ends_before_2016", "", ""]
    assert e.loc[1, "asof_date"] == "2019-01-01"  # inside the era
    assert pd.isna(e.loc[0, "asof_date"])
    units = eras.era_units(e)
    assert {(x[2], x[3]) for x in units} == {("raw", "2019-01-01"), ("all", "2019-01-01"), ("raw", e.loc[2, "asof_date"]), ("all", e.loc[2, "asof_date"])}


def test_era_stats_clip_to_window_and_slack():
    d = date
    b = frame([("X", d(2018, 1, 2), 5, 6, 4, 5, 10, 1, 5), ("X", d(2019, 12, 31), 5, 6, 4, 5, 10, 1, 5), ("X", d(2020, 1, 3), 5, 5, 5, 5, 0, 0, 5),
               ("X", d(2020, 6, 1), 9, 9, 9, 9, 1, 1, 9)])
    st = eras._era_stats(b, d(2018, 1, 1), d(2020, 1, 1))
    assert st["rows"] == 3 and st["last"] == d(2020, 1, 3) and st["last_traded"] == d(2019, 12, 31)  # +5 days slack keeps 2020-01-03, drops 2020-06-01


def test_unit_with_no_bars_writes_typed_part_and_compacts(data_dir):
    p = pull.Puller(StubClient({"AAA": [bar("2016-01-04")], "NOPE": []}), RUN)
    p.run_unit("empty", ["NOPE"], "raw")
    p.run_unit("full", ["AAA"], "raw")
    import pyarrow.parquet as pq
    assert pq.read_schema(p.part_path("raw", "empty")).field("date").type == "date32[day]"
    assert p.journal.latest["empty|raw"]["per_symbol"] == {"NOPE": [0, None, None]}
    assert compact.compact("main")["raw"]["rows"] == 1


def test_covered_follows_splits_recursively(data_dir):
    cl = StubClient({s: [bar("2016-01-04")] for s in "AAA BBB CCC".split()}, bad={"CCC"})
    p = pull.Puller(cl, RUN)
    p.run_unit("u", ["AAA", "BBB", "CCC"], "raw")
    assert p.journal.covered("u", "raw") and not p.journal.covered("u", "all") and not p.journal.covered("zzz", "raw")
    cl.fail = True
    p.run_unit("v", ["AAA"], "raw")  # failed unit is not covered
    assert not p.journal.covered("v", "raw")


def test_journal_add_after_half_written_line_survives_reload(tmp_path):
    p = tmp_path / "j.jsonl"
    p.write_text('{"unit_id": "a|raw", "status": "ok"}\n{"unit_id": "b|raw", "sta')  # killed mid-write
    j = pull.Journal(p)
    j.add({"unit_id": "c|raw", "status": "ok"})
    assert set(pull.Journal(p).latest) == {"a|raw", "c|raw"}


def test_compact_leaves_out_parts_the_journal_does_not_call_ok(data_dir):
    p = pull.Puller(StubClient({"AAA": [bar("2016-01-04")], "OLD": [bar("2016-01-04")]}), RUN)
    p.run_unit("good", ["AAA"], "raw")
    p.run_unit("stale", ["OLD"], "raw")
    p.journal.add({"unit_id": "stale|raw", "status": "failed"})  # journal says it did not finish, the part is still on disk
    assert compact.compact("main")["raw"]["rows"] == 1


def test_era_stats_signature_sees_same_rows_with_other_prices():
    d = date
    a = frame([("X", d(2020, 1, 2), 1, 1, 1, 1, 5, 1, 1)])
    b = frame([("X", d(2020, 1, 2), 2, 2, 2, 2, 5, 1, 2)])
    sa, sb = eras._era_stats(a, d(2020, 1, 1), d(2020, 2, 1)), eras._era_stats(b, d(2020, 1, 1), d(2020, 2, 1))
    assert sa["rows"] == sb["rows"] == 1 and sa["sig"] != sb["sig"]
