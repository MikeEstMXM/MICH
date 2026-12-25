"""The Yahoo run end to end with a fake Yahoo: discovery, resuming, rate limits, files written."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mich_futures.yahoo import client as yc
from mich_futures.yahoo import run as yrun
from mich_futures.yahoo.store import Store

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 24, 22, 30, tzinfo=timezone.utc)            # 17:30 New York on the 24th: that day's bar is final


def ts(y, m, d):
    return int(datetime(y, m, d, tzinfo=NY).timestamp())


def chart(days, price=100.0, today_bar=False):
    stamps = [ts(2026, 12, d) for d in days]
    close = [price + i for i in range(len(days))]
    q = {"open": close, "high": [c + 1 for c in close], "low": [c - 1 for c in close], "close": close, "volume": [10] * len(days)}
    return {"chart": {"result": [{"meta": {"symbol": "X", "currency": "USD", "exchangeName": "CME", "exchangeTimezoneName": "America/New_York",
                                          "longName": "A future", "firstTradeDate": ts(2026, 12, days[0])},
                                  "timestamp": stamps, "indicators": {"quote": [q]}}], "error": None}}


class FakeClient:
    """Answers from a dict symbol -> payload; anything else is a 404. Counts calls like the real client."""

    def __init__(self, known, rate_limit_after=None):
        self.known, self.calls, self.asked, self.limit = known, 0, [], rate_limit_after

    def chart(self, symbol, p1, p2):
        if self.limit is not None and self.calls >= self.limit:
            raise yc.RateLimited("429")
        self.calls += 1
        self.asked.append(symbol)
        return self.known.get(symbol)


@pytest.fixture
def env(tmp_path, monkeypatch):
    fut, st = tmp_path / "fut", tmp_path / "status"
    fut.mkdir()
    monkeypatch.setenv("MICH_FUTURES_DIR", str(fut))
    monkeypatch.setenv("MICH_STATUS_DIR", str(st))
    (fut / "sentiment.json").write_text(json.dumps({"markets": [{"symbol": s} for s in ("ES", "CL", "VX", "DX")]}))
    rows = {"symbol": ["ES"] * 3, "date": ["2026-12-21", "2026-12-22", "2026-12-23"], "close": [100.0, 101.0, 102.0], "g": [1.0] * 3}
    pq.write_table(pa.table(rows), fut / "bars.parquet")
    return fut / "yahoo", st


def known_es():
    return {"ES=F": chart([21, 22, 23, 24]), "ESH27.CME": chart([21, 22, 23, 24]), "ESM27.CME": chart([21, 22, 23, 24])}


def test_a_run_saves_the_front_series_and_every_listed_contract(env):
    out, st = env
    fc = FakeClient(known_es())
    assert yrun.run(root=out, only=["ES"], client=fc, now=NOW) == 0
    cat = Store(out).load_catalogue()["symbols"]
    assert {s for s, e in cat.items() if e["status"] == "found"} == {"ES=F", "ESH27.CME", "ESM27.CME"}
    assert cat["ESH27.CME"]["expiry_month"] == "2027-03" and cat["ESH27.CME"]["bars"] == 4        # the 24th is final after the close
    doc = json.loads((out / "markets.json").read_text())
    assert [c["symbol"] for c in doc["markets"]["ES"]["contracts"]] == ["ESH27.CME", "ESM27.CME"]
    assert doc["markets"]["ES"]["front"]["bars"] == 4
    assert doc["verification"]["ES"]["status"] in ("confirmed", "weak", "mismatch", "unchecked")
    assert (out / "contract_bars.parquet").exists() and (out / "front_bars.parquet").exists()
    assert json.loads((st / "futures_yahoo.json").read_text())["state"] == "ok"


def test_todays_bar_is_dropped_before_the_close(env):
    out, _ = env
    early = datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc)           # 10:00 New York
    yrun.run(root=out, only=["ES"], client=FakeClient(known_es()), now=early)
    rows = Store(out).load("ESH27.CME")
    assert [r["date"] for r in rows] == ["2026-12-21", "2026-12-22", "2026-12-23"]


def test_a_rerun_makes_no_requests_and_changes_no_file(env):
    out, _ = env
    yrun.run(root=out, only=["ES"], client=FakeClient(known_es()), now=NOW)
    files = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    fc = FakeClient(known_es())
    assert yrun.run(root=out, only=["ES"], client=fc, now=NOW) == 0
    # found symbols are refreshed only after --refresh-hours; missing contracts that already expired are never asked again;
    # missing future ones wait 7 days
    assert fc.asked == []
    assert {p: p.read_bytes() for p in out.rglob("*") if p.is_file() and p.name != "markets.json"} == \
        {p: b for p, b in files.items() if p.name != "markets.json"}


def test_a_refresh_after_the_window_asks_for_found_symbols_only(env):
    out, _ = env
    yrun.run(root=out, only=["ES"], client=FakeClient(known_es()), now=NOW)
    later = datetime(2026, 12, 25, 23, 0, tzinfo=timezone.utc)
    fc = FakeClient(known_es())
    yrun.run(root=out, only=["ES"], client=fc, now=later)
    assert sorted(fc.asked) == ["ES=F", "ESH27.CME", "ESM27.CME"]


def test_max_calls_stops_cleanly_and_the_next_run_carries_on(env):
    out, st = env
    fc = FakeClient(known_es())
    assert yrun.run(root=out, only=["ES"], max_calls=5, client=fc, now=NOW) == 0
    assert fc.calls == 5 and json.loads((st / "futures_yahoo.json").read_text())["state"] == "partial"
    fc2 = FakeClient(known_es())
    yrun.run(root=out, only=["ES"], client=fc2, now=NOW)
    assert not set(fc2.asked) & set(fc.asked)                # nothing asked twice
    cat = Store(out).load_catalogue()["symbols"]
    assert {"ES=F", "ESH27.CME", "ESM27.CME"} <= {s for s, e in cat.items() if e["status"] == "found"}
    assert json.loads((st / "futures_yahoo.json").read_text())["state"] == "ok"


def test_rate_limit_stops_the_run_keeps_what_was_saved_and_exits_1(env):
    out, st = env
    fc = FakeClient(known_es(), rate_limit_after=3)
    assert yrun.run(root=out, only=["ES"], client=fc, now=NOW) == 1
    assert json.loads((st / "futures_yahoo.json").read_text())["state"] == "failed"
    assert (out / "bars" / "ES=F.parquet").exists()                       # the front series came before the limit
    assert sorted(Store(out).load_catalogue()["symbols"]) == ["ES=F", "ESF26.CME", "ESG26.CME"]


def test_a_contract_that_disappears_is_marked_gone_and_its_bars_are_kept(env):
    out, _ = env
    yrun.run(root=out, only=["ES"], client=FakeClient(known_es()), now=NOW)
    gone = known_es()
    del gone["ESH27.CME"]
    yrun.run(root=out, only=["ES"], client=FakeClient(gone), now=datetime(2027, 3, 20, 23, 0, tzinfo=timezone.utc))
    e = Store(out).load_catalogue()["symbols"]["ESH27.CME"]
    assert e["status"] == "gone" and e["bars"] == 4
    assert len(Store(out).load("ESH27.CME")) == 4


def test_markets_yahoo_lacks_are_listed_and_only_held_markets_are_run(env):
    out, _ = env
    fc = FakeClient({})
    yrun.run(root=out, client=fc, now=NOW)
    assert not any(s.startswith(("MES", "NQ", "GC")) for s in fc.asked)           # not held in this fixture
    doc = json.loads((out / "markets.json").read_text())
    assert "VX" in doc["not_on_yahoo"] and "ES" not in doc["not_on_yahoo"]
    assert fc.asked[0] == "ES=F" and any(s.startswith("DXH") for s in fc.asked) and "DX=F" not in fc.asked    # DX: contracts only


def test_a_second_run_at_the_same_time_exits_quietly(env, capsys):
    import fcntl
    out, st = env
    st.mkdir(parents=True, exist_ok=True)
    with open(st / "futures_yahoo.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        assert yrun.run(root=out, client=FakeClient({}), now=NOW) == 0
    assert "another Yahoo futures run" in capsys.readouterr().out
    assert not out.exists()


def test_a_lone_404_on_the_front_series_or_an_unexpired_contract_is_a_blip(env):
    out, _ = env
    yrun.run(root=out, only=["ES"], client=FakeClient(known_es()), now=NOW)
    gone = known_es()
    del gone["ES=F"], gone["ESM27.CME"]
    day2 = datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc)                    # 21 h later: found symbols are due again
    yrun.run(root=out, only=["ES"], client=FakeClient(gone), now=day2)
    cat = Store(out).load_catalogue()["symbols"]
    assert cat["ES=F"]["status"] == "found" and cat["ESM27.CME"]["status"] == "found"      # not 'gone'
    fc = FakeClient(known_es())
    yrun.run(root=out, only=["ES"], client=fc, now=datetime(2026, 12, 28, 1, 0, tzinfo=timezone.utc))
    assert "ES=F" in fc.asked and "ESM27.CME" in fc.asked                                    # and they are asked again


def test_a_contract_with_no_new_bar_for_two_weeks_that_answers_404_is_gone(env):
    out, _ = env
    yrun.run(root=out, only=["ES"], client=FakeClient(known_es()), now=NOW)
    gone = known_es()
    del gone["ESH27.CME"]
    yrun.run(root=out, only=["ES"], client=FakeClient(gone), now=datetime(2027, 1, 12, 1, 0, tzinfo=timezone.utc))
    assert Store(out).load_catalogue()["symbols"]["ESH27.CME"]["status"] == "gone"


def test_an_error_keeps_the_symbols_earlier_status_and_the_run_goes_on(env):
    out, st = env

    class Flaky(FakeClient):
        def chart(self, symbol, p1, p2):
            if symbol == "ESH27.CME":
                self.calls += 1
                raise yc.YahooError("HTTP 500")
            return super().chart(symbol, p1, p2)

    yrun.run(root=out, only=["ES"], client=FakeClient(known_es()), now=NOW)
    yrun.run(root=out, only=["ES"], client=Flaky(known_es()), now=datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc))
    e = Store(out).load_catalogue()["symbols"]["ESH27.CME"]
    assert e["status"] == "found" and "HTTP 500" in e["last_error"] and e["bars"] == 4
    status = json.loads((st / "futures_yahoo.json").read_text())
    assert status["state"] == "warn" and any("HTTP 500" in x for x in status["errors"])


def test_a_run_where_every_request_fails_stops_after_a_few_and_exits_1(env):
    out, st = env

    class Blocked(FakeClient):
        def chart(self, symbol, p1, p2):
            self.calls += 1
            raise yc.YahooError("HTTP 403")

    fc = Blocked({})
    assert yrun.run(root=out, client=fc, now=NOW) == 1
    assert fc.calls == yrun.MAX_CONSECUTIVE_ERRORS
    status = json.loads((st / "futures_yahoo.json").read_text())
    assert status["state"] == "failed" and "in a row" in status["errors"][0]


def test_a_malformed_answer_marks_that_symbol_and_does_not_stop_the_run(env):
    out, st = env
    known = known_es()
    known["ESH27.CME"] = {"chart": {"result": [{"meta": {}, "timestamp": [None, "x"], "indicators": {"quote": [None]}}], "error": None}}
    assert yrun.run(root=out, only=["ES"], client=FakeClient(known), now=NOW) == 0
    cat = Store(out).load_catalogue()["symbols"]
    assert cat["ESM27.CME"]["status"] == "found" and cat["ESH27.CME"]["bars"] == 0


def test_a_run_on_some_markets_keeps_the_verification_of_the_others(env):
    out, _ = env
    yrun.run(root=out, client=FakeClient({"ES=F": chart([21, 22, 23]), "CL=F": chart([21, 22, 23])}), now=NOW)
    assert set(json.loads((out / "markets.json").read_text())["verification"]) == {"ES", "CL", "DX"}
    yrun.run(root=out, only=["ES"], client=FakeClient({}), now=NOW)
    assert set(json.loads((out / "markets.json").read_text())["verification"]) == {"ES", "CL", "DX"}


def test_a_rerun_later_that_learns_nothing_changes_no_file(env):
    out, _ = env
    yrun.run(root=out, only=["ES"], client=FakeClient(known_es()), now=NOW, refresh_hours=10_000)
    files = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in out.rglob("*") if p.is_file()}
    fc = FakeClient(known_es())
    yrun.run(root=out, only=["ES"], client=fc, now=datetime(2026, 12, 26, 3, 0, tzinfo=timezone.utc), refresh_hours=10_000)
    assert fc.asked == []
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in out.rglob("*") if p.is_file()} == files


def test_running_out_of_budget_before_the_front_series_is_partial(env):
    out, st = env
    yrun.run(root=out, only=["ES"], max_calls=0, client=FakeClient(known_es()), now=NOW)
    assert json.loads((st / "futures_yahoo.json").read_text())["state"] == "partial"


def test_scattered_errors_do_not_stop_the_run_only_a_streak_does(env):
    out, st = env

    class EveryOther(FakeClient):
        def chart(self, symbol, p1, p2):
            if len(self.asked) % 2:
                self.asked.append(symbol)
                self.calls += 1
                raise yc.YahooError("HTTP 500")
            return super().chart(symbol, p1, p2)

    fc = EveryOther(known_es())
    assert yrun.run(root=out, only=["ES"], client=fc, now=NOW) == 0
    assert fc.calls > 3 * yrun.MAX_CONSECUTIVE_ERRORS
    assert json.loads((st / "futures_yahoo.json").read_text())["state"] == "warn"


# ---- the nightly refresh of the front series (yrun.refresh_front)

LATER = datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc)                # 21 h after NOW: a found symbol is due again


class Recording(FakeClient):
    def __init__(self, known, **kw):
        super().__init__(known, **kw)
        self.since = {}

    def chart(self, symbol, p1, p2):
        self.since[symbol] = p1
        return super().chart(symbol, p1, p2)


def test_the_front_refresh_asks_only_for_the_last_days_and_keeps_every_older_bar(env):
    out, st = env
    yrun.run(root=out, only=["ES"], client=FakeClient({"ES=F": chart(list(range(1, 24)))}), now=NOW)        # 23 daily bars on file
    fc = Recording({"ES=F": chart([22, 23, 24], price=500.0)})
    info = yrun.refresh_front(root=out, only=["ES"], client=fc, now=LATER)
    assert info == {"calls": 1, "markets": 1, "stopped": None, "warnings": []}
    assert fc.since["ES=F"] == int((LATER - timedelta(days=yrun.FRONT_DAYS)).timestamp())
    rows = Store(out).load("ES=F")
    assert [r["date"][-2:] for r in rows][:3] == ["01", "02", "03"] and len(rows) == 24        # nothing older was lost
    assert [r["close"] for r in rows][-3:] == [500.0, 501.0, 502.0]                            # the days Yahoo sent again are replaced
    assert pq.read_table(out / "front_bars.parquet").num_rows == 24                            # the combined file follows


def test_after_a_long_pause_the_front_refresh_reaches_back_to_its_newest_bar_so_no_hole_is_left(env):
    out, _ = env
    yrun.run(root=out, only=["ES"], client=FakeClient({"ES=F": chart([21, 22, 23])}), now=NOW)             # newest bar: 2026-12-23
    fc = Recording({"ES=F": chart([22, 23])})
    yrun.refresh_front(root=out, only=["ES"], client=fc, now=datetime(2027, 2, 1, 1, 0, tzinfo=timezone.utc))
    assert fc.since["ES=F"] == int(datetime(2026, 12, 20, tzinfo=timezone.utc).timestamp())


def test_a_front_series_we_do_not_hold_yet_is_asked_for_in_full(env):
    out, _ = env
    fc = Recording({"ES=F": chart([21, 22, 23])})
    yrun.refresh_front(root=out, only=["ES"], client=fc, now=NOW)
    assert fc.since["ES=F"] == 0


def test_the_front_refresh_asks_the_front_series_only_of_markets_that_have_one_and_never_a_contract(env):
    out, _ = env
    fc = FakeClient({"ES=F": chart([22, 23]), "CL=F": chart([22, 23])})
    info = yrun.refresh_front(root=out, client=fc, now=NOW)
    assert sorted(fc.asked) == ["CL=F", "ES=F"] and info["markets"] == 2         # VX is not on Yahoo, DX has no `=F`; no ESH27 and the like


def test_the_front_refresh_is_due_after_twenty_hours_not_before(env):
    out, _ = env
    yrun.refresh_front(root=out, only=["ES"], client=FakeClient({"ES=F": chart([22, 23])}), now=NOW)
    fc = FakeClient({"ES=F": chart([22, 23])})
    assert yrun.refresh_front(root=out, only=["ES"], client=fc, now=NOW + timedelta(hours=3))["calls"] == 0
    assert yrun.refresh_front(root=out, only=["ES"], client=fc, now=LATER)["calls"] == 1


def test_the_least_recently_checked_market_goes_first_so_a_cut_short_night_carries_on(env):
    out, _ = env
    yrun.refresh_front(root=out, only=["ES"], client=FakeClient({"ES=F": chart([22, 23])}), now=NOW)
    fc = FakeClient({"ES=F": chart([22, 23]), "CL=F": chart([22, 23])})
    yrun.refresh_front(root=out, client=fc, now=LATER)
    assert fc.asked == ["CL=F", "ES=F"]                                           # CL was never asked: it goes before ES


def test_a_rate_limit_stops_the_front_refresh_without_raising_and_keeps_what_was_saved(env):
    out, st = env
    fc = FakeClient({"ES=F": chart([22, 23]), "CL=F": chart([22, 23])}, rate_limit_after=1)
    info = yrun.refresh_front(root=out, client=fc, now=NOW)
    assert fc.calls == 1 and "rate limited" in info["stopped"]                     # one call, then the first 429 ends it: no second try
    assert len(list((out / "bars").glob("*=F.parquet"))) == 1 and (out / "front_bars.parquet").exists()


def test_a_streak_of_failures_or_the_caps_stop_the_front_refresh_quietly(env, monkeypatch):
    out, _ = env
    monkeypatch.setattr(yrun, "MAX_CONSECUTIVE_ERRORS", 2)

    class Down(FakeClient):
        def chart(self, symbol, p1, p2):
            self.calls += 1
            raise yc.YahooError("HTTP 500")
    info = yrun.refresh_front(root=out, client=Down({}), now=NOW)
    assert "in a row" in info["stopped"]
    fc = FakeClient({"ES=F": chart([22, 23]), "CL=F": chart([22, 23])})
    assert "call cap of 1" in yrun.refresh_front(root=out, client=fc, now=LATER, max_calls=1)["stopped"] and fc.calls == 1
    ticks = iter([0, 0, 1000])
    fc = FakeClient({"ES=F": chart([22, 23]), "CL=F": chart([22, 23])})
    info = yrun.refresh_front(root=out, client=fc, now=LATER + timedelta(days=1), budget_s=500, clock=lambda: next(ticks))
    assert fc.calls == 1 and "time budget" in info["stopped"]


def test_a_front_refresh_while_another_yahoo_run_holds_the_lock_asks_nothing(env):
    import fcntl
    out, st = env
    st.mkdir(parents=True, exist_ok=True)
    with open(st / "futures_yahoo.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        fc = FakeClient({"ES=F": chart([22, 23])})
        info = yrun.refresh_front(root=out, client=fc, now=NOW)
    assert fc.calls == 0 and "another Yahoo" in info["stopped"]
