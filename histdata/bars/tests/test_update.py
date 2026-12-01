"""Daily update tests: no network. The client is a fake Alpaca that serves bars, calendar, assets and corporate actions from dicts."""
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pandas as pd
import pyarrow.parquet as pq
import pytest

from mich_bars import config, store, symbols, update, update_checks as chk
from mich_bars.client import AlpacaError
from mich_bars.pull import bars_to_frame, state_dir

CAL = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02"]


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("MICH_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MICH_EXTRA_SYMBOLS", str(tmp_path / "extra_symbols.csv"))   # never the real list
    return tmp_path


def bar(day, c=10.0, v=1000):
    return {"t": f"{day}T05:00:00Z", "o": c, "h": c + 0.5, "l": c - 0.5, "c": c, "v": v, "n": 10, "vw": c}


def series(symbol_days: dict[str, dict[str, float]], vol=1000):
    return {s: [bar(d, c, vol if c else 0) for d, c in days.items()] for s, days in symbol_days.items()}


class FakeAlpaca:
    """bars[adjustment][symbol] = list of bars. Serves only the requested symbols and date range."""

    def __init__(self, bars, actions=None, assets=None, fail_bars=False):
        self.bars, self.actions, self.fail_bars = bars, actions or {}, fail_bars
        self.assets = assets or ["AAA", "BBB", "CCC"]
        self.stats = {"network_calls": 0, "cache_hits": 0, "retries": 0, "429": 0}
        self.bar_calls = []

    def get_bars(self, syms, start, end, *, adjustment="raw", **kw):
        self.bar_calls.append((tuple(syms), start, end, adjustment))
        if self.fail_bars:
            raise AlpacaError(None, "GET failed after 6 attempts: HTTP 500")
        out = {s: [b for b in self.bars[adjustment].get(s, []) if start <= b["t"][:10] <= end] for s in syms}
        return SimpleNamespace(bars={s: v for s, v in out.items() if v}, pages=1, cached_pages=0)

    def get_ok(self, path, params=None, **kw):
        if path == "/v2/calendar":
            return SimpleNamespace(body=[{"date": d, "open": "09:30", "close": "13:00" if d == "2026-11-27" else "16:00", "settlement_date": d} for d in CAL])
        if path == "/v2/assets":
            return SimpleNamespace(body=[{"symbol": s, "exchange": "NASDAQ"} for s in self.assets])
        if path == "/v1/corporate-actions":
            return SimpleNamespace(body={"corporate_actions": self.actions, "next_page_token": None})
        raise AssertionError(path)


def seed(raw_days, all_days=None):
    """Store bars in raw/all and an empty-ish plan + universe. Returns nothing; files in the data dir."""
    for adj, days in (("raw", raw_days), ("all", all_days or raw_days)):
        df = bars_to_frame(series(days))
        t = store.to_table(df)
        for L in sorted({s[:1] for s in days}):
            sub = t.filter(pa_equal(t, L))
            store.write_atomic(sub.sort_by(store.SORT), store.letter_file(adj, L))
    (config.bars_dir()).mkdir(parents=True, exist_ok=True)
    uni = pd.DataFrame([(s, "active", False, "common", "1", ["x"], "x") for s in raw_days],
                       columns=["symbol", "status", "terminal_delisting", "security_type", "cik", "sources", "symbol_basis"])
    (config.data_dir() / "universe").mkdir(parents=True, exist_ok=True)
    uni.to_parquet(config.data_dir() / "universe" / "universe.parquet", index=False)
    plan = symbols.build_symbol_table(uni, pd.DataFrame({"symbol": [], "exchange": [], "alpaca_status": []}))
    plan.to_parquet(symbols.manifest_path(), index=False)


def pa_equal(t, L):
    import pyarrow.compute as pc
    return pc.equal(store.first_letters(t), L)


