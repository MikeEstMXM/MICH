"""Yahoo's front-month series for the API: prices/front/<SYM>.json, the `front` block of a detail document, the nightly refresh. No network."""
import json

import pyarrow as pa
import pyarrow.parquet as pq
from test_prices_run import FakeClient, D, TODAY, env, go, status, tree, vendor  # noqa: F401  (env is a fixture)

from mich_futures.prices import run as prun
from mich_futures.yahoo.store import SCHEMA


def front_rows(sym, days, base=100.0, flags=None):
    flags = flags or {}
    return [{"our_symbol": sym, "yahoo_symbol": f"{sym}=F", "contract": f"{sym}=F", "expiry_month": "", "kind": "front", "date": d, "source": "yahoo",
             "open": base + i, "high": base + i, "low": base + i, "close": base + i, "volume": 5.0, "flag": flags.get(d, "")} for i, d in enumerate(days)]


def save_front(fut, rows, verification=None):
    ydir = fut / "yahoo"
    ydir.mkdir(exist_ok=True)
    pq.write_table(pa.table({f.name: [r.get(f.name) for r in rows] for f in SCHEMA}, schema=SCHEMA), ydir / "front_bars.parquet")
    (ydir / "markets.json").write_text(json.dumps({"verification": verification or {}}))


def front_file(fut, sym):
    return json.loads((fut / "prices" / "front" / f"{sym}.json").read_text())


def detail(fut, sym):
    board = json.loads((fut / "prices" / "board.json").read_text())
    return json.loads((fut / "prices" / board["version"] / f"{sym}.json").read_text())


DAYS = ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"]


def test_a_market_with_a_front_series_gets_a_file_and_its_detail_names_the_dates_and_the_others_say_null(env):
    fut, st = env
    save_front(fut, front_rows("ES", DAYS, 7000.0))
    go()
    f = front_file(fut, "ES")
    assert f == {"schema": 1, "symbol": "ES", "dates": DAYS, "close": [7000.0 + i for i in range(7)]}
    assert detail(fut, "ES")["front"] == {"first": "2026-12-15", "last": "2026-12-23"}
    assert detail(fut, "CL")["front"] is None and not (fut / "prices" / "front" / "CL.json").exists()
    assert (fut / "prices" / "front" / "ES.json").read_bytes() == json.dumps(f, separators=(",", ":")).encode()     # compact


def test_partial_bars_never_reach_the_file_and_a_date_has_one_close(env):
    fut, st = env
    rows = front_rows("ES", DAYS, 7000.0, flags={"2026-12-18": "partial", "2026-12-23": "partial,ohlc", "2026-12-21": "ohlc"})
    rows.append(dict(rows[0], close=9999.0))                                       # a second row for a date: the later one is the close
    save_front(fut, rows)
    go()
    f = front_file(fut, "ES")
    assert "2026-12-18" not in f["dates"] and "2026-12-23" not in f["dates"] and "2026-12-21" in f["dates"]       # other flags stay: only `partial` is a frozen snapshot
    assert f["dates"] == sorted(set(f["dates"])) and len(f["dates"]) == len(f["close"]) and f["close"][0] == 9999.0
    assert detail(fut, "ES")["front"] == {"first": "2026-12-15", "last": "2026-12-22"}


def test_a_market_whose_yahoo_mapping_is_a_mismatch_has_no_front_file(env):
    fut, st = env
    save_front(fut, front_rows("ES", DAYS) + front_rows("CL", DAYS, 80.0), {"CL": {"status": "mismatch"}, "ES": {"status": "confirmed"}})
    go()
    assert (fut / "prices" / "front" / "ES.json").exists() and not (fut / "prices" / "front" / "CL.json").exists()
    assert detail(fut, "CL")["front"] is None


def test_front_files_are_written_before_the_board_and_a_rerun_changes_nothing(env, monkeypatch):
    fut, st = env
    save_front(fut, front_rows("ES", DAYS))
    order = []
    real = prun.write_bytes
    monkeypatch.setattr(prun, "write_bytes", lambda path, data: order.append(path.parent.name + "/" + path.name) or real(path, data))
    go()
    assert order.index("front/ES.json") < order.index("prices/board.json") and order.index("front/ES.json") < order.index("prices/audit.json")
    first = tree(fut)
    go()
    assert tree(fut) == first and status(st)["files_changed"] == []


