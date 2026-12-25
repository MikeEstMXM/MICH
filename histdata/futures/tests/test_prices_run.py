"""The nightly price job end to end with a fake FinzData and scratch folders."""
import json
from datetime import date

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from _pricing import vendor_row, yrow

from mich_futures.prices import finz
from mich_futures.prices import run as prun
from mich_futures.prices import split as splitlib
from mich_futures.prices import store as storelib

TODAY = date(2026, 12, 24)
D = ["2026-12-21", "2026-12-22", "2026-12-23"]


def vendor():
    """Three markets, a few contracts each, three sessions. ES most active in March; CL has a contract that ended."""
    es = [vendor_row("ES", c, d, base + i, vol, 100) for c, base, vol in (("ESH27", 7400, 900), ("ESM27", 7450, 40)) for i, d in enumerate(D)]
    cl = [vendor_row("CL", c, d, base + i / 10, vol, 50) for c, base, vol in (("CLG27", 81, 700), ("CLH27", 80.5, 300)) for i, d in enumerate(D)]
    cl.append(vendor_row("CL", "CLF27", "2026-12-21", 82.0, 5, 5))                    # expired: no bar on the 22nd or 23rd
    nq = [vendor_row("NQ", "NQH27", d, 25000 + i, 100, 10) for i, d in enumerate(D)]
    return {"ES": es, "CL": cl, "NQ": nq}


def roots_for(data):
    return [{"root": r, "name": r, "last_date": max(x["date"][:10] for x in rows) if rows else "2026-02-06"} for r, rows in data.items()]


class FakeClient:
    def __init__(self, data, fail=(), limit_after=None, roots=None):
        self.data, self.fail, self.limit_after, self._roots = data, set(fail), limit_after, roots
        self.calls, self.remaining, self.asked, self.starts = 0, 900, [], {}

    def roots(self):
        self.calls += 1
        return self._roots if self._roots is not None else roots_for(self.data)

    def daily(self, root, start=None):
        if self.limit_after is not None and len(self.asked) >= self.limit_after:
            raise finz.FinzLimit("rate limited, retry after 3591s", 3591)
        self.asked.append(root)
        self.starts[root] = start
        self.calls += 1
        if root in self.fail:
            raise finz.FinzError(f"/v1/futures/daily: failed (HTTP 500)")
        return [r for r in self.data[root] if not start or r["date"][:10] >= start]


@pytest.fixture
def env(tmp_path, monkeypatch):
    fut, st = tmp_path / "fut", tmp_path / "status"
    fut.mkdir()
    monkeypatch.setenv("MICH_FUTURES_DIR", str(fut))
    monkeypatch.setenv("MICH_STATUS_DIR", str(st))
    monkeypatch.setenv("FINZDATA_ENV", str(tmp_path / "nokey.env"))
    pos = {"side": "long", "net_pct": 10.0, "percentile": 60, "report_date": "2026-12-21"}
    (fut / "sentiment.json").write_text(json.dumps({"markets": [{"symbol": "ES", "positioning": pos}, {"symbol": "CL", "positioning": None},
                                                                {"symbol": "NQ", "positioning": None}, {"symbol": "JB", "positioning": None}]}))
    return fut, st


def go(data=None, **kw):
    fc = kw.pop("client", None) or FakeClient(data or vendor())
    daily = kw.pop("daily", lambda group, active: {"calls": 0})   # never the real Yahoo
    front = kw.pop("front", lambda syms: {"calls": 0})
    return prun.run(today=kw.pop("today", TODAY), make_client=lambda: fc, daily=daily, front=front, **kw), fc


def status(st):
    return json.loads((st / "futures_prices.json").read_text())


def tree(fut):
    return {str(p.relative_to(fut)): p.read_bytes() for p in sorted((fut / "prices").rglob("*")) + sorted((fut / "finzdata").rglob("*")) if p.is_file()}