STORED = {  # through 2026-11-25
    "AAA": {"2026-11-24": 10.0, "2026-11-25": 10.2},
    "BBB": {"2026-11-24": 20.0, "2026-11-25": 20.4},
    "CCC": {"2026-11-24": 5.0, "2026-11-25": 5.0},
}


def new_world():
    """Alpaca has two more sessions for everyone (raw == all, no actions)."""
    ext = {"AAA": {"2026-11-27": 10.4, "2026-11-30": 10.6}, "BBB": {"2026-11-27": 20.6, "2026-11-30": 20.8}, "CCC": {"2026-11-27": 5.0, "2026-11-30": 5.0}}
    full = {s: {**STORED[s], **ext[s]} for s in STORED}
    return {"raw": series(full), "all": series(full)}


def run(cl, today=date(2026, 12, 1), **kw):
    return update.run_update(today=today, client=cl, workers=1, **kw)


def mtimes():
    return {str(p): p.stat().st_mtime_ns for adj in ("raw", "all") for p in store.adj_dir(adj).glob("letter=*/*.parquet")}


# ---- the run -------------------------------------------------------------------------------------------------
def test_catch_up_appends_both_adjustments_and_moves_the_watermark(data_dir):
    seed(STORED)
    cl = FakeAlpaca(new_world())
    res = run(cl)
    assert res["sessions"] == ["2026-11-27", "2026-11-30"]
    assert res["rows_added"] == {"raw": 6, "all": 6}
    assert store.last_date("raw") == store.last_date("all") == date(2026, 11, 30)
    assert json.loads(update.state_path().read_text())["last_date"] == "2026-11-30"
    assert res["last_date"] == "2026-11-30" and res["sessions_behind"] == 0
    assert (config.bars_dir() / "calendar.parquet").exists()
    df = store.read_since("raw", date(2026, 11, 1))
    assert len(df) == 12 and not df.duplicated(["symbol", "date"]).any()


def test_rerun_changes_nothing_and_touches_no_file(data_dir):
    seed(STORED)
    cl = FakeAlpaca(new_world())
    run(cl)
    before = mtimes()
    state_before = update.state_path().read_text()
    calls = len(cl.bar_calls)
    res = run(cl)
    assert res["sessions"] == [] and res["rows_added"] == {"raw": 0, "all": 0}
    assert mtimes() == before and len(cl.bar_calls) == calls  # no pull at all when nothing is due
    assert json.loads(update.state_path().read_text())["last_date"] == json.loads(state_before)["last_date"]


def test_weekend_and_holiday_have_nothing_to_do(data_dir):
    seed({**STORED, "AAA": {"2026-11-24": 10.0, "2026-11-25": 10.2, "2026-11-27": 10.4}})
    # Saturday 28th: the last completed session is Friday the 27th, which is stored for AAA only... use full data
    seed({s: {**d, "2026-11-27": 1.0} for s, d in STORED.items()})
    res = run(FakeAlpaca(new_world()), today=date(2026, 11, 28))
    assert res["sessions"] == [] and res["expected_last_session"] == "2026-11-27"


def test_a_crash_before_the_state_is_saved_is_repaired_by_the_next_run(data_dir):
    seed(STORED)
    cl = FakeAlpaca(new_world())
    run(cl)
    update.state_path().write_text(json.dumps({"last_date": "2026-11-25", "actions_applied": {}}))  # state lags the data
    before = mtimes()
    res = run(cl)
    assert res["sessions"] == ["2026-11-27", "2026-11-30"] and res["rows_added"] == {"raw": 0, "all": 0}
    assert mtimes() == before  # re-pulled, found everything stored, rewrote nothing
    assert json.loads(update.state_path().read_text())["last_date"] == "2026-11-30"


def test_failed_call_writes_nothing(data_dir):
    seed(STORED)
    before = mtimes()
    with pytest.raises(update.UpdateError):
        run(FakeAlpaca(new_world(), fail_bars=True))
    assert mtimes() == before and store.last_date("raw") == date(2026, 11, 25)