def test_the_front_info_is_part_of_the_version(env):
    fut, st = env
    save_front(fut, front_rows("ES", DAYS[:-1]))
    go()
    v1 = json.loads((fut / "prices" / "board.json").read_text())["version"]
    save_front(fut, front_rows("ES", DAYS))
    go()
    assert json.loads((fut / "prices" / "board.json").read_text())["version"] != v1


def test_a_market_that_lost_its_series_loses_its_file_after_the_board_says_so(env):
    fut, st = env
    save_front(fut, front_rows("ES", DAYS) + front_rows("NQ", DAYS, 25000.0))
    go()
    assert (fut / "prices" / "front" / "NQ.json").exists()
    save_front(fut, front_rows("ES", DAYS))
    go()
    assert not (fut / "prices" / "front" / "NQ.json").exists() and (fut / "prices" / "front" / "ES.json").exists()
    assert detail(fut, "NQ")["front"] is None and any("NQ.json removed" in c for c in status(st)["files_changed"])


def test_a_market_that_is_not_published_has_no_front_file(env):
    fut, st = env
    data = vendor()
    data["JB"] = []
    save_front(fut, front_rows("JB", DAYS) + front_rows("ES", DAYS))
    go(data=data)
    assert [p.name for p in (fut / "prices" / "front").iterdir()] == ["ES.json"]


def test_an_unreadable_front_file_keeps_the_files_served_and_warns(env):
    fut, st = env
    save_front(fut, front_rows("ES", DAYS))
    go()
    before = tree(fut)
    pq.write_table(pa.table({"nothing": [1]}), fut / "yahoo" / "front_bars.parquet")
    code, _ = go()
    assert code == 0 and any("front series not read" in w for w in status(st)["warnings"])
    assert {k: v for k, v in tree(fut).items() if k.startswith("prices/front/")} == {k: v for k, v in before.items() if k.startswith("prices/front/")}
    assert detail(fut, "ES")["front"] == {"first": "2026-12-15", "last": "2026-12-23"}


def test_no_yahoo_history_at_all_is_a_null_front_everywhere(env):
    fut, st = env
    go()
    assert detail(fut, "ES")["front"] is None and not (fut / "prices" / "front").exists()


# ---- the nightly refresh is a step of the main run only

def test_the_main_run_refreshes_the_front_series_before_the_build_and_only_for_held_markets(env):
    fut, st = env
    save_front(fut, front_rows("ES", DAYS[:-1]))
    asked = []

    def front(symbols):
        asked.append(symbols)
        save_front(fut, front_rows("ES", DAYS))                      # the refresh brings the newest bar
        return {"calls": 1, "markets": 1, "stopped": None}
    go(front=front)
    assert asked == [["ES", "CL", "NQ", "JB"]] and detail(fut, "ES")["front"]["last"] == "2026-12-23" and status(st)["yahoo_front"]["calls"] == 1
    asked.clear()
    go(front=front, only=["CL"])
    assert asked == [["CL"]]


def test_the_front_refresh_is_skipped_by_a_dry_run_no_backup_and_the_top_up(env):
    fut, st = env
    go()                                                             # a night, so a top-up has a market list
    asked = []

    def front(symbols):
        asked.append(symbols)
        return {"calls": 0}
    go(front=front, dry_run=True)
    go(front=front, use_backup=False)
    go(front=front, topup=True)
    assert asked == []


def test_a_failing_or_stopped_front_refresh_is_a_warning_and_never_fails_the_night(env, monkeypatch):
    fut, st = env
    save_front(fut, front_rows("ES", DAYS))
    code, _ = go(front=lambda symbols: {"calls": 3, "stopped": "rate limited (429)"})
    s = status(st)
    assert code == 0 and s["state"] == "warn" and any("front series refresh stopped (rate limited" in w for w in s["warnings"])
    assert detail(fut, "ES")["front"] is not None                    # the series held are used

    from mich_futures.yahoo import run as yrun
    monkeypatch.setattr(yrun, "refresh_front", lambda **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert prun.yahoo_front(["ES"]) == {"calls": 0, "error": "RuntimeError: boom"}                 # the wrapper never raises
    code, _ = go(front=prun.yahoo_front)
    assert code == 0 and any("boom" in w for w in status(st)["warnings"])