def test_a_night_writes_the_store_the_details_the_audit_and_the_board_and_a_status_file(env):
    fut, st = env
    code, fc = go()
    assert code == 0
    s = status(st)
    assert s["state"] in ("ok", "warn") and s["last_date"] == "2026-12-23" and s["markets"] == 3 and s["roots_fetched"] == 3 and s["new_bars"] == 16
    board = json.loads((fut / "prices" / "board.json").read_text())
    assert [m["symbol"] for m in board["markets"]][:2] == ["ES", "NQ"] and board["version"] == s["version"]
    es = next(m for m in board["markets"] if m["symbol"] == "ES")
    assert (es["contract"], es["price"], es["change"]) == ("ESH27", 7402, 1)
    detail = json.loads((fut / "prices" / board["version"] / "ES.json").read_text())
    assert detail["positioning"]["side"] == "long" and [e["contract"] for e in detail["expiries"]] == ["ESH27", "ESM27"]
    cl = json.loads((fut / "prices" / board["version"] / "CL.json").read_text())
    assert [e["contract"] for e in cl["expiries"]] == ["CLG27", "CLH27"]               # CLF27 stopped on the 21st: not live
    assert len(storelib.load(fut / "finzdata" / "contract_bars.parquet")) == 16
    assert (fut / "finzdata" / "roots.json").exists() and (fut / "prices" / "audit.json").exists()
    assert fc.asked == ["ES", "NQ", "CL"] and s["bytes"]["board"] > 0 and s["calls"] == 4


def test_a_second_run_on_the_same_data_changes_no_file(env):
    fut, st = env
    go()
    first = tree(fut)
    code, _ = go()
    assert code == 0 and tree(fut) == first
    assert status(st)["files_changed"] == [] and status(st)["new_bars"] == 0


def test_the_board_is_written_last(env, monkeypatch):
    fut, _ = env
    order = []
    real = prun.write_bytes
    monkeypatch.setattr(prun, "write_bytes", lambda path, data: order.append(path.name) or real(path, data))
    go()
    assert order[-2:] == ["board.json", "futures_prices.json"] and order.index("audit.json") < order.index("board.json")
    assert order.index("contract_bars.parquet") < order.index("board.json") and order.index("ES.json") < order.index("board.json")


def test_a_failed_run_keeps_the_last_good_output_and_exits_one(env):
    fut, st = env
    go()
    good = tree(fut)

    class Down(FakeClient):
        def roots(self):
            raise finz.FinzError("/v1/futures/roots: failed (HTTP 500)")
    code, _ = go(client=Down(vendor()))
    s = status(st)
    assert code == 1 and s["state"] == "failed" and "HTTP 500" in s["errors"][0] and tree(fut) == good
    assert s["last_date"] == "2026-12-23" and s["last_success_utc"]            # carried over from the good run


def test_a_rate_limit_halfway_publishes_what_arrived_and_warns(env):
    from datetime import datetime, timezone
    fut, st = env
    go()
    data = vendor()
    data["ES"] = [dict(r, date=r["date"].replace("12-23", "12-24")) if r["date"].startswith("2026-12-23") else r for r in data["ES"]]
    code, _ = go(client=FakeClient(data, limit_after=2))        # ES, NQ fetched (plan order); CL not
    s = status(st)
    assert code == 0 and s["state"] == "warn" and s["roots_fetched"] == 2 and s["behind"] == ["CL", "NQ"]     # NQ was asked and has no 24th: not current either
    assert any("rate limited after 2 markets" in w for w in s["warnings"])
    board = json.loads((fut / "prices" / "board.json").read_text())
    assert {m["symbol"]: m["date"] for m in board["markets"]}["CL"] == "2026-12-23"      # CL keeps its last bars


def test_nothing_fetched_is_a_failed_run_and_writes_no_bars(env):
    fut, st = env
    code, _ = go(client=FakeClient(vendor(), fail={"ES", "CL", "NQ"}))
    assert code == 1 and "refusing to publish" in status(st)["errors"][0] and not (fut / "prices").exists() and not (fut / "finzdata" / "contract_bars.parquet").exists()


def test_most_markets_erroring_is_a_failed_run_and_writes_no_bars(env):
    fut, st = env
    code, _ = go(client=FakeClient(vendor(), fail={"ES", "CL"}))                      # two of three markets error: the vendor is broken
    assert code == 1 and "answered usably" in status(st)["errors"][0] and not (fut / "prices").exists()


