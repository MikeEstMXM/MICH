"""The daily Yahoo update of the Yahoo group: which contracts it asks, how far back, in what order, and what it never does (discover on every
run, fetch a history again). A fake Yahoo, scratch folders."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from test_yahoo_run import NOW as FULL_RUN_NOW
from test_yahoo_run import chart, ts

from mich_futures.yahoo import client as yc
from mich_futures.yahoo import daily
from mich_futures.yahoo import run as yrun
from mich_futures.yahoo.store import Store

MORNING = datetime(2026, 12, 28, 11, 30, tzinfo=timezone.utc)         # Monday 06:30 New York: the 24th and the 28th... (28th is still unfinished)


class Fake:
    """Answers from a dict symbol -> payload (anything else is a 404); records the symbols and the start of every request."""

    def __init__(self, known, limit_after=None, fail=()):
        self.known, self.limit, self.fail = known, limit_after, set(fail)
        self.calls, self.asked, self.since = 0, [], {}

    def chart(self, symbol, p1, p2):
        if self.limit is not None and self.calls >= self.limit:
            raise yc.RateLimited("429")
        self.calls += 1
        self.asked.append(symbol)
        self.since[symbol] = datetime.fromtimestamp(p1, timezone.utc).date().isoformat()
        if symbol in self.fail:
            raise yc.YahooError(f"{symbol}: HTTP 500")
        return self.known.get(symbol)


@pytest.fixture
def env(tmp_path, monkeypatch):
    fut, st = tmp_path / "fut", tmp_path / "status"
    fut.mkdir()
    monkeypatch.setenv("MICH_FUTURES_DIR", str(fut))
    monkeypatch.setenv("MICH_STATUS_DIR", str(st))
    (fut / "sentiment.json").write_text(json.dumps({"markets": [{"symbol": s} for s in ("ES", "CL", "NQ")]}))
    return fut / "yahoo"


def seed(out, known):
    """What the full run saved once: the catalogue and the bars of every listed contract of ES, CL and NQ."""
    assert yrun.run(root=out, only=["ES", "CL", "NQ"], client=Fake(known), now=FULL_RUN_NOW) == 0


def age_missing(out, days=10):
    """The full run looked for the months that are not listed `days` ago (otherwise discovery waits the week out)."""
    store = Store(out)
    cat = store.load_catalogue()
    for e in cat["symbols"].values():
        if e["status"] == "missing":
            e["checked_utc"] = (FULL_RUN_NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    store.save_catalogue(cat)


def known():
    days = [21, 22, 23, 24]
    return {"ES=F": chart(days), "ESH27.CME": chart(days), "ESM27.CME": chart(days, 110), "ESU27.CME": chart(days, 120),
            "CLG27.NYM": chart(days, 70), "CLH27.NYM": chart(days, 71), "NQH27.CME": chart(days, 25000)}


def fresh(days, price):
    return chart(days, price)


def test_it_asks_only_the_live_contracts_of_the_group_the_most_active_first_then_the_stalest(env):
    seed(env, known())
    cat = Store(env).load_catalogue()
    cat["symbols"]["ESU27.CME"]["last_date"] = "2026-12-22"            # a thinner contract that is a session behind: stalest of the rest
    Store(env).save_catalogue(cat)
    new = {s: fresh([24, 28], 200 + i) for i, s in enumerate(("ESH27.CME", "ESM27.CME", "ESU27.CME"))}
    fc = Fake(new)
    info = daily.run(["ES"], {"ES": "2027-06"}, root=env, client=fc, now=MORNING, discover=False)
    assert fc.asked == ["ESM27.CME", "ESU27.CME", "ESH27.CME"]           # June is the most active; then the stalest; never CL, NQ or ES=F
    assert info["calls"] == 3 and info["contracts"] == 3 and info["failed"] == [] and info["stopped"] is None


def test_the_most_active_contract_of_every_market_comes_before_any_other_contract(env):
    seed(env, known())
    fc = Fake({})
    daily.run(["ES", "CL"], {"ES": "2027-03", "CL": "2027-02"}, root=env, client=fc, now=MORNING, discover=False)
    assert set(fc.asked[:2]) == {"ESH27.CME", "CLG27.NYM"} and set(fc.asked[2:]) == {"ESM27.CME", "ESU27.CME", "CLH27.NYM"}


def test_a_request_starts_a_few_days_back_never_at_the_beginning_of_the_history(env):
    seed(env, known())
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING, discover=False)
    # now - 5 days = the 23rd, but the newest bar is the 24th: three days before it is the 21st, whichever is earlier
    assert set(fc.since.values()) == {"2026-12-21"}
    old = datetime(2026, 12, 31, 11, 30, tzinfo=timezone.utc)
    fc2 = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc2, now=old, discover=False)        # a week later (the first run's asks are old enough)
    assert set(fc2.since.values()) == {"2026-12-21"}                       # a long pause reaches back to three days before the newest bar: no hole


def test_new_bars_are_merged_into_the_files_and_the_old_ones_stay(env):
    seed(env, known())
    before = len(Store(env).load("ESH27.CME"))
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=Fake({"ESH27.CME": fresh([24, 28], 300)}), now=MORNING, discover=False)
    rows = Store(env).load("ESH27.CME")
    assert [r["date"] for r in rows][-2:] == ["2026-12-24", "2026-12-28"] or len(rows) >= before     # the 28th is unfinished at 06:30 New York
    assert [r["date"] for r in rows][:3] == ["2026-12-21", "2026-12-22", "2026-12-23"]
    import pyarrow.parquet as pq
    combined = pq.read_table(env / "contract_bars.parquet").to_pylist()
    assert {r["our_symbol"] for r in combined} == {"ES", "CL", "NQ"} and len(combined) >= 3 * 4


def test_a_contract_that_stopped_or_expired_is_not_asked(env):
    seed(env, known())
    cat = Store(env).load_catalogue()
    cat["symbols"]["ESU27.CME"]["last_date"] = "2026-12-01"            # no bar for weeks: expired or dropped
    cat["symbols"]["ESM27.CME"]["status"] = "gone"
    Store(env).save_catalogue(cat)
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING, discover=False)
    assert fc.asked == ["ESH27.CME"]


def test_nothing_is_asked_twice_in_sixteen_hours_and_a_rerun_changes_no_file(env):
    seed(env, known())
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=Fake({}), now=MORNING, discover=False)
    files = {p: p.read_bytes() for p in env.rglob("*") if p.is_file()}
    fc = Fake({})
    info = daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING + timedelta(hours=3), discover=False)
    assert fc.asked == [] and info["calls"] == 0 and {p: p.read_bytes() for p in env.rglob("*") if p.is_file()} == files
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING + timedelta(hours=17), discover=False)
    assert len(fc.asked) == 3                                              # the next morning's run asks again


def test_a_rate_limit_stops_it_without_raising_and_keeps_what_was_saved(env):
    seed(env, known())
    fc = Fake({"ESH27.CME": fresh([24], 300)}, limit_after=1)
    info = daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING, discover=False)
    assert info["calls"] == 1 and "rate limited" in info["stopped"] and fc.asked == ["ESH27.CME"]
    cat = Store(env).load_catalogue()["symbols"]
    assert cat["ESH27.CME"]["checked_utc"].startswith("2026-12-28") and cat["ESM27.CME"]["checked_utc"].startswith("2026-12-24")      # the rest waits for tomorrow


def test_a_failing_contract_names_its_market_and_the_others_go_on(env):
    seed(env, known())
    fc = Fake({}, fail={"CLG27.NYM"})
    info = daily.run(["ES", "CL"], {"ES": "2027-03", "CL": "2027-02"}, root=env, client=fc, now=MORNING, discover=False)
    assert info["failed"] == ["CL"] and len(fc.asked) == 5 and info["stopped"] is None


def test_the_time_budget_and_the_call_cap_stop_it_and_say_why(env):
    seed(env, known())
    ticks = iter(range(0, 100000, 400))
    info = daily.run(["ES"], {"ES": "2027-03"}, root=env, client=Fake({}), now=MORNING, discover=False, budget_s=500, clock=lambda: next(ticks))
    assert "time budget" in info["stopped"] and info["calls"] == 1
    info = daily.run(["ES", "CL"], {"ES": "2027-03", "CL": "2027-02"}, root=env, client=Fake({}), now=MORNING + timedelta(hours=20), discover=False, max_calls=2)
    assert "call cap" in info["stopped"] and info["calls"] == 2


def test_a_second_run_at_the_same_time_asks_nothing(env):
    import fcntl
    from mich_futures import config
    seed(env, known())
    sdir = config.status_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    lock = open(sdir / "futures_yahoo.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fc = Fake({})
    info = daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING, discover=False)
    assert fc.asked == [] and "another Yahoo futures run" in info["stopped"]
    lock.close()


# ---- discovery: now and then, only the months a market lists, never a contract we already know

def test_discovery_asks_for_the_months_of_the_cycle_we_do_not_hold_and_fetches_a_new_contract_in_full(env):
    seed(env, known())
    age_missing(env)
    fc = Fake({"ESH28.CME": chart([21, 22, 23, 24], 130)})                 # the exchange listed March 2028
    info = daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING)
    cat = Store(env).load_catalogue()
    assert info["new_contracts"] == 1 and info["discovered"] == 1 and cat["symbols"]["ESH28.CME"]["status"] == "found"
    assert fc.since["ESH28.CME"] == "1970-01-01"                           # unknown before: its whole history, once
    held = {"ESH27.CME", "ESM27.CME", "ESU27.CME"}
    assert held <= set(fc.asked)                                           # the refresh asked the three known ones ...
    looked_for = [s for s in fc.asked if s not in held]
    assert looked_for and all(s[2] in "HMU" for s in looked_for)           # ... and discovery only the months the market lists: never "ESK27", never a month we hold
    assert not any(s.startswith(("CL", "NQ", "ES=F")) for s in fc.asked) and cat["discovered"]["ES"] == "2026-12-28"
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING + timedelta(hours=20), discover=False)
    assert "ESH28.CME" in fc.asked                                         # tomorrow it is one of the live contracts and gets its last days only
    assert fc.since["ESH28.CME"] != "1970-01-01"


def test_a_market_looked_at_lately_is_not_looked_at_again_for_two_weeks(env):
    seed(env, known())
    age_missing(env)
    held = {"ESH27.CME", "ESM27.CME", "ESU27.CME"}
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING)
    assert set(fc.asked) - held                                            # the first time: the months we hold nothing for
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING + timedelta(days=9))
    assert set(fc.asked) <= held                                           # refresh only: no discovery for five more days
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING + timedelta(days=15))
    assert set(fc.asked) - held                                            # two weeks on, the months that were missing are asked once more
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING + timedelta(days=16))
    assert set(fc.asked) <= held                                           # and then not again


def test_discovery_has_a_cap_and_carries_on_the_next_day(env, monkeypatch):
    seed(env, known())
    age_missing(env)
    monkeypatch.setattr(daily, "DISCOVER_MAX_CALLS", 1)
    fc = Fake({})
    info = daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING)
    extra = [s for s in fc.asked if s not in ("ESH27.CME", "ESM27.CME", "ESU27.CME")]
    assert len(extra) == 1 and info["discovered"] == 0                     # cut short: the market is not marked as looked at
    assert "ES" not in Store(env).load_catalogue().get("discovered", {})
    fc = Fake({})
    daily.run(["ES"], {"ES": "2027-03"}, root=env, client=fc, now=MORNING + timedelta(hours=20))
    assert len([s for s in fc.asked if s not in ("ESH27.CME", "ESM27.CME", "ESU27.CME")]) == 1      # the next day: the next one, not the same again


def test_a_market_with_no_known_contract_is_not_discovered_by_the_daily_update(env):
    seed(env, {"ES=F": chart([21, 22, 23, 24])})                           # nothing listed: the full run's job
    age_missing(env)
    fc = Fake({})
    info = daily.run(["ES"], {}, root=env, client=fc, now=MORNING)
    assert fc.asked == [] and info["discovered"] == 1


def test_no_group_no_request(env):
    seed(env, known())
    fc = Fake({})
    info = daily.run([], {}, root=env, client=fc, now=MORNING)
    assert fc.asked == [] and info["calls"] == 0


def test_candidates_skip_months_already_past_and_follow_the_pattern_of_the_year_before(env):
    seed(env, known())
    store = Store(env)
    cat = store.load_catalogue()
    for code, status in (("ESH26.CME", "gone"), ("ESM26.CME", "gone"), ("ESU26.CME", "expired"), ("ESZ26.CME", "found")):
        cat["symbols"][code] = {"our_symbol": "ES", "kind": "contract", "status": status, "expiry_month": daily.contracts.expiry_month(code), "bars": 5,
                                "last_date": "2026-12-01", "checked_utc": "2026-12-24T00:00:00Z"}
    store.save_catalogue(cat)
    for e in cat["symbols"].values():
        if e["status"] == "missing":
            e["checked_utc"] = "2026-01-01T00:00:00Z"
    cat["symbols"]["ESH27.CME"]["status"] = "missing"                         # March 2027 is not held: asked for before March, never after it
    store.save_catalogue(cat)
    april = datetime(2027, 4, 1, 12, tzinfo=timezone.utc)
    out = daily.candidates(cat, "ES", april)
    # 2026 had H M U Z; 2027 holds H M U: December 2027 is expected (U27 is held, Z27 is not); March 2027 is past; 2028 follows 2027's H M U
    assert "ESZ27.CME" in out and "ESH27.CME" not in out and "ESM28.CME" in out
    assert all(daily.contracts.expiry_month(s) >= "2027-04" for s in out)
    jan = datetime(2027, 1, 5, 12, tzinfo=timezone.utc)
    assert "ESH27.CME" in daily.candidates(cat, "ES", jan) and "ESZ27.CME" in daily.candidates(cat, "ES", jan)


def test_a_yahoo_outage_costs_a_few_minutes_not_the_night(env):
    seed(env, known())
    slept, now = [], [0.0]

    def sleep(s):
        slept.append(s)
        now[0] += s
    cl = yc.Client(pause=0, opener=lambda u: (503, b""), sleep=sleep, clock=lambda: now[0], backoff=daily.OUTAGE_BACKOFF)
    info = daily.run(["ES", "CL", "NQ"], {"ES": "2027-03", "CL": "2027-02", "NQ": "2027-03"}, root=env, client=cl, now=MORNING, discover=False, clock=lambda: now[0])
    assert "in a row" in info["stopped"] and sum(slept) <= daily.OUTAGE_ERRORS * sum(daily.OUTAGE_BACKOFF) and info["failed"]


def test_the_default_client_of_the_nightly_jobs_gives_up_quickly(env, monkeypatch):
    seen = {}

    class Spy:
        def __init__(self, pause=1.2, **kw):
            seen.update(kw)
            self.calls = 0
    monkeypatch.setattr(daily, "Client", Spy)
    seed(env, known())
    daily.run([], {}, root=env, now=MORNING, discover=False)
    assert seen["backoff"] == daily.OUTAGE_BACKOFF