def test_a_thin_session_is_a_failed_pull_not_data(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"] = {"AAA": w["raw"]["AAA"]}  # 11-27 and 11-30 have 1 bar against 3 stored the session before
    with pytest.raises(update.UpdateError, match="too few bars"):
        run(FakeAlpaca(w))
    assert store.last_date("raw") == date(2026, 11, 25)
    res = run(FakeAlpaca(w), force=True)
    assert res["rows_added"]["raw"] == 2 and any("forced" in x for x in res["warnings"])


def test_split_repulls_all_history_once_and_flags_nothing(data_dir):
    seed(STORED)
    w = new_world()
    # BBB reverse split 1:5 effective 11-30: raw jumps x5, all history is divided... (here: adjusted history x1 after rebasing)
    raw = {d: c for d, c in {"2026-11-24": 20.0, "2026-11-25": 20.4, "2026-11-27": 20.6, "2026-11-30": 104.0}.items()}
    w["raw"]["BBB"] = series({"BBB": raw})["BBB"]
    w["all"]["BBB"] = series({"BBB": {"2026-11-24": 100.0, "2026-11-25": 102.0, "2026-11-27": 103.0, "2026-11-30": 104.0}})["BBB"]
    act = {"reverse_splits": [{"id": "s1", "symbol": "BBB", "ex_date": "2026-11-30", "new_rate": 1, "old_rate": 5}]}
    cl = FakeAlpaca(w, actions=act)
    res = run(cl)
    assert res["all_repull"]["symbols"] == 1 and res["all_repull"]["reasons"]["actions"] == 1
    adj = store.rows_of("all", {"BBB"}, ["symbol", "date", "close"]).sort_values("date")
    assert list(adj["close"]) == [100.0, 102.0, 103.0, 104.0]            # history rebased
    assert list(store.rows_of("raw", {"BBB"}, ["symbol", "date", "close"]).sort_values("date")["close"]) == [20.0, 20.4, 20.6, 104.0]  # raw untouched
    assert not res["flag_counts"].get("unexplained_jump")                # the x5 jump is the announced split
    assert "s1" in json.loads(update.state_path().read_text())["actions_applied"]
    # tomorrow nothing is pending: no repull
    cl.bar_calls.clear()
    res2 = run(cl)
    assert res2["all_repull"]["symbols"] == 0 and cl.bar_calls == []


def test_split_not_yet_in_alpaca_adjusted_bars_is_retried(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"]["BBB"] = series({"BBB": {"2026-11-24": 20.0, "2026-11-25": 20.4, "2026-11-27": 20.6, "2026-11-30": 104.0}})["BBB"]
    w["all"]["BBB"] = series({"BBB": {"2026-11-24": 20.0, "2026-11-25": 20.4, "2026-11-27": 20.6, "2026-11-30": 104.0}})["BBB"]  # all not adjusted yet
    cl = FakeAlpaca(w, actions={"reverse_splits": [{"id": "s1", "symbol": "BBB", "ex_date": "2026-11-30", "new_rate": 1, "old_rate": 5}]})
    run(cl)
    assert "s1" not in json.loads(update.state_path().read_text())["actions_applied"]  # still pending
    w["all"]["BBB"] = series({"BBB": {"2026-11-24": 100.0, "2026-11-25": 102.0, "2026-11-27": 103.0, "2026-11-30": 104.0}})["BBB"]
    res = run(cl)  # later the same evening: Alpaca has caught up
    assert res["all_repull"]["symbols"] == 1
    assert "s1" in json.loads(update.state_path().read_text())["actions_applied"]


def test_unannounced_jump_is_flagged_and_its_all_history_repulled(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"]["CCC"] = series({"CCC": {**STORED["CCC"], "2026-11-27": 5.0, "2026-11-30": 25.0}})["CCC"]
    w["all"]["CCC"] = w["raw"]["CCC"]
    res = run(FakeAlpaca(w))
    assert res["flag_counts"]["unexplained_jump"] == 1 and res["all_repull"]["reasons"]["jumps"] == 1
    assert any("one-day price jumps" in x for x in res["warnings"])
    flags = pd.read_csv(update.daily_dir() / "flags_2026-11-30.csv")
    assert list(flags[flags.kind == "unexplained_jump"].symbol) == ["CCC"]


def test_all_ratio_moving_without_an_announcement_triggers_a_repull(data_dir):
    seed(STORED)
    w = new_world()
    # Alpaca booked a 10% dividend we were not told about: all history before it is 0.9x raw
    w["all"]["AAA"] = series({"AAA": {"2026-11-24": 9.0, "2026-11-25": 9.18, "2026-11-27": 10.4, "2026-11-30": 10.6}})["AAA"]
    res = run(FakeAlpaca(w))
    assert res["all_repull"]["reasons"]["ratio"] == 1 and res["flag_counts"]["all_revised"] == 1
    assert list(store.rows_of("all", {"AAA"}, ["symbol", "date", "close"]).sort_values("date")["close"]) == [9.0, 9.18, 10.4, 10.6]


def test_new_symbol_from_the_asset_list_is_pulled_and_added_to_the_plan(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"]["NEWB"] = series({"NEWB": {"2026-11-30": 12.0}})["NEWB"]
    w["all"]["NEWB"] = w["raw"]["NEWB"]
    res = run(FakeAlpaca(w, assets=["NEWB"]))
    assert res["info"]["new_symbols_in_plan"] == ["NEWB"] and res["flag_counts"]["new_symbol"] == 1
    assert "NEWB" in set(symbols.load_or_build()["symbol"]) and res["rows_added"]["raw"] == 7
    assert update.run_update(today=date(2026, 12, 1), client=FakeAlpaca(w, assets=["NEWB"]), workers=1)["rows_added"]["raw"] == 0


def test_rejected_symbol_is_dropped_and_reported(data_dir):
    seed(STORED)

    class Picky(FakeAlpaca):
        def get_bars(self, syms, start, end, **kw):
            if "BBB" in syms:
                raise AlpacaError(400, "invalid symbol")
            return super().get_bars(syms, start, end, **kw)

    res = run(Picky(new_world()), force=True)  # 2 of 3 symbols answer: below the bar-count check, which is not what is tested here
    assert any("rejected 1 symbols" in x for x in res["warnings"])
    assert res["rows_added"]["raw"] == 4  # AAA and CCC


def test_auth_wall_is_a_failure(data_dir):
    seed(STORED)

    class Walled(FakeAlpaca):
        def get_bars(self, *a, **k):
            raise AlpacaError(403, "forbidden")

    with pytest.raises(update.UpdateError, match="refused"):
        run(Walled(new_world()))


def test_second_update_cannot_run_at_the_same_time(data_dir):
    import fcntl
    seed(STORED)
    state_dir().mkdir(parents=True, exist_ok=True)
    with open(state_dir() / "daily.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        with pytest.raises(update.UpdateError, match="lock"):
            run(FakeAlpaca(new_world()))


def test_dry_run_writes_nothing(data_dir):
    seed(STORED)
    before = mtimes()
    res = run(FakeAlpaca(new_world()), dry_run=True)
    assert res["sessions"] == ["2026-11-27", "2026-11-30"] and mtimes() == before and not update.daily_dir().exists()


def test_bootstrap_treats_actions_already_ex_as_applied(data_dir):
    seed(STORED)
    acts = {"cash_dividends": [{"id": "old", "symbol": "AAA", "ex_date": "2026-11-20", "rate": 0.5},
                               {"id": "new", "symbol": "BBB", "ex_date": "2026-11-27", "rate": 0.4}]}
    res = run(FakeAlpaca(new_world(), actions=acts))
    assert res["actions"]["pending"] == 1  # only the one that went ex after the watermark (11-25)
    # the two-symbol world has no price step for BBB's dividend (0.4 on 20 = 2% but raw==all): Alpaca "not reflected" -> retried
    assert res["all_repull"]["symbols"] == 1


# ---- store ----------------------------------------------------------------------------------------------------
def test_append_keeps_stored_rows_and_counts_revisions(data_dir):
    seed(STORED)
    changed = bars_to_frame(series({"AAA": {"2026-11-25": 99.0, "2026-11-27": 10.4}}))
    r = store.append_rows("raw", store.to_table(changed))
    assert r["rows_added"] == 1 and r["revised"] == 1
    kept = store.rows_of("raw", {"AAA"}, ["symbol", "date", "close"]).sort_values("date")
    assert list(kept["close"]) == [10.0, 10.2, 10.4]


def test_replace_symbols_is_a_noop_when_content_is_the_same(data_dir):
    seed(STORED)
    same = store.to_table(bars_to_frame(series({"AAA": STORED["AAA"]})))
    before = mtimes()
    r = store.replace_symbols("all", same, {"AAA"})
    assert r["letters_written"] == [] and mtimes() == before
    r = store.replace_symbols("all", same, {"AAA", "ZZZ"})
    assert r["symbols_without_rows"] == ["ZZZ"]


def test_temp_files_never_match_the_parquet_glob(data_dir):
    seed(STORED)
    run(FakeAlpaca(new_world()))
    assert not list(config.bars_dir().rglob("*.tmp*"))


# ---- checks -----------------------------------------------------------------------------------------------------
def frame(rows):
    return pd.DataFrame(rows, columns=["symbol", "date", "open", "high", "low", "close", "volume", "trade_count", "vwap"])


def D(s):
    return date.fromisoformat(s)


def test_prior_state_counts_trailing_untraded_bars():
    recent = pd.DataFrame({"symbol": ["A"] * 4 + ["B"] * 2, "date": [D("2026-11-20") + timedelta(days=i) for i in range(4)] * 1 + [D("2026-11-20"), D("2026-11-21")],
                           "close": [1.0] * 6, "volume": [5, 0, 0, 0, 7, 8]})
    p = chk.prior_state(recent)
    assert p.loc["A", "zero_run"] == 3 and p.loc["B", "zero_run"] == 0 and p.loc["B", "last_volume"] == 8


def test_analyse_flags_jump_revival_new_and_stopped_but_not_a_split():
    prior = pd.DataFrame({"last_date": [D("2026-11-25")] * 4, "last_close": [10.0, 10.0, 4.0, 3.0], "last_volume": [100, 100, 0, 50],
                          "zero_run": [0, 0, 9, 0]}, index=pd.Index(["JMP", "SPL", "DORM", "GONE"], name="symbol"))
    new = frame([("JMP", D("2026-11-27"), 30, 31, 29, 30.0, 100, 1, 30), ("SPL", D("2026-11-27"), 50, 51, 49, 50.0, 100, 1, 50),
                 ("DORM", D("2026-11-27"), 40, 41, 39, 40.0, 100, 1, 40), ("NEW", D("2026-11-27"), 9, 10, 8, 9.0, 100, 1, 9),
                 ("GONE", D("2026-11-27"), 3, 3, 3, 3.0, 0, 0, 0)])
    out = chk.analyse(new, prior, {"SPL": {D("2026-11-27")}})
    kinds = {(f["kind"], f["symbol"]) for f in out["flags"]}
    assert ("unexplained_jump", "JMP") in kinds and ("unexplained_jump", "SPL") not in kinds
    assert ("unexplained_jump", "DORM") in kinds and ("revived_symbol", "DORM") in kinds
    assert ("new_symbol", "NEW") in kinds and ("stopped_trading", "GONE") in kinds
    assert out["counts"]["revived_symbol_big"] == 1


def test_bad_rows_are_flagged():
    prior = pd.DataFrame({"last_date": [D("2026-11-25")], "last_close": [10.0], "last_volume": [1], "zero_run": [0]}, index=pd.Index(["X"], name="symbol"))
    out = chk.analyse(frame([("X", D("2026-11-27"), 10, 9, 11, 10.0, 5, 1, 10)]), prior, {})  # high < low
    assert out["counts"]["bad_row"] == 1


def test_session_count_gate():
    assert chk.session_count_gate({D("2026-11-27"): 90, D("2026-11-30"): 95}, 100) == []
    assert len(chk.session_count_gate({D("2026-11-27"): 50}, 100)) == 1
    assert chk.session_count_gate({D("2026-11-27"): 50}, None) == []


def test_action_reflected():
    h = pd.DataFrame({"date": [D("2026-11-24"), D("2026-11-25"), D("2026-11-27")], "raw": [20.0, 20.0, 100.0], "adj": [100.0, 100.0, 100.0]})
    split = {"kind": "reverse_splits", "ex": D("2026-11-27"), "new_rate": 1, "old_rate": 5}
    assert update.action_reflected(split, h) is True
    fwd = {"kind": "forward_splits", "ex": D("2026-11-27"), "new_rate": 10, "old_rate": 1}
    hf = pd.DataFrame({"date": [D("2026-11-25"), D("2026-11-27")], "raw": [100.0, 10.0], "adj": [10.0, 10.0]})
    assert update.action_reflected(fwd, hf) is True and update.action_reflected(fwd, hf.assign(adj=hf.raw)) is False
    assert update.action_reflected(split, h.assign(adj=h.raw)) is False
    div = {"kind": "cash_dividends", "ex": D("2026-11-27"), "rate": 1.0}
    h2 = pd.DataFrame({"date": [D("2026-11-25"), D("2026-11-27")], "raw": [20.0, 19.0], "adj": [19.0, 19.0]})
    assert update.action_reflected(div, h2) is True and update.action_reflected(div, h2.assign(adj=h2.raw)) is False
    assert update.action_reflected({**div, "rate": 0.001}, h2) is None          # too small to see through rounding
    assert update.action_reflected(div, h2.iloc[:1]) is None                    # no bar on or after the ex date


# ---- found by the review of the first real run ----------------------------------------------------------------
def test_spin_offs_and_unit_splits_use_their_own_field_names():
    acts = {"spin_offs": [{"id": "so", "source_symbol": "AAA", "new_symbol": "NEWC", "ex_date": "2026-11-30"}],
            "unit_splits": [{"id": "us", "old_symbol": "UNIT", "new_symbol": "UNIT2", "effective_date": "2026-11-30"}],
            "forward_splits": [{"id": "fs", "symbol": "BBB", "ex_date": "2026-11-30", "new_rate": 2, "old_rate": 1}]}
    got = {(a["symbol"], a["kind"], a["id"]) for a in update.price_actions(acts, date(2026, 11, 1), date(2026, 12, 1))}
    assert got == {("AAA", "spin_offs", "so"), ("UNIT", "unit_splits", "us:UNIT"), ("UNIT2", "unit_splits", "us:UNIT2"), ("BBB", "forward_splits", "fs")}
    assert set(update.jump_exempt(acts, date(2026, 11, 1), date(2026, 12, 1))) == {"AAA", "UNIT", "UNIT2", "BBB"}


def test_an_action_on_a_symbol_raw_does_not_hold_never_creates_all_rows(data_dir):
    seed(STORED)
    w = new_world()
    w["all"]["ZZZ"] = series({"ZZZ": {"2026-11-24": 3.0, "2026-11-25": 3.0, "2026-11-27": 3.0, "2026-11-30": 3.0}})["ZZZ"]
    cl = FakeAlpaca(w, actions={"forward_splits": [{"id": "z1", "symbol": "ZZZ", "ex_date": "2026-11-30", "new_rate": 2, "old_rate": 1}]})
    res = run(cl)
    assert len(store.rows_of("all", {"ZZZ"}, ["symbol"])) == 0
    assert res["info"]["repull_not_in_raw"] == ["ZZZ"]


def test_replace_symbols_keeps_a_longer_stored_history(data_dir):
    seed(STORED)
    short = store.to_table(bars_to_frame(series({"AAA": {"2026-11-25": 1.0}, "BBB": {"2026-11-23": 1.0, "2026-11-24": 1.0}})))
    rp = store.replace_symbols("all", short, {"AAA", "BBB"})
    assert rp["kept_longer"] == ["AAA"] and rp["symbols_replaced"] == 1       # BBB's new history starts earlier: replaced
    assert len(store.rows_of("all", {"AAA"}, ["symbol"])) == 2


def test_after_a_crash_between_append_and_state_save_the_jump_is_still_flagged(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"]["AAA"] = series({"AAA": {"2026-11-24": 10.0, "2026-11-25": 10.2, "2026-11-27": 10.4, "2026-11-30": 52.0}})["AAA"]
    cl = FakeAlpaca(w)
    run(cl)
    update.state_path().write_text(json.dumps({"last_date": "2026-11-25", "actions_applied": {}}))   # the crash: data stored, state behind
    res = run(cl)
    assert res["flag_counts"].get("unexplained_jump") == 1


def test_raw_rows_without_adjusted_rows_get_a_full_all_repull(data_dir):
    seed(STORED)
    w = new_world()
    full_bbb = w["all"]["BBB"]
    w["all"]["BBB"] = [b for b in full_bbb if b["t"][:10] < "2026-11-27"]      # the window's adjusted rows are missing
    cl = FakeAlpaca(w)
    orig = cl.get_bars

    def get_bars(syms, start, end, *, adjustment="raw", **kw):
        if adjustment == "all" and start == "2016-01-04":                        # the window pull is short; the later full re-pull is complete
            w["all"]["BBB"] = full_bbb
        return orig(syms, start, end, adjustment=adjustment, **kw)
    cl.get_bars = get_bars
    res = run(cl)
    assert any("no adjusted bars" in x for x in res["warnings"])
    assert len(store.rows_of("all", {"BBB"}, ["symbol"])) == 4


def test_a_failed_repull_is_carried_to_the_next_run(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"]["AAA"] = series({"AAA": {"2026-11-24": 10.0, "2026-11-25": 10.2, "2026-11-27": 10.4, "2026-11-30": 52.0}})["AAA"]
    cl = FakeAlpaca(w)
    orig = cl.get_bars

    def flaky(syms, start, end, *, adjustment="raw", **kw):
        if adjustment == "all" and start == "2016-01-04":
            raise AlpacaError(None, "HTTP 500")
        return orig(syms, start, end, adjustment=adjustment, **kw)
    cl.get_bars = flaky
    with pytest.raises(update.UpdateError):
        run(cl)
    assert json.loads(update.state_path().read_text())["repull_pending"] == ["AAA"]
    cl.get_bars = orig
    res = run(cl)
    assert res["all_repull"]["symbols"] == 1 and json.loads(update.state_path().read_text())["repull_pending"] == []


def test_a_symbol_with_no_stored_bars_gets_its_history_back_to_the_start(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"]["NEWC"] = series({"NEWC": {"2026-11-23": 7.0, "2026-11-24": 7.0, "2026-11-25": 7.0, "2026-11-27": 7.0, "2026-11-30": 7.0}})["NEWC"]
    w["all"]["NEWC"] = w["raw"]["NEWC"]
    cl = FakeAlpaca(w, assets=["AAA", "BBB", "CCC", "NEWC"])
    res = run(cl)
    assert len(store.rows_of("raw", {"NEWC"}, ["symbol"])) == 5 and len(store.rows_of("all", {"NEWC"}, ["symbol"])) == 5
    assert res["info"]["backfill"]["asked"] == 1


def test_dry_run_does_not_even_save_the_calendar(data_dir):
    seed(STORED)
    run(FakeAlpaca(new_world()), dry_run=True)
    assert not (config.bars_dir() / "calendar.parquet").exists()


def test_extra_symbols_join_the_plan_and_get_their_full_history_even_on_a_day_with_no_session(data_dir, monkeypatch):
    seed(STORED)
    w = new_world()
    w["raw"]["NYSX"] = series({"NYSX": {"2026-11-23": 40.0, "2026-11-24": 41.0, "2026-11-25": 41.5, "2026-11-27": 42.0, "2026-11-30": 42.5}})["NYSX"]
    w["all"]["NYSX"] = [dict(b, c=b["c"] - 1) for b in w["raw"]["NYSX"]]
    cl = FakeAlpaca(w)
    run(cl)
    (data_dir / "extra_symbols.csv").write_text("symbol,reason,added\nNYSX,S&P 500 ex-member,2026-12-01\nNOPE,asked but Alpaca has none,2026-12-01\n")
    res = run(cl)                                         # nothing is due (same day) but the extra symbols are
    assert res["sessions"] == [] and res["info"]["backfill"]["asked"] == 2 and res["info"]["backfill"]["with_bars"] == 1
    assert res["info"]["backfill"]["no_bars"] == ["NOPE"] and res["rows_added"]["raw"] == 5 and res["rows_added"]["all"] == 5
    plan = symbols.load_or_build()
    assert plan.loc[plan.symbol == "NYSX", ["tier", "pull"]].iloc[0].tolist() == [5, True]
    assert list(store.rows_of("all", {"NYSX"}, ["symbol", "date", "close"]).sort_values("date")["close"])[0] == 39.0
    res3 = run(cl)                                        # NYSX is stored now; only the one without bars is asked again
    assert res3["info"]["backfill"]["asked"] == 1 and res3["rows_added"] == {"raw": 0, "all": 0}


def test_replace_does_not_bring_back_all_rows_for_days_raw_does_not_have(data_dir):
    seed(STORED)
    w = new_world()
    w["all"]["AAA"] = w["all"]["AAA"] + [bar("2026-12-02", 99.0)]   # a flat-filled day raw has no bar for
    act = {"cash_dividends": [{"id": "d1", "symbol": "AAA", "ex_date": "2026-11-30", "rate": 0.3}]}
    run(FakeAlpaca(w, actions=act))
    assert date(2026, 12, 2) not in set(store.rows_of("all", {"AAA"}, ["symbol", "date"])["date"])


def test_a_failed_backfill_of_a_new_symbol_is_retried_the_next_day(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"]["NEWC"] = series({"NEWC": {"2026-11-23": 7.0, "2026-11-24": 7.0, "2026-11-25": 7.0, "2026-11-27": 7.0, "2026-11-30": 7.0}})["NEWC"]
    w["all"]["NEWC"] = w["raw"]["NEWC"]
    cl = FakeAlpaca(w, assets=["AAA", "BBB", "CCC", "NEWC"])
    orig = cl.get_bars

    def flaky(syms, start, end, *, adjustment="raw", **kw):
        if start == "2016-01-04":
            raise AlpacaError(None, "HTTP 500")
        return orig(syms, start, end, adjustment=adjustment, **kw)
    cl.get_bars = flaky
    with pytest.raises(update.UpdateError):
        run(cl)
    assert len(store.rows_of("raw", {"NEWC"}, ["symbol"])) == 2                 # only the window made it
    cl.get_bars = orig
    res = run(cl, today=date(2026, 12, 1))
    assert len(store.rows_of("raw", {"NEWC"}, ["symbol"])) == 5 and res["info"]["backfill"]["asked"] == 1


def test_all_row_without_a_raw_bar_is_not_appended_in_the_window(data_dir):
    seed(STORED)
    w = new_world()
    w["raw"]["AAA"] = [b for b in w["raw"]["AAA"] if b["t"][:10] != "2026-11-30"]     # raw has no AAA bar on 11-30, `all` does
    res = run(FakeAlpaca(w), force=True)                                              # 2 of 3 bars: below the count gate, forced
    assert date(2026, 11, 30) not in set(store.rows_of("all", {"AAA"}, ["symbol", "date"])["date"])