def test_a_rate_limited_night_publishes_what_arrived_even_if_it_is_little(env):
    from datetime import datetime, timezone
    fut, st = env
    code, fc = go(client=FakeClient(vendor(), limit_after=1), now=datetime(2026, 12, 25, 6, 30, tzinfo=timezone.utc))
    s = status(st)
    assert code == 0 and s["state"] == "warn" and s["roots_fetched"] == 1 and s["finz_blocked_until_utc"] == "2026-12-25T07:29:51Z"
    assert [m["symbol"] for m in json.loads((fut / "prices" / "board.json").read_text())["markets"]] == ["ES"]


def test_a_market_that_errors_is_skipped_and_the_others_go_on(env):
    fut, st = env
    code, fc = go(client=FakeClient(vendor(), fail={"CL"}))
    s = status(st)
    assert code == 0 and fc.asked == ["ES", "NQ", "CL"] and s["roots_fetched"] == 2 and any(w.startswith("CL:") for w in s["warnings"])


def test_a_vendor_window_that_ends_before_our_stored_data_is_refused(env):
    fut, st = env
    go()
    good = tree(fut)
    old = {k: [dict(r, date=r["date"].replace("12-23", "12-19").replace("12-22", "12-18").replace("12-21", "12-17")) for r in v] for k, v in vendor().items()}
    code, _ = go(client=FakeClient(old))
    assert code == 1 and "older than the ones we hold" in status(st)["errors"][0] and tree(fut) == good


def test_preliminary_bars_are_replaced_the_next_night_and_a_correction_is_reported(env):
    fut, st = env
    data = vendor()
    for r in data["ES"]:
        if r["date"].startswith("2026-12-23"):
            r["status"] = "preliminary"
    go(data=data)
    first = json.loads((fut / "prices" / "board.json").read_text())["version"]
    nxt = vendor()
    for r in nxt["ES"]:
        if r["contract"] == "ESH27" and r["date"].startswith("2026-12-23"):
            r["close"] = r["open"] = r["high"] = r["low"] = 7403.25
    go(data=nxt)
    board = json.loads((fut / "prices" / "board.json").read_text())
    assert board["version"] != first and next(m for m in board["markets"] if m["symbol"] == "ES")["price"] == 7403.25
    assert status(st)["finalised_bars"] == 2
    # a vendor correction of a FINAL bar is reported
    fix = vendor()
    for r in fix["ES"]:
        if r["contract"] == "ESH27" and r["date"].startswith("2026-12-23"):
            r["close"] = r["open"] = r["high"] = r["low"] = 7403.25
    for r in fix["ES"]:
        if r["contract"] == "ESH27" and r["date"].startswith("2026-12-21"):
            r["close"] = 7399.0
    go(data=fix)
    s = status(st)
    assert s["revised_bars"] == 1 and any("corrected by the vendor" in w for w in s["warnings"])


def test_a_market_the_vendor_does_not_serve_or_that_has_ended_is_named_not_published(env):
    fut, st = env
    data = vendor()
    data["JB"] = []
    code, fc = go(data=data)
    s = status(st)
    assert code == 0 and "JB" not in fc.asked and any("no live FinzData market for: JB" in w for w in s["warnings"])
    assert "JB" not in {m["symbol"] for m in json.loads((fut / "prices" / "board.json").read_text())["markets"]}


def test_a_new_vendor_market_we_did_not_hold_is_added(env):
    fut, st = env
    data = vendor()
    data["XYZ"] = [vendor_row("XYZ", "XYZH27", d, 10 + i, 5, 5) for i, d in enumerate(D)]
    go(data=data)
    board = json.loads((fut / "prices" / "board.json").read_text())
    assert {"symbol": "XYZ", "name": "XYZ"} == {k: next(m for m in board["markets"] if m["symbol"] == "XYZ")[k] for k in ("symbol", "name")}
    assert any("added: XYZ" in w for w in status(st)["warnings"])


def test_the_yahoo_daily_update_wrapper_never_raises(monkeypatch):
    from mich_futures.yahoo import daily as ydaily

    def boom(group, active):
        raise RuntimeError("Yahoo is down")
    monkeypatch.setattr(ydaily, "run", boom)
    assert prun.yahoo_daily(["ES"], {}) == {"calls": 0, "error": "RuntimeError: Yahoo is down"}


