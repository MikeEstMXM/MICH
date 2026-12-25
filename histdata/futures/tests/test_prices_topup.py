"""The hourly top-up and the free-key allowance: `prices --topup`, `currency`, `order_calls`, and a simulated day against a vendor that models
the key as measured (a burst of ~115 calls, then 5 per clock hour, 429 with a Retry-After to the top of the hour). No network, a fake clock."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from _pricing import vendor_row

from mich_futures import nightly
from mich_futures.prices import finz
from mich_futures.prices import run as prun
from mich_futures.prices import store as storelib
from mich_futures.yahoo import markets as ymarkets

UTC = timezone.utc
OLD = ["2026-12-18", "2026-12-21", "2026-12-22"]
NEW = "2026-12-23"
CARRIED = sorted(ymarkets.YAHOO)                                           # 87 markets Yahoo can back up
LACKING = sorted(set(ymarkets.NOT_ON_YAHOO) - {"JB"})                      # 42 live markets only FinzData has (JB stopped in February)
LIVE = CARRIED + LACKING                                                   # 129


def market_rows(sym, days):
    return [vendor_row(sym, f"{sym}H27", d, 100 + i, 50, 10) for i, d in enumerate(days)]


def vendor_data(closed=()):
    """Every live market has OLD and NEW; a `closed` one has no bar on NEW (its exchange was shut); JB stopped long ago."""
    data = {s: market_rows(s, OLD if s in closed else OLD + [NEW]) for s in LIVE}
    data["JB"] = []
    return data


class Key:
    """The free key as measured. `burst` calls pass at once and use up that clock hour's allowance with them; every later clock hour
    allows `hourly` calls; the next is answered 429 with a Retry-After to the top of the hour (a refused call does not count)."""

    def __init__(self, data, burst, hourly=5):
        self.data, self.burst, self.hourly = data, burst, hourly
        self.now, self.hour, self.used = None, None, 0
        self.log = []                                                      # (time, what, passed)

    def hit(self, what):
        h = self.now.replace(minute=0, second=0, microsecond=0)
        if h != self.hour:
            self.hour, self.used = h, 0
        if self.burst > 0:
            self.burst -= 1
            if self.burst == 0:
                self.used = self.hourly
        elif self.used < self.hourly:
            self.used += 1
        else:
            self.log.append((self.now, what, False))
            raise finz.FinzLimit("rate limited", int((h + timedelta(hours=1) - self.now).total_seconds()))
        self.log.append((self.now, what, True))


class KeyClient:
    def __init__(self, key):
        self.key, self.calls, self.remaining = key, 0, None

    def roots(self):
        self.calls += 1
        self.key.hit("roots")
        return [{"root": r, "name": r, "last_date": max(x["date"][:10] for x in rows) if rows else "2026-02-06"} for r, rows in self.key.data.items()]

    def daily(self, root, start=None):
        self.calls += 1
        self.key.hit(root)
        return [r for r in self.key.data[root] if not start or r["date"][:10] >= start]


@pytest.fixture
def world(tmp_path, monkeypatch):
    fut, st = tmp_path / "fut", tmp_path / "status"
    fut.mkdir()
    monkeypatch.setenv("MICH_FUTURES_DIR", str(fut))
    monkeypatch.setenv("MICH_STATUS_DIR", str(st))
    monkeypatch.setenv("FINZDATA_ENV", str(tmp_path / "nokey.env"))
    (fut / "sentiment.json").write_text(json.dumps({"markets": [{"symbol": s, "positioning": None} for s in LIVE + ["JB"]]}))
    return fut, st


def at(h, m=30, day=24):
    return datetime(2026, 12, day, h, m, tzinfo=UTC)


class Backup:
    def __init__(self):
        self.asked = []

    def __call__(self, symbols):
        self.asked.append(symbols)
        return {"exit": 0}


def go(data, burst=0, topup=False, now=None, key=None, backup=None, **kw):
    """One run at `now` against the key; returns (exit code, the calls it made as (time, what, passed), the key)."""
    key = key or Key(data, burst)
    key.now = now
    n = len(key.log)
    code = prun.run(today=now.date(), now=now, topup=topup, make_client=lambda: KeyClient(key), backup=backup or Backup(),
                    front=lambda syms: {"calls": 0}, **kw)
    return code, key.log[n:], key


def status(st):
    return json.loads((st / "futures_prices.json").read_text())


def seed(world):
    """The night before: every market stored up to OLD[-1], with the market list, as after a main run with an open key."""
    code, _, _ = go(vendor_data_until_old(), burst=10_000, now=at(6, 30, 23))
    assert code == 0


def vendor_data_until_old():
    return {s: [r for r in rows if not r["date"].startswith(NEW)] for s, rows in vendor_data().items()}


def one_market_ahead(world, sym="FDAX"):
    """Only `sym` has the new session so far (a main run for that market alone): every other market is not current."""
    code, _, _ = go(vendor_data(), burst=1000, now=at(6, 30), only=[sym])
    assert code == 0


def stored_currency(fut):
    newest = {}
    for (sym, _, d) in storelib.load(fut / "finzdata" / "contract_bars.parquet"):
        newest[sym] = max(newest.get(sym, ""), d)
    roots = json.loads((fut / "finzdata" / "roots.json").read_text())["roots"]
    return prun.currency(newest, prun.live_roots(roots))


def tree(fut, *prefixes):
    return {str(p.relative_to(fut)): p.read_bytes() for p in sorted(fut.rglob("*")) if p.is_file() and str(p.relative_to(fut)).startswith(prefixes)}


# ---- the rule and the order

def test_the_current_rule_and_its_edges():
    newest = {"A": "2026-12-23", "B": "2026-12-23", "C": "2026-12-22", "ENDED": "2026-02-06"}
    # C has not got the newest session yet; ENDED is not in the live list; N was never held (no bar at all)
    assert prun.currency(newest, ["A", "B", "C", "N"]) == (["A", "B"], ["C", "N"], "2026-12-23")
    assert prun.currency({"A": "2026-12-22", "B": "2026-12-22"}, ["A", "B"]) == (["A", "B"], [], "2026-12-22")        # nothing new anywhere: all current
    assert prun.currency({}, ["A"]) == ([], ["A"], "")                                                               # an empty store: nobody is current
    assert prun.currency({"A": "2026-12-23"}, []) == ([], [], "2026-12-23")
    # the first market to get the next session makes every other one not current
    assert prun.currency({**newest, "C": "2026-12-23", "A": "2026-12-24"}, ["A", "B", "C"]) == (["A"], ["B", "C"], "2026-12-24")
    # a market that has ended decides nothing: it is only ever the oldest
    assert prun.currency({"A": "2026-12-23", "ENDED": "2026-01-02"}, ["A"]) == (["A"], [], "2026-12-23")


def test_markets_yahoo_cannot_back_up_are_asked_first_each_group_stalest_first():
    newest = {"ES": "2026-12-22", "ZC": "2026-12-20", "FDAX": "2026-12-22", "FGBL": "2026-12-21", "XXX": "2026-12-22"}     # XXX: no Yahoo root known
    assert prun.order_calls(["ES", "ZC", "FDAX", "FGBL", "XXX"], newest) == ["FGBL", "FDAX", "XXX", "ZC", "ES"]
    # asked today (top-up): behind the ones not yet asked today, inside the group
    tried = {"FGBL": {"date": "2026-12-24"}, "ZC": {"date": "2026-12-24"}}
    assert prun.order_calls(["ES", "ZC", "FDAX", "FGBL", "XXX"], newest, tried, "2026-12-24") == ["FDAX", "XXX", "FGBL", "ES", "ZC"]


# ---- one top-up

def test_while_blocked_a_top_up_asks_nothing_not_even_for_the_market_list(world, capsys):
    fut, st = world
    seed(world)
    _, calls, _ = go(vendor_data(), burst=0, now=at(6, 30))                      # the main run: roots + 4 markets, the fifth is refused: blocked until 07:00
    assert [ok for _, _, ok in calls] == [True] * 5 + [False] and status(st)["finz_blocked_until_utc"] == "2026-12-24T07:00:00Z"
    files, state = tree(fut), (st / "futures_prices.json").read_bytes()

    def never():
        raise AssertionError("a client was built during a block")
    assert prun.run(today=date(2026, 12, 24), now=at(6, 35), topup=True, make_client=never) == 0
    assert tree(fut) == files and (st / "futures_prices.json").read_bytes() == state and "blocked until 2026-12-24T07:00:00Z" in capsys.readouterr().out


def test_with_no_stored_market_list_a_top_up_asks_nothing(world, capsys):
    fut, st = world
    code, calls, _ = go(vendor_data(), burst=100, topup=True, now=at(7, 35))
    assert code == 0 and calls == [] and "no stored market list" in capsys.readouterr().out and not (fut / "prices").exists()


def test_when_every_market_is_current_a_top_up_makes_no_call_exits_zero_and_changes_only_the_currency_in_the_status(world, capsys):
    fut, st = world
    seed(world)
    files = tree(fut, "prices", "finzdata")
    code, calls, _ = go(vendor_data(), burst=100, topup=True, now=at(7, 35))
    assert code == 0 and calls == [] and "all 129 markets are current" in capsys.readouterr().out
    assert tree(fut, "prices", "finzdata") == files                              # no data file, not even the fetch state
    s = status(st)
    assert (s["markets_live"], s["markets_current"], s["markets_not_current"], s["newest_session"]) == (129, 129, [], "2026-12-22")
    state = (st / "futures_prices.json").read_bytes()
    go(vendor_data(), burst=100, topup=True, now=at(8, 35))
    assert (st / "futures_prices.json").read_bytes() == state                    # an hour later not even that changes


def test_a_top_up_asks_the_markets_not_current_yahoo_less_first_from_the_stored_list_and_publishes(world):
    fut, st = world
    seed(world)
    one_market_ahead(world)
    v0 = json.loads((fut / "prices" / "board.json").read_text())["version"]
    assert stored_currency(fut)[0] == ["FDAX"]
    code, calls, _ = go(vendor_data(), burst=1000, topup=True, now=at(7, 35))
    asked = [w for _, w, _ in calls]
    assert code == 0 and asked == prun.order(sorted(set(LACKING) - {"FDAX"}))[:5]       # five, Yahoo-less first, no call for the market list
    s = status(st)
    assert s["state"] == "ok" and s["mode"] == "topup" and s["new_bars"] == 5 and s["markets_current"] == 6
    assert json.loads((fut / "prices" / "board.json").read_text())["version"] != v0     # the board moves as bars arrive
    assert s["not_current_finz_only"] == [m for m in LACKING if m not in asked and m != "FDAX"] and s["behind"] == s["markets_not_current"]


def test_a_top_up_asks_at_most_five_stops_at_the_first_429_and_remembers_the_block(world):
    fut, st = world
    seed(world)
    one_market_ahead(world)
    key = Key(vendor_data(), 0)
    key.hour, key.used = at(7, 0), 3                                             # somebody used three of this hour's five
    code, calls, _ = go(vendor_data(), topup=True, now=at(7, 35), key=key)
    assert code == 0 and [ok for _, _, ok in calls] == [True, True, False]       # the third is refused: stop, no second try
    s = status(st)
    assert s["finz_blocked_until_utc"] == "2026-12-24T08:00:00Z" and s["new_bars"] == 2 and any("rate limited after 2 markets" in w for w in s["warnings"])
    _, again, _ = go(vendor_data(), burst=1000, topup=True, now=at(7, 50))
    assert again == []                                                           # the block is honoured at once


def test_a_top_up_refused_at_once_changes_no_data_file_and_remembers_the_block(world):
    fut, st = world
    seed(world)
    one_market_ahead(world)
    files = tree(fut, "prices", "finzdata")
    key = Key(vendor_data(), 0)
    key.hour, key.used = at(7, 0), key.hourly
    code, calls, _ = go(vendor_data(), topup=True, now=at(7, 35), key=key)
    assert code == 0 and [ok for _, _, ok in calls] == [False]
    assert tree(fut, "prices", "finzdata") == files
    s = status(st)
    assert s["finz_blocked_until_utc"] == "2026-12-24T08:00:00Z" and s["markets_current"] == 1


def test_a_top_up_that_brings_nothing_new_changes_no_data_file_and_the_next_one_asks_other_markets(world):
    fut, st = world
    seed(world)
    one_market_ahead(world)
    first = prun.order(sorted(set(LACKING) - {"FDAX"}))[:5]
    shut = vendor_data(closed=set(first))                                        # their exchanges were shut: no new bar
    files = tree(fut, "prices", "finzdata/contract_bars.parquet", "finzdata/roots.json")
    code, calls, _ = go(shut, burst=1000, topup=True, now=at(7, 35))
    assert [w for _, w, _ in calls] == first and tree(fut, "prices", "finzdata/contract_bars.parquet", "finzdata/roots.json") == files
    assert status(st)["new_bars"] == 0 and status(st)["markets_current"] == 1
    _, calls, _ = go(shut, burst=1000, topup=True, now=at(8, 35))
    assert not {w for _, w, _ in calls} & set(first)                             # the markets not yet asked today go first


def test_a_market_asked_twice_today_without_a_new_bar_is_left_alone_until_tomorrow(world):
    fut, st = world
    seed(world)
    data = vendor_data(closed={"FDAX"})
    key = Key(data, 10_000)
    go(data, now=at(6, 30), key=key)                                             # the main run: every market but FDAX gets the new session
    assert stored_currency(fut)[1] == ["FDAX"]
    assert [w for _, w, _ in go(data, topup=True, now=at(7, 35), key=key)[1]] == ["FDAX"]       # the second ask of the day
    assert go(data, topup=True, now=at(8, 35), key=key)[1] == []                 # and then it is left alone
    assert [w for _, w, _ in go(data, topup=True, now=at(0, 35, 25), key=key)[1]] == ["FDAX"]   # a new UTC day: two more


def test_a_market_never_held_is_not_current_and_an_ended_one_is_not_asked(world):
    fut, st = world
    seed(world)
    roots_path = fut / "finzdata" / "roots.json"
    roots = json.loads(roots_path.read_text())
    roots["roots"].append({"root": "NEWM", "name": "n", "last_date": "2026-12-22"})       # listed and live, no bar stored
    roots_path.write_text(json.dumps(roots))
    data = vendor_data()
    data["NEWM"] = market_rows("NEWM", OLD)
    code, calls, _ = go(data, burst=100, topup=True, now=at(7, 35))
    assert code == 0 and [w for _, w, _ in calls] == ["NEWM"]                    # JB (stopped in February) and the 129 current markets are left alone
    s = status(st)
    assert s["markets_live"] == 130 and "JB" not in s["markets_not_current"] and s["markets_not_current"] == []


def test_failing_calls_in_a_top_up_are_a_failed_run_not_a_quiet_one(world):
    fut, st = world
    seed(world)
    one_market_ahead(world)

    class Down(KeyClient):
        def daily(self, root, start=None):
            self.calls += 1
            raise finz.FinzError("/v1/futures/daily: failed (HTTP 500)")
    code = prun.run(today=date(2026, 12, 24), now=at(7, 35), topup=True, make_client=lambda: Down(Key(vendor_data(), 1000)), front=lambda s: {})
    assert code == 1 and "answered usably" in status(st)["errors"][0]


def test_the_top_up_client_makes_one_try_and_keeps_the_retry_after():
    seen = []

    def opener(url):
        seen.append(url)
        return 429, {"Retry-After": "90"}, b"{}"
    c = finz.Client(key="k", tries=1, opener=opener, sleep=lambda s: seen.append("slept"))
    with pytest.raises(finz.FinzLimit) as e:
        c.daily("ES")
    assert len(seen) == 1 and e.value.retry_after == 90                          # no sleep, no second request


def test_nightly_topup_runs_the_price_step_alone(monkeypatch):
    calls = []
    monkeypatch.setattr(nightly.v1, "main", lambda argv: calls.append(("v1", argv)) or 0)
    monkeypatch.setattr(nightly.prices.run, "main", lambda argv: calls.append(("prices", argv)) or 0)
    assert nightly.main(["--topup", "--today", "2026-12-24"]) == 0
    assert calls == [("prices", ["--today", "2026-12-24", "--topup"])]


def test_the_main_run_asks_the_markets_yahoo_lacks_first_and_records_which_markets_are_current(world):
    fut, st = world
    seed(world)
    backup = Backup()
    _, calls, _ = go(vendor_data(), burst=0, now=at(6, 30), backup=backup)
    assert [w for _, w, ok in calls if ok] == ["roots"] + prun.order(LACKING)[:4]
    s = status(st)
    assert s["mode"] == "main" and s["markets_current"] == 4 and s["markets_live"] == 129 and len(s["markets_not_current"]) == 125
    assert set(s["not_current_finz_only"]) == set(LACKING) - set(prun.order(LACKING)[:4]) and s["newest_session"] == NEW
    assert backup.asked == [CARRIED]                                             # Yahoo is asked about the markets it carries, never the others


# ---- one simulated day

def simulate(world, burst, closed=()):
    """The 06:30 main run, then a top-up at :35 of each hour; at the end of the day (06:30 next morning) the main run again and the
    24th top-up (06:35). Returns what the tests assert and the report quotes."""
    fut, st = world
    seed(world)
    data = vendor_data(closed=closed)
    key = Key(data, burst)
    runs = []

    def step(mode, t):
        cur_before, not_before, _ = stored_currency(fut)
        blocked = prun._still_blocked(status(st).get("finz_blocked_until_utc"), t)
        code, made, _ = go(data, topup=mode == "topup", now=t, key=key)
        assert code == 0
        if mode == "topup":
            assert len(made) <= prun.TOPUP_CALLS and all(ok for _, _, ok in made), (t, made)     # never above five, never a refusal
            assert not (blocked and made), f"a call during a block at {t}"
            assert not (not not_before and made), f"a call at {t} with every market current"
        runs.append((t, mode, [w for _, w, ok in made if ok], len(stored_currency(fut)[0])))
        return made

    step("main", at(6, 30))
    for k in range(23):
        step("topup", at(7, 35) + timedelta(hours=k))
    cur, not_cur, top = stored_currency(fut)
    end = {"log": list(key.log), "current": cur, "not_current": not_cur}
    morning = step("main", at(6, 30, 25))                                        # the next day: the burst (if any) is long spent
    last = step("topup", at(6, 35, 25))                                          # the 24th top-up
    assert last == [] and any(not ok for _, _, ok in morning)                    # blocked by the 429 the main run just earned: no call
    per_hour = {}
    for t, w, ok in end["log"]:
        per_hour[t.replace(minute=0)] = per_hour.get(t.replace(minute=0), 0) + ok
    return {"runs": runs, "passed": sum(ok for *_, ok in end["log"]), "refused": sum(not ok for *_, ok in end["log"]), "per_hour": per_hour,
            "current": len(cur), "not_current": not_cur, "finz_only_current": len([s for s in cur if s not in ymarkets.YAHOO]),
            "carried_current": len([s for s in cur if s in ymarkets.YAHOO]), "asked": [w for t, w, ok in end["log"] if ok and w != "roots"]}


def report(name, r):
    unc = [s for s in r["not_current"] if s not in ymarkets.YAHOO]
    print(f"\nSIMULATED {name}: calls {r['passed']} passed + {r['refused']} refused; current {r['current']}/129 "
          f"(FinzData-only {r['finz_only_current']}/42, Yahoo-carried {r['carried_current']}/87); not current {len(r['not_current'])} "
          f"(Yahoo-carried, assumed covered by the backup: {len(r['not_current']) - len(unc)}; FinzData-only, nobody covers them: {len(unc)}); "
          f"most calls in one hour {max(r['per_hour'].values())}")
    print("   current after each run:", [(t.strftime("%H:%M"), n) for t, mode, w, n in r["runs"] if mode == "main" or w][:30])


def test_a_day_with_the_burst_already_spent(world):
    r = simulate(world, burst=0)
    report("burst spent", r)
    assert r["passed"] == 5 + 23 * 5 == 120 and r["refused"] == 1                # main: roots + 4 then the 429; 23 top-ups of five
    assert max(r["per_hour"].values()) == 5 and r["current"] == 119              # 120 calls - 1 for the list = 119 of 129 markets
    assert r["finz_only_current"] == 42 and r["carried_current"] == 77           # every market Yahoo lacks is current ...
    assert all(s in ymarkets.YAHOO for s in r["not_current"]) and len(r["not_current"]) == 10          # ... the ten left are ones Yahoo carries
    assert len(set(r["asked"])) == len(r["asked"])                               # nobody asked twice


def test_a_day_with_the_burst_available(world):
    r = simulate(world, burst=115)
    report("burst available", r)
    assert r["passed"] == 115 + 15 and r["refused"] == 1                          # roots + 114 markets, the 429, then three top-ups of five
    assert r["current"] == 129 and r["finz_only_current"] == 42 and r["not_current"] == []
    quiet = [w for t, mode, w, n in r["runs"] if mode == "topup" and t > at(9, 35)]
    assert len(quiet) == 21 and all(w == [] for w in quiet)                      # the other 21 top-ups (the 24th at 06:35 included) make no call


def test_a_day_with_four_markets_shut_on_the_new_session_does_not_burn_the_allowance_on_them(world):
    shut = {"FDAX", "FGBL", "ES", "CL"}
    r = simulate(world, burst=115, closed=shut)
    report("burst available, 4 markets shut", r)
    assert r["current"] == 125 and set(r["not_current"]) == shut
    assert all(r["asked"].count(s) <= 4 for s in shut)                           # two a UTC day at most: this day crosses midnight
    assert sum(1 for t, mode, w, n in r["runs"] if mode == "topup" and w == []) >= 15
