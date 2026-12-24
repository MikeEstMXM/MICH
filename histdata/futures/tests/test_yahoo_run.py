"""The Yahoo run end to end with a fake Yahoo: discovery, resuming, rate limits, files written."""
import json
from datetime import datetime, timezone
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