def test_the_yahoo_daily_update_is_not_asked_when_nothing_is_in_the_yahoo_group_or_with_no_backup_or_in_a_dry_run(env):
    fut, st = env
    asked = []

    def daily(group, active):
        asked.append(group)
        return {"calls": 0}
    go(daily=daily)                                                               # no Yahoo history yet: nobody is in the group
    go(daily=daily, use_backup=False)
    go(daily=daily, dry_run=True)
    assert asked == [] and status(st)["groups"]["yahoo"] == 0


def _yahoo_file(ydir, rows, verification):
    from mich_futures.yahoo.store import SCHEMA
    pq.write_table(pa.table({f.name: [r.get(f.name) for r in rows] for f in SCHEMA}, schema=SCHEMA), ydir / "contract_bars.parquet")
    (ydir / "markets.json").write_text(json.dumps({"verification": {k: {"status": v} for k, v in verification.items()}}))


def test_yahoo_history_is_merged_where_it_agrees_and_conflicts_are_audited(env):
    fut, st = env
    ydir = fut / "yahoo"
    ydir.mkdir()
    rows = [yrow(sym="ES", contract="ESH27", month="2027-03", d=d, close=c) for d, c in
            (("2026-12-17", 7390.0), ("2026-12-18", 7391.0), ("2026-12-21", 7400.0), ("2026-12-22", 7401.0), ("2026-12-23", 7402.0))]
    from mich_futures.yahoo.store import SCHEMA
    pq.write_table(pa.table({f.name: [r.get(f.name) for r in rows] for f in SCHEMA}, schema=SCHEMA), ydir / "contract_bars.parquet")
    (ydir / "markets.json").write_text(json.dumps({"verification": {"ES": {"status": "confirmed"}}}))
    go()
    board = json.loads((fut / "prices" / "board.json").read_text())
    detail = json.loads((fut / "prices" / board["version"] / "ES.json").read_text())
    assert detail["history"]["dates"][:2] == ["2026-12-17", "2026-12-18"] and len(detail["history"]["dates"]) == 5
    audit = json.loads((fut / "prices" / "audit.json").read_text())
    assert audit["sources"]["ES"] == ["finzdata", "yahoo"] and audit["sources"]["CL"] == ["finzdata"] and audit["conflict_count"] == 0


def test_old_version_folders_are_pruned_but_the_newest_stay(env):
    fut, _ = env
    for n in range(6):
        data = vendor()
        data["ES"][0]["close"] = data["ES"][0]["open"] = data["ES"][0]["high"] = data["ES"][0]["low"] = 7400.0 + n
        go(data=data)
    dirs = [p for p in (fut / "prices").iterdir() if p.is_dir()]
    assert len(dirs) == prun.KEEP_VERSIONS
    assert json.loads((fut / "prices" / "board.json").read_text())["version"] in {p.name for p in dirs}


def test_dry_run_writes_nothing(env):
    fut, st = env
    code, _ = go(dry_run=True)
    assert code == 0 and not (fut / "prices").exists() and not (fut / "finzdata").exists() and [p.name for p in st.iterdir()] == ["futures_prices.lock"]


def test_a_second_run_at_the_same_time_exits_quietly(env, capsys):
    import fcntl
    fut, st = env
    st.mkdir()
    lock = open(st / "futures_prices.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    code, fc = go()
    assert code == 0 and fc.asked == [] and "another futures price run" in capsys.readouterr().out
    lock.close()


def test_the_key_never_reaches_the_status_the_log_or_the_output(env, tmp_path, monkeypatch, capsys):
    fut, st = env
    (tmp_path / "key.env").write_text("FINZDATA_API_KEY=KEY-SECRET-123\n")
    monkeypatch.setenv("FINZDATA_ENV", str(tmp_path / "key.env"))
    seen = []

    class Opener:
        def __call__(self, url):
            seen.append(url)
            return 500, {}, b"KEY-SECRET-123"
    go(client=finz.Client(opener=Opener(), sleep=lambda s: None, clock=lambda: 0.0))
    blob = (st / "futures_prices.json").read_text() + capsys.readouterr().out + "".join(seen)
    assert "KEY-SECRET-123" not in blob and json.loads((st / "futures_prices.json").read_text())["state"] == "failed"


def test_session_gaps_name_a_market_that_missed_a_session_most_traded():
    def bars(days):
        return [{"date": d} for d in days]
    base = ["2026-12-21", "2026-12-22", "2026-12-23"]
    by = {f"M{i}": bars(base) for i in range(5)}
    by["GAP"] = bars(["2026-12-21", "2026-12-23"])
    assert prun.session_gaps(by) == {"GAP": ["2026-12-22"]}
    long = [f"2026-12-{d:02d}" for d in range(1, 15)]                       # 14 sessions; a gap in the oldest is not looked for
    by2 = {f"M{i}": bars(long) for i in range(5)}
    by2["OLD"] = bars(long[:1] + long[2:])
    by2["NEW"] = bars(long[:-3] + long[-2:])
    assert prun.session_gaps(by2) == {"NEW": ["2026-12-12"]}
    assert prun.session_gaps({"A": bars(base)}) == {}


def test_live_roots_drops_markets_whose_newest_bar_is_long_past():
    roots = [{"root": "ES", "last_date": "2026-12-23"}, {"root": "JB", "last_date": "2026-02-06"}, {"root": "NK", "last_date": "2022-12-07"},
             {"root": "X", "last_date": None}, {"root": "FDAX", "last_date": "2026-12-22"}]
    assert prun.live_roots(roots) == ["ES", "FDAX"]


def test_the_time_budget_stops_the_fetching_and_the_rest_keeps_its_last_bars(env):
    fut, st = env
    go()
    before = tree(fut)
    code, fc = go(budget_s=-1)                 # no time at all: nothing is asked; what is held is published again, unchanged
    assert code == 0 and fc.asked == [] and tree(fut) == before and any("time budget" in w for w in status(st)["warnings"])
    ticks = iter(range(0, 10000, 200))         # the start, then 200 s more at every check: the third market is past a 500 s budget
    code, fc = go(budget_s=500, clock=lambda: next(ticks))
    s = status(st)
    assert code == 0 and fc.asked == ["ES", "NQ"] and any("time budget" in w for w in s["warnings"]) and s["roots_fetched"] == 2


def test_validated_bars_are_kept_even_when_the_build_fails(env, monkeypatch):
    fut, st = env
    monkeypatch.setattr(prun.boardlib, "dumps", lambda doc: (_ for _ in ()).throw(ValueError("boom")))
    code, _ = go()
    assert code == 1 and "boom" in status(st)["errors"][0]
    assert len(storelib.load(fut / "finzdata" / "contract_bars.parquet")) == 16 and not (fut / "prices" / "board.json").exists()


def test_a_listing_without_a_root_or_with_a_timestamp_date_does_not_break_the_night(env):
    fut, st = env
    data = vendor()
    roots = roots_for(data) + [{"name": "no root"}, {"root": "BAD", "last_date": "soon"}, {"root": None, "last_date": "2026-12-23"}]
    roots[0]["last_date"] = "2026-12-23T00:00:00"
    code, fc = go(client=FakeClient(data, roots=roots))
    assert code == 0 and fc.asked == ["ES", "NQ", "CL"]


def test_a_broken_yahoo_file_never_stops_the_finzdata_prices(env):
    fut, st = env
    (fut / "yahoo").mkdir()
    pq.write_table(pa.table({"nothing": [1]}), fut / "yahoo" / "contract_bars.parquet")
    code, _ = go()
    s = status(st)
    assert code == 0 and s["markets"] == 3 and any("Yahoo history not used" in w for w in s["warnings"])


def test_markets_the_vendor_sent_only_part_of_one_day_for_keep_their_front_contract(env):
    fut, st = env
    go()
    data = vendor()
    data["ES"] = data["ES"] + [vendor_row("ES", "ESM27", "2026-12-24", 7460.0, 3, 0, "preliminary")]       # only a back month on the 24th
    go(data=data)
    board = json.loads((fut / "prices" / "board.json").read_text())
    es = next(m for m in board["markets"] if m["symbol"] == "ES")
    assert es["contract"] == "ESH27" and es["date"] == "2026-12-23"


def test_the_positioning_block_served_has_no_job_fields(env):
    fut, st = env
    go()
    board = json.loads((fut / "prices" / "board.json").read_text())
    d = json.loads((fut / "prices" / board["version"] / "ES.json").read_text())
    assert set(d["positioning"]) <= {"side", "net_pct", "percentile", "change_pts", "report_date", "participant"}


def test_a_market_we_already_hold_is_asked_for_only_its_last_week_and_a_new_one_for_everything(env):
    fut, st = env
    _, first = go()
    assert set(first.starts.values()) == {None}
    data = vendor()
    data["XYZ"] = [vendor_row("XYZ", "XYZH27", d, 10 + i, 5, 5) for i, d in enumerate(D)]
    _, second = go(data=data)
    assert second.starts["ES"] == "2026-12-16" and second.starts["XYZ"] is None
    assert prun.start_for(None) is None and prun.start_for("2026-12-23") == "2026-12-16"


def test_the_stalest_market_is_fetched_first_so_a_cut_short_night_does_not_starve_the_last_ones(env):
    fut, st = env
    from datetime import datetime, timezone
    go(client=FakeClient(vendor(), limit_after=2), now=datetime(2026, 12, 23, 6, 30, tzinfo=timezone.utc))               # ES and NQ arrive, CL does not
    _, fc = go(client=FakeClient(vendor(), limit_after=1), now=datetime(2026, 12, 24, 6, 30, tzinfo=timezone.utc))      # next night: CL has nothing stored, so it goes first
    assert fc.asked == ["CL"]
    assert splitlib.call_order(["ES", "ZC", "CL", "NQ"], splitlib.Groups(), {"ES": "2026-12-23", "ZC": "2026-12-20", "NQ": "2026-12-23"}) == ["CL", "ZC", "ES", "NQ"]


def test_a_rate_limit_block_is_remembered_and_the_next_run_does_not_call_during_it(env):
    from datetime import datetime, timezone
    fut, st = env
    t0 = datetime(2026, 12, 24, 22, 1, tzinfo=timezone.utc)
    code, _ = go(client=FakeClient(vendor(), limit_after=0), now=t0)
    s = status(st)
    assert code == 0 and s["finz_blocked_until_utc"] == "2026-12-24T23:00:51Z"       # refused on the first market: a warn, not a failure
    fc = FakeClient(vendor())
    code, _ = go(client=fc, now=datetime(2026, 12, 24, 22, 30, tzinfo=timezone.utc))
    assert code == 0 and fc.calls == 0 and "blocked this key until 2026-12-24T23:00:51Z" in status(st)["note"]
    code, fc2 = go(client=FakeClient(vendor()), now=datetime(2026, 12, 24, 23, 2, tzinfo=timezone.utc))
    assert code == 0 and status(st)["finz_blocked_until_utc"] is None and "note" not in status(st)


def test_a_main_run_inside_a_block_warns_and_keeps_the_last_status_block_and_every_file(env, capsys):
    from datetime import datetime, timezone
    fut, st = env
    code, _ = go(now=datetime(2026, 12, 24, 6, 30, tzinfo=timezone.utc))                     # a good night
    assert code == 0
    good = status(st)
    assert good["state"] in ("ok", "warn") and good["markets_current"] == 3 and good["newest_session"] == "2026-12-23"
    prun._remember_block(st / "futures_prices.json", "2026-12-24T09:00:00Z")                  # a hand run earned a block afterwards
    files = tree(fut)
    capsys.readouterr()
    def never():
        raise AssertionError("a client was built during a block")
    code = prun.run(today=TODAY, make_client=never, now=datetime(2026, 12, 24, 8, 0, tzinfo=timezone.utc))
    s = status(st)
    assert code == 0 and tree(fut) == files
    assert {k: v for k, v in s.items() if k != "note"} == {**good, "finz_blocked_until_utc": "2026-12-24T09:00:00Z"}       # nothing else touched
    assert "blocked this key until 2026-12-24T09:00:00Z" in s["note"] and s["note"].startswith("20")
    out = capsys.readouterr().out
    assert "WARN" in out and "blocked this key until 2026-12-24T09:00:00Z" in out and "FAILED" not in out


def test_a_top_up_after_the_block_drops_the_skip_note(env):
    from datetime import datetime, timezone
    fut, st = env
    go(now=datetime(2026, 12, 24, 6, 30, tzinfo=timezone.utc))
    prun._remember_block(st / "futures_prices.json", "2026-12-24T09:00:00Z")
    go(now=datetime(2026, 12, 24, 8, 0, tzinfo=timezone.utc))
    assert "note" in status(st)
    fc = FakeClient(vendor())
    prun.run(today=TODAY, topup=True, make_client=lambda: fc, now=datetime(2026, 12, 24, 10, 35, tzinfo=timezone.utc))
    assert fc.calls == 0 and "note" not in status(st)                       # every market current: a quiet top-up, which clears the note


def test_a_skipped_main_run_that_is_a_dry_run_writes_nothing(env):
    from datetime import datetime, timezone
    fut, st = env
    st.mkdir()
    (st / "futures_prices.json").write_text(json.dumps({"state": "ok", "finz_blocked_until_utc": "2026-12-24T09:00:00Z"}))
    before = (st / "futures_prices.json").read_bytes()
    code, fc = go(dry_run=True, now=datetime(2026, 12, 24, 8, 0, tzinfo=timezone.utc))
    assert code == 0 and fc.calls == 0 and (st / "futures_prices.json").read_bytes() == before


def test_a_429_on_the_first_market_after_the_list_is_a_warn_too(env):
    from datetime import datetime, timezone
    fut, st = env
    fc = FakeClient(vendor(), limit_after=0)
    code, _ = go(client=fc, now=datetime(2026, 12, 24, 6, 30, tzinfo=timezone.utc))
    s = status(st)
    assert code == 0 and fc.asked == [] and s["finz_blocked_until_utc"] == "2026-12-24T07:29:51Z" and "first market" in s["note"]
    assert not (fut / "prices").exists()


def test_a_rate_limit_on_the_market_list_is_remembered_too(env):
    from datetime import datetime, timezone

    class Blocked(FakeClient):
        def roots(self):
            raise finz.FinzLimit("rate limited, retry after 3521s", 3521)
    fut, st = env
    code, _ = go(client=Blocked(vendor()), now=datetime(2026, 12, 24, 22, 1, tzinfo=timezone.utc))
    s = status(st)
    assert code == 0 and s["finz_blocked_until_utc"] == "2026-12-24T22:59:41Z" and "first call" in s["note"]


def test_a_market_that_keeps_failing_goes_to_the_back_and_cannot_stop_every_night(env):
    fut, st = env
    syms = [f"A{i}" for i in range(5)] + [f"M{i}" for i in range(10)]
    data = {s: [vendor_row(s, f"{s}H27", d, 10 + i, 5, 5) for i, d in enumerate(D)] for s in syms}
    bad = set(syms[:5])
    code, fc = go(client=FakeClient(data, fail=bad))
    assert code == 1 and fc.asked == syms[:5]                              # first night: nothing stored, the failers come first and stop the run
    code, fc = go(client=FakeClient(data, fail=bad))
    assert code == 0 and fc.asked[:10] == syms[5:] and set(fc.asked[10:]) == bad     # second night: healthy markets first, failers last


def test_nights_with_no_new_session_rotate_through_the_markets(env):
    from datetime import datetime, timezone
    fut, st = env
    go(now=datetime(2026, 12, 23, 6, 30, tzinfo=timezone.utc), today=date(2026, 12, 24))
    asked = []
    for day in (25, 26, 27):
        _, fc = go(client=FakeClient(vendor(), limit_after=1), now=datetime(2026, 12, day, 6, 30, tzinfo=timezone.utc), today=date(2026, 12, day))
        asked += fc.asked
    assert sorted(asked) == ["CL", "ES", "NQ"]


def test_a_block_is_written_to_the_status_file_the_moment_it_is_learned(env, monkeypatch):
    from datetime import datetime, timezone
    fut, st = env
    monkeypatch.setattr(prun.storelib, "merge", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))      # the process dies right after the 429
    with pytest.raises(KeyboardInterrupt):
        go(client=FakeClient(vendor(), limit_after=2), now=datetime(2026, 12, 24, 22, 1, tzinfo=timezone.utc))
    assert json.loads((st / "futures_prices.json").read_text())["finz_blocked_until_utc"] == "2026-12-24T23:00:51Z"


@pytest.mark.parametrize("junk", [5, "garbage", ["x"], None, "2026-12-24 23:00"])
def test_a_status_file_with_nonsense_for_the_block_never_stops_the_night(env, junk):
    fut, st = env
    st.mkdir()
    (st / "futures_prices.json").write_text(json.dumps({"finz_blocked_until_utc": junk}))
    code, _ = go()
    assert code == 0 and status(st)["finz_blocked_until_utc"] is None


@pytest.mark.parametrize("text", ["null", "[]", "7", "{broken"])
def test_a_status_file_that_is_not_an_object_is_ignored(env, text):
    fut, st = env
    st.mkdir()
    (st / "futures_prices.json").write_text(text)
    code, _ = go()
    assert code == 0


def test_a_dry_run_that_earns_a_block_remembers_it(env):
    from datetime import datetime, timezone
    fut, st = env
    code, _ = go(client=FakeClient(vendor(), limit_after=0), dry_run=True, now=datetime(2026, 12, 24, 22, 1, tzinfo=timezone.utc))
    assert code == 0 and json.loads((st / "futures_prices.json").read_text()) == {"finz_blocked_until_utc": "2026-12-24T23:00:51Z"}


def test_an_absurd_retry_after_is_clamped_to_a_day(env):
    from datetime import datetime, timezone

    class Huge(FakeClient):
        def roots(self):
            raise finz.FinzLimit("rate limited", 10 ** 20)
    fut, st = env
    code, _ = go(client=Huge(vendor()), now=datetime(2026, 12, 24, 22, 1, tzinfo=timezone.utc))
    assert code == 0 and status(st)["finz_blocked_until_utc"] == "2026-12-25T22:01:00Z"


def test_a_night_where_the_vendor_changes_many_final_bars_is_refused_and_stores_nothing(env):
    fut, st = env
    bars = {"ES": [vendor_row("ES", f"ES{m}27", d, 7000 + i, 50, 100) for m in "HMUZ" for i, d in enumerate(D)]}
    data = {"ES": bars["ES"], "NQ": [vendor_row("NQ", "NQH27", d, 20000, 5, 5) for d in D]}
    go(data=data)
    good = tree(fut)
    glitch = {k: [dict(r, close=r["close"] * 2, open=r["open"] * 2, high=r["high"] * 2, low=r["low"] * 2) for r in v] for k, v in data.items()}
    glitch["ES"] = glitch["ES"] * 1
    big = {"ES": [vendor_row("ES", f"ES{m}{y}", d, 7000 + i, 50, 100) for m in "HMUZ" for y in (27, 28, 29, 30, 31, 32) for i, d in enumerate(D)], "NQ": data["NQ"]}
    go(data=big)
    good = tree(fut)
    code, _ = go(data={k: [dict(r, close=r["close"] * 2) for r in v] for k, v in big.items()})
    assert code == 1 and "looks like a glitch" in status(st)["errors"][0] and tree(fut) == good


def test_one_market_behind_its_own_stored_bars_is_a_warning_not_a_refusal(env):
    fut, st = env
    go()
    data = vendor()
    data["NQ"] = [r for r in data["NQ"] if not r["date"].startswith("2026-12-23")]          # NQ's newest bar is a day older than what we hold
    code, _ = go(data=data)
    assert code == 0 and any("older than ours for: NQ" in w for w in status(st)["warnings"])


def test_served_documents_carry_no_source_or_state_fields(env):
    fut, st = env
    go()
    board = json.loads((fut / "prices" / "board.json").read_text())
    d = json.loads((fut / "prices" / board["version"] / "ES.json").read_text())
    assert all(set(e) == {"contract", "expiry", "price", "date", "change", "change_pct", "volume", "open_interest"} for e in d["expiries"])


def test_the_fetch_state_is_dated_not_timed_so_a_rerun_the_same_day_changes_no_file(env):
    fut, st = env
    go()
    state = json.loads((fut / "finzdata" / "fetch_state.json").read_text())
    assert state["markets"]["ES"] == {"date": "2026-12-24", "failed": False}
