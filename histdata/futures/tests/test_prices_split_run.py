"""The source split end to end: a small world of eight markets, FinzData as the free key allows it (a fake that models the allowance) and a fake
Yahoo daily update that writes its bars into the Yahoo store the way the real one does. No network, scratch folders.

  Yahoo's group (the shared closes are identical): ES NQ ZN CL, and MES, ES's micro.      FinzData's group: FDAX FDXM (no Yahoo root), J1 (the
  Yahoo and FinzData closes differ by a hundredth of a percent).
"""
import json
from datetime import date, timedelta

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from _pricing import vendor_row, yrow
from test_prices_run import _yahoo_file
from test_prices_topup import Daily, Key, KeyClient, at, go, status, tree

from mich_futures.prices import run as prun
from mich_futures.prices import split as splitlib
from mich_futures.yahoo.store import SCHEMA

YAHOO_GROUP = ["ES", "NQ", "ZN", "CL", "MES"]
FINZ_GROUP = ["FDAX", "FDXM", "J1"]
LIVE = YAHOO_GROUP + FINZ_GROUP
SDAYS = [(date(2026, 12, 7) + timedelta(days=i)).isoformat() for i in range(0, 16) if (date(2026, 12, 7) + timedelta(days=i)).weekday() < 5]     # Dec 7 .. 22
NEW = "2026-12-23"
BOGUS_VOLUME = 77777.0


def close(sym, i):
    return 100.0 + 10 * LIVE.index(sym) + i


def finz_rows(sym, days):
    return [vendor_row(sym, f"{sym}H27", d, close(sym, SDAYS.index(d) if d in SDAYS else len(SDAYS)), 50, 10) for d in days]


def vendor(closed=(), changed=None):
    """Every market has the sessions up to NEW; `changed`: {(market, date): close} where FinzData's close is another number."""
    data = {s: finz_rows(s, SDAYS + [NEW]) for s in LIVE}
    for (s, d), c in (changed or {}).items():
        for r in data[s]:
            if r["date"].startswith(d):
                r["close"] = r["open"] = r["high"] = r["low"] = c
    return data


def yahoo_row(sym, d, flag="", volume=50.0, scale=1.0):
    i = SDAYS.index(d) if d in SDAYS else len(SDAYS)
    return yrow(sym, f"{sym}H27", "2027-03", d, close(sym, i) * scale, flag, volume)


def june(sym, d, **kw):
    r = yahoo_row(sym, d, **kw)
    r.update(contract=f"{sym}M27", yahoo_symbol=f"{sym}M27.CME", expiry_month="2027-06", close=r["close"] + 500, open=r["close"] + 500, high=r["close"] + 500,
             low=r["close"] + 500)
    return r


def yahoo_history(fut, group=YAHOO_GROUP, extra=(), scale_j1=1.0001):
    rows = ([yahoo_row(s, d) for s in group for d in SDAYS] + [yahoo_row("J1", d, scale=scale_j1) for d in SDAYS] + [june("ES", d) for d in SDAYS]
            + list(extra))
    (fut / "yahoo").mkdir(exist_ok=True)
    _yahoo_file(fut / "yahoo", rows, {s: "confirmed" for s in LIVE if s not in FINZ_GROUP[:2]})


class FakeYahoo:
    """The daily update as the real one would leave the Yahoo store: for every market of the group it is asked for, the newest session
    (`partial`: a frozen morning snapshot with another close; `down`: Yahoo does not answer). Records who it was asked for."""

    def __init__(self, fut, mode="normal", partial=(), far_partial=(), miss_active=()):
        self.fut, self.mode, self.partial, self.asked, self.calls = fut, mode, set(partial), [], 0
        self.miss_active = set(miss_active)            # markets whose request for the most active (March) contract failed: only their June bar arrives
        self.far_partial = set(far_partial)            # markets whose good March bar comes with a June bar that is a morning snapshot

    def __call__(self, group, active):
        self.asked.append(list(group))
        if self.mode == "down":
            return {"calls": 3, "error": "RateLimited: Yahoo answered 429 3 times; stopping the run"}
        path = self.fut / "yahoo" / "contract_bars.parquet"
        rows = pq.read_table(path).to_pylist()
        new = [yahoo_row(s, NEW, "partial" if s in self.partial else "", BOGUS_VOLUME) for s in group if s not in self.miss_active]
        new += [june(s, NEW, volume=BOGUS_VOLUME) for s in self.miss_active & set(group)]
        for r in new:
            if r["our_symbol"] in self.partial:
                r["close"] = r["open"] = r["high"] = r["low"] = r["close"] + 5.0
        for sym in self.far_partial & set(group):
            late = yahoo_row(sym, NEW, "partial", BOGUS_VOLUME)
            late.update(contract=f"{sym}M27", yahoo_symbol=f"{sym}M27.CME", expiry_month="2027-06", close=900.0, open=900.0, high=900.0, low=900.0)
            new.append(late)
        pq.write_table(pa.table({f.name: [r.get(f.name) for r in rows + new] for f in SCHEMA}, schema=SCHEMA), path)
        self.calls += len(group) * 3
        return {"calls": len(group) * 3, "contracts": len(group) * 3}


@pytest.fixture
def world(tmp_path, monkeypatch):
    fut, st = tmp_path / "fut", tmp_path / "status"
    fut.mkdir()
    monkeypatch.setenv("MICH_FUTURES_DIR", str(fut))
    monkeypatch.setenv("MICH_STATUS_DIR", str(st))
    monkeypatch.setenv("FINZDATA_ENV", str(tmp_path / "nokey.env"))
    (fut / "sentiment.json").write_text(json.dumps({"markets": [{"symbol": s, "positioning": None} for s in LIVE]}))
    return fut, st


def seed(world, scale_j1=1.0001):
    """The night before: FinzData holds every market up to Dec 22 (a main run with an open key), Yahoo holds the same history."""
    fut, _ = world
    yahoo_history(fut, scale_j1=scale_j1)
    data = {s: [r for r in rows if not r["date"].startswith(NEW)] for s, rows in vendor().items()}
    code, _, _ = go(data, burst=10_000, now=at(6, 30, 23))
    assert code == 0


def board(fut):
    return json.loads((fut / "prices" / "board.json").read_text())


def row(fut, sym):
    return next(m for m in board(fut)["markets"] if m["symbol"] == sym)


def detail(fut, sym):
    return json.loads((fut / "prices" / board(fut)["version"] / f"{sym}.json").read_text())


def newest_dates(fut):
    return {m["symbol"]: m["date"] for m in board(fut)["markets"]}


def test_the_groups_are_decided_from_the_evidence_and_recorded(world):
    fut, st = world
    seed(world)
    go(vendor(), burst=0, now=at(6, 30), key=Key(vendor(), 10_000), daily=Daily())
    s = status(st)
    assert s["groups"] == {"yahoo": 5, "finzdata": 3, "reasons": {"agree": 5, "disagree": 1, "no_yahoo_root": 2}}
    audit = json.loads((fut / "prices" / "audit.json").read_text())
    assert audit["groups"]["yahoo"] == sorted(YAHOO_GROUP) and set(audit["groups"]["finzdata"]) == set(FINZ_GROUP)
    assert audit["groups"]["finzdata"]["J1"]["reason"] == "disagree" and audit["groups"]["finzdata"]["J1"]["differing"] == len(SDAYS)


def test_a_normal_session_yahoo_supplies_its_group_and_finzdata_is_asked_for_its_own_first(world):
    fut, st = world
    seed(world)
    yahoo = FakeYahoo(fut)
    key = Key(vendor(), 0)
    code, calls, _ = go(vendor(), now=at(6, 30), key=key, daily=yahoo)
    s = status(st)
    asked = [w for _, w, ok in calls if ok]
    assert code == 0 and len(yahoo.asked) == 1 and sorted(yahoo.asked[0]) == sorted(YAHOO_GROUP)
    # the free hour's five calls: the list, FinzData's own group (full-size markets before the mini), and the one that is left goes to a Yahoo-group market
    assert asked == ["roots", "FDAX", "J1", "FDXM", "ES"]
    assert s["markets_current"] == 8 and s["markets_not_current"] == [] and s["newest_session"] == NEW
    assert set(newest_dates(fut).values()) == {NEW}
    assert row(fut, "ES")["price"] == close("ES", len(SDAYS)) and row(fut, "ES")["change"] == 1.0           # a roll never shows as a move: the same contract, the day before


def test_a_session_a_group_market_got_from_yahoo_is_current_without_a_single_finzdata_call_for_it(world):
    fut, st = world
    seed(world)
    key = Key(vendor(), 0)
    key.hour, key.used = at(6, 0), key.hourly                  # the hour's allowance is gone before the job starts: FinzData blocks the main run
    code, calls, _ = go(vendor(), now=at(6, 30), key=key, daily=FakeYahoo(fut))
    s = status(st)
    assert code == 0 and s["state"] == "warn" and [ok for *_, ok in calls] == [False]                    # one refused call (the list), then no more
    assert s["finz_blocked_until_utc"] == "2026-12-24T07:00:00Z"
    assert any("rate limited the market list" in w for w in s["warnings"])
    assert {m: d for m, d in newest_dates(fut).items() if m in YAHOO_GROUP} == {m: NEW for m in YAHOO_GROUP}      # published from Yahoo alone
    assert {m: d for m, d in newest_dates(fut).items() if m in FINZ_GROUP} == {m: "2026-12-22" for m in FINZ_GROUP}
    assert s["markets_current"] == 5 and s["markets_not_current"] == sorted(FINZ_GROUP) and s["not_current_finz_only"] == sorted(FINZ_GROUP)


def test_a_top_up_notices_the_new_session_that_came_from_yahoo_and_asks_finzdatas_group(world):
    fut, st = world
    seed(world)
    key = Key(vendor(), 0)
    key.hour, key.used = at(6, 0), key.hourly
    go(vendor(), now=at(6, 30), key=key, daily=FakeYahoo(fut))                  # Yahoo took the session, FinzData would not answer
    files = tree(fut, "prices", "finzdata")
    _, calls, _ = go(vendor(), topup=True, now=at(6, 45), key=key)                # still blocked until 07:00: not a single call
    assert calls == [] and tree(fut, "prices", "finzdata") == files
    code, calls, _ = go(vendor(), topup=True, now=at(7, 35), key=key)
    assert code == 0 and [w for _, w, ok in calls if ok] == ["FDAX", "J1", "FDXM", "ES", "NQ"]       # its own group, full-size first, the mini behind; the two calls left re-check the Yahoo group
    s = status(st)
    assert s["markets_current"] == 8 and s["newest_session"] == NEW and set(newest_dates(fut).values()) == {NEW}


def test_a_shortened_session_holds_the_group_back_and_finzdata_supplies_it_after_its_own_group(world):
    fut, st = world
    seed(world)
    yahoo = FakeYahoo(fut, partial={"ES", "NQ", "ZN"})                           # the day after Thanksgiving: most of the group is a morning snapshot
    key = Key(vendor(), 0)
    key.hourly = 4                                                               # the list and FinzData's own three: the hour's fifth call is not spent yet
    code, calls, _ = go(vendor(), now=at(6, 30), key=key, daily=yahoo)
    key.hourly = 5
    s = status(st)
    assert code == 0 and [w for _, w, ok in calls if ok] == ["roots", "FDAX", "J1", "FDXM"]
    # nothing doubtful is published: ES NQ ZN show the session before, whole (none of their contracts shows a bar from the 23rd)
    nd = newest_dates(fut)
    assert nd["ES"] == nd["NQ"] == nd["ZN"] == "2026-12-22" and nd["CL"] == nd["MES"] == NEW
    for m in ("ES", "NQ", "ZN"):
        assert row(fut, m)["price"] == close(m, len(SDAYS) - 1)
        assert all(close(m, len(SDAYS)) + 5.0 != c for c in detail(fut, m)["history"]["close"])
    assert s["yahoo_waiting"] == ["ES", "NQ", "ZN"]
    # the next hour: the queue is FinzData's group first (those the main run could not reach), then the Yahoo markets that were held back, full-size first
    asked_main = [w for _, w, ok in calls if ok][1:]
    _, calls, _ = go(vendor(), topup=True, now=at(7, 35), key=key)
    order = asked_main + [w for _, w, ok in calls if ok]
    assert order == ["FDAX", "J1", "FDXM", "ES", "NQ", "ZN", "CL", "MES"][:len(order)] and order[3:6] == ["ES", "NQ", "ZN"]
    _, calls, _ = go(vendor(), topup=True, now=at(8, 35), key=key)
    nd = newest_dates(fut)
    assert set(nd.values()) == {NEW} and row(fut, "ES")["price"] == close("ES", len(SDAYS))                    # FinzData's settlement, not the snapshot
    assert status(st)["markets_current"] == 8


def test_one_doubtful_bar_of_a_far_contract_holds_the_whole_market_back_not_just_that_contract(world):
    fut, st = world
    seed(world)
    key = Key(vendor(), 0)
    key.hourly = 4                                                               # the list and FinzData's own three: nothing for ES
    code, calls, _ = go(vendor(), now=at(6, 30), key=key, daily=FakeYahoo(fut, far_partial={"ES"}))
    assert code == 0 and "ES" not in [w for _, w, ok in calls if ok]
    # ESH27 has a good Yahoo bar for the 23rd and ESM27's is a snapshot: the board shows ES as it was the session before, both contracts together
    assert row(fut, "ES")["date"] == "2026-12-22" and {e["date"] for e in detail(fut, "ES")["expiries"]} == {"2026-12-22"}
    assert row(fut, "NQ")["date"] == NEW and status(st)["yahoo_waiting"] == ["ES"]


def test_a_market_whose_most_active_contract_missed_the_session_is_not_current_even_if_a_thinner_one_got_it(world):
    fut, st = world
    seed(world)
    key = Key(vendor(), 0)
    key.hourly = 4
    code, calls, _ = go(vendor(), now=at(6, 30), key=key, daily=FakeYahoo(fut, miss_active={"ES"}))
    key.hourly = 5
    assert code == 0 and "ES" in status(st)["markets_not_current"]
    assert row(fut, "ES")["date"] == "2026-12-22" and row(fut, "NQ")["date"] == NEW          # the headline row and the currency agree
    _, calls, _ = go(vendor(), topup=True, now=at(7, 35), key=key)
    assert [w for _, w, ok in calls if ok][:1] == ["ES"] and row(fut, "ES")["date"] == NEW      # FinzData's queue takes it, behind its own group (asked by the main run)


def test_a_dry_run_never_asks_yahoo_and_writes_nothing(world):
    fut, st = world
    seed(world)
    before = tree(fut)
    yahoo = FakeYahoo(fut)
    code, calls, _ = go(vendor(), burst=1000, now=at(6, 30), daily=yahoo, dry_run=True)
    assert code == 0 and yahoo.asked == [] and tree(fut) == before


def test_finzdata_down_with_yahoo_up_still_publishes_the_yahoo_group_and_with_both_down_the_run_fails(world):
    from mich_futures.prices import finz
    fut, st = world
    seed(world)
    files = tree(fut, "finzdata")

    class Down:
        calls, remaining = 0, None

        def roots(self):
            self.calls += 1
            raise finz.FinzError("/v1/futures/roots: failed (HTTP 500)")
    code = prun.run(today=date(2026, 12, 24), now=at(6, 30), make_client=Down, daily=FakeYahoo(fut), front=lambda s: {})
    s = status(st)
    assert code == 0 and s["state"] == "warn" and any("HTTP 500" in w for w in s["warnings"])
    assert {m: d for m, d in newest_dates(fut).items() if m in YAHOO_GROUP} == {m: NEW for m in YAHOO_GROUP} and tree(fut, "finzdata") == files
    both_down = prun.run(today=date(2026, 12, 25), now=at(6, 30, 25), make_client=Down, daily=lambda g, a: {"calls": 0}, front=lambda s: {})
    assert both_down == 1 and "HTTP 500" in status(st)["errors"][0]

    class Broken(Down):
        def roots(self):
            return [{"root": r, "name": r, "last_date": NEW} for r in LIVE]

        def daily(self, root, start=None):
            self.calls += 1
            raise finz.FinzError("/v1/futures/daily: failed (HTTP 500)")
    code = prun.run(today=date(2026, 12, 25), now=at(6, 30, 25), make_client=Broken, daily=FakeYahoo(fut), front=lambda s: {})
    assert code == 0 and any("answered usably" in w and "Yahoo's group published" in w for w in status(st)["warnings"])


def test_the_front_series_refresh_is_not_tried_when_the_daily_update_just_met_a_yahoo_outage(world):
    fut, st = world
    seed(world)
    asked = []
    front = lambda syms: asked.append(syms) or {"calls": 0}                      # noqa: E731
    key = Key(vendor(), 10_000)
    key.now = at(6, 30)
    prun.run(today=date(2026, 12, 24), now=at(6, 30), make_client=lambda: KeyClient(key), daily=FakeYahoo(fut, mode="down"), front=front)
    assert asked == []
    key = Key(vendor(), 10_000)
    key.now = at(7, 30)
    prun.run(today=date(2026, 12, 24), now=at(7, 30), make_client=lambda: KeyClient(key), daily=FakeYahoo(fut), front=front)
    assert len(asked) == 1                                                       # a night Yahoo answered refreshes its front series as before


def test_with_yahoo_down_the_group_waits_for_finzdata_behind_its_own_group_and_the_night_does_not_fail(world):
    fut, st = world
    seed(world)
    yahoo = FakeYahoo(fut, mode="down")
    key = Key(vendor(), 10_000)
    code, calls, _ = go(vendor(), now=at(6, 30), key=key, daily=yahoo)
    s = status(st)
    assert code == 0 and any("Yahoo daily update" in w and "wait for FinzData" in w for w in s["warnings"])
    asked = [w for _, w, ok in calls if ok][1:]
    assert set(asked[:3]) == set(FINZ_GROUP) and asked[3:] == ["ES", "NQ", "ZN", "CL", "MES"]          # then the Yahoo group, full-size first, the micro last
    assert s["markets_current"] == 8 and s["yahoo_daily"]["error"].startswith("RateLimited")


def test_a_market_whose_closes_stop_agreeing_leaves_the_yahoo_group_and_its_yahoo_bars_stop_leading(world):
    fut, st = world
    seed(world)
    # FinzData's close for ES on Dec 17 is not Yahoo's: the evidence says Yahoo is no longer proven identical for ES
    data = vendor(changed={("ES", "2026-12-17"): 77.0})
    seed_data = {s: [r for r in rows if not r["date"].startswith(NEW)] for s, rows in data.items()}
    go(seed_data, burst=10_000, now=at(6, 31, 23))
    assert status(st)["groups"]["reasons"].get("disagree") == 2
    # Yahoo got ahead of FinzData for ES earlier that day, and FinzData has nothing for the 23rd yet: the board does not take Yahoo's bar for ES
    extra = pq.read_table(fut / "yahoo" / "contract_bars.parquet").to_pylist() + [yahoo_row("ES", NEW), yahoo_row("NQ", NEW)]
    pq.write_table(pa.table({f.name: [r.get(f.name) for r in extra] for f in SCHEMA}, schema=SCHEMA), fut / "yahoo" / "contract_bars.parquet")
    yahoo = FakeYahoo(fut)
    key = Key(vendor(), 0)
    key.hour, key.used = at(6, 0), key.hourly
    go(data, now=at(6, 30), key=key, daily=yahoo)
    assert "ES" not in yahoo.asked[0] and "NQ" in yahoo.asked[0]                  # Yahoo is no longer asked for it
    nd = newest_dates(fut)
    assert nd["ES"] == "2026-12-22" and nd["NQ"] == NEW                           # and ES waits for FinzData's own bar
    assert status(st)["not_current_finz_only"] == sorted(FINZ_GROUP + ["ES"])


def test_a_newest_day_volume_from_yahoo_is_not_shown_and_does_not_decide_the_most_active_contract(world):
    fut, st = world
    seed(world)
    key = Key(vendor(), 0)
    key.hour, key.used = at(6, 0), key.hourly
    go(vendor(), now=at(6, 30), key=key, daily=FakeYahoo(fut))                      # Yahoo's bar for the 23rd carries volume 77,777; FinzData has not answered
    es = row(fut, "ES")
    assert es["date"] == NEW and es["volume"] == 0 and es["open_interest"] is None   # the price is Yahoo's, the volume is nobody's yet
    assert BOGUS_VOLUME not in detail(fut, "ES")["history"]["volume"] and detail(fut, "ES")["history"]["volume"][-2] == 50
    assert es["contract"] == "ESH27"


def test_with_every_market_current_the_top_up_spends_the_hours_calls_on_the_yahoo_group_in_rotation(world):
    fut, st = world
    seed(world)
    key = Key(vendor(), 10_000)
    go(vendor(), now=at(6, 30), key=key, daily=FakeYahoo(fut))                      # the main run: everything current, one rotation call per Yahoo market
    s = status(st)
    assert s["markets_current"] == 8
    fresh_key = Key(vendor(), 0)
    fresh_key.hour, fresh_key.used = at(6, 0), 0
    # a fresh day: nothing is asked today yet
    code, calls, _ = go(vendor(), topup=True, now=at(6, 35, 25), key=fresh_key)
    asked = [w for _, w, ok in calls if ok]
    assert code == 0 and len(asked) == 5 and set(asked) <= set(YAHOO_GROUP) and not set(asked) & set(FINZ_GROUP)      # rotation: Yahoo's group, never FinzData's current markets
    _, calls, _ = go(vendor(), topup=True, now=at(7, 35, 25), key=fresh_key)
    assert [w for _, w, ok in calls if ok] == []                                    # every Yahoo-group market has been re-checked today: nothing left to spend on
    _, calls, _ = go(vendor(), topup=True, now=at(6, 35, 26), key=fresh_key)
    assert sorted(w for _, w, ok in calls if ok) == sorted(YAHOO_GROUP)             # and the next day they come round again


def test_the_rotation_asks_the_group_market_asked_longest_ago_first(world):
    fut, st = world
    seed(world)
    key = Key(vendor(), 10_000)
    go(vendor(), now=at(6, 30), key=key, daily=FakeYahoo(fut))
    # on the 25th the rotation takes five: whoever was asked first on the 24th comes first again
    first_day = [w for _, w, ok in key.log if ok and w != "roots"]
    key2 = Key(vendor(), 0)
    key2.hour, key2.used = at(6, 0, 25), 0
    _, calls, _ = go(vendor(), topup=True, now=at(6, 35, 25), key=key2)
    rotation = [w for w in first_day if w in YAHOO_GROUP]
    assert [w for _, w, ok in calls if ok][:len(rotation)] == splitlib.rotation(rotation, tried={w: {"date": "2026-12-24"} for w in rotation})[:5]


def test_the_status_file_says_which_session_each_source_gave_without_wording_for_the_page(world):
    fut, st = world
    seed(world)
    go(vendor(), now=at(6, 30), key=Key(vendor(), 10_000), daily=FakeYahoo(fut))
    for p in (fut / "prices").rglob("*.json"):
        text = p.read_text().lower()
        assert "yahoo" not in text or p.name == "audit.json"                          # source names stay in the audit file, never in a served document
    assert "partial" not in (fut / "prices" / "board.json").read_text()


# ---- one simulated day with the real shape of the split: 67 markets from Yahoo, 62 from FinzData, the free key as measured

def simulated_day(tmp_path, monkeypatch, partial_share=0.0, yahoo_mode="normal"):
    """The 06:30 main run (Yahoo's group first, then FinzData) and a top-up at :35 of every hour after it, 24 runs. 129 markets: the first 67 of the
    87 Yahoo carries agree with it; the other 20 it carries (their Yahoo closes are a hundredth of a percent off) and the 42 it lacks are FinzData's.
    The key's burst is spent. Returns the log of the runs and the key."""
    from mich_futures.yahoo import markets as ymarkets
    carried = sorted(ymarkets.YAHOO)
    group = carried[:67]
    live = carried + sorted(set(ymarkets.NOT_ON_YAHOO) - {"JB"})
    fut, st = tmp_path / "fut", tmp_path / "status"
    (fut / "yahoo").mkdir(parents=True)
    monkeypatch.setenv("MICH_FUTURES_DIR", str(fut))
    monkeypatch.setenv("MICH_STATUS_DIR", str(st))
    monkeypatch.setenv("FINZDATA_ENV", str(tmp_path / "nokey.env"))
    (fut / "sentiment.json").write_text(json.dumps({"markets": [{"symbol": s, "positioning": None} for s in live]}))

    def price(d):
        return 100.0 + (SDAYS.index(d) if d in SDAYS else len(SDAYS))
    data = {s: [vendor_row(s, f"{s}H27", d, price(d), 50, 10) for d in SDAYS + [NEW]] for s in live}
    data["JB"] = []
    off = {s: 1.0001 for s in carried[67:]}
    _yahoo_file(fut / "yahoo", [yrow(s, f"{s}H27", "2027-03", d, price(d) * off.get(s, 1.0), "", 50.0) for s in carried for d in SDAYS],
                {s: "confirmed" for s in carried})

    class Yahoo:
        def __init__(self):
            self.asked = []

        def __call__(self, group_, active):
            self.asked.append(list(group_))
            if yahoo_mode == "down":
                return {"calls": 3, "error": "RateLimited: Yahoo answered 429 3 times"}
            path = fut / "yahoo" / "contract_bars.parquet"
            rows = pq.read_table(path).to_pylist()
            new = []
            for k, s in enumerate(group_):
                short = k < partial_share * len(group_)
                new.append(yrow(s, f"{s}H27", "2027-03", NEW, price(NEW) + (5.0 if short else 0.0), "partial" if short else "", BOGUS_VOLUME))
            pq.write_table(pa.table({f.name: [r.get(f.name) for r in rows + new] for f in SCHEMA}, schema=SCHEMA), path)
            return {"calls": len(group_) * 10}
    old = {s: [r for r in rows if not r["date"].startswith(NEW)] for s, rows in data.items()}
    code, _, _ = go(old, burst=100_000, now=at(6, 30, 23))                          # the night before, with an open key
    assert code == 0
    key, yahoo, log = Key(data, 0), Yahoo(), []

    def step(topup, t):
        code_, made, _ = go(data, topup=topup, now=t, key=key, daily=None if topup else yahoo)
        assert code_ == 0
        log.append((t, status(st)["markets_current"]))
    step(False, at(6, 30))
    for k in range(23):
        step(True, at(7, 35) + timedelta(hours=k))
    return {"log": log, "key": key, "group": group, "own": set(live) - set(group), "yahoo": yahoo}


@pytest.mark.parametrize("name,kw,end,full_at", [
    ("normal session", {}, 129, "18:35"),
    ("shortened session, half the group's bars are snapshots", {"partial_share": 0.5}, 129, "01:35"),
    ("Yahoo down", {"yahoo_mode": "down"}, 119, None)])
def test_a_simulated_day_of_the_split(tmp_path, monkeypatch, name, kw, end, full_at):
    r = simulated_day(tmp_path, monkeypatch, **kw)
    passed = [(t, w) for t, w, ok in r["key"].log if ok]
    asked = [w for _, w in passed if w != "roots"]
    per_hour = {}
    for t, _ in passed:
        per_hour[t.replace(minute=0)] = per_hour.get(t.replace(minute=0), 0) + 1
    full = next((t for t, cur in r["log"] if cur == 129), None)
    own_done = max(t for t, w in passed if w in r["own"])
    print(f"\nSIMULATED {name}: FinzData calls {len(passed)} (the list 1, markets {len(asked)}: its own group {len([w for w in asked if w in r['own']])} of {len(r['own'])}, "
          f"Yahoo-group markets {len([w for w in asked if w not in r['own']])}); most in one hour {max(per_hour.values())}; own group all asked by {own_done:%H:%M}; "
          f"all 129 current from {full and f'{full:%H:%M}'}; current at the end of the day {r['log'][-1][1]}")
    assert len(passed) == 120 and max(per_hour.values()) == 5                      # the key's allowance, no more and no less
    assert r["own"] <= set(asked) and set(asked[:62]) == r["own"]                  # FinzData's own group is asked first, all of it, inside the day
    assert r["log"][-1][1] == end and (full is None) == (full_at is None) and (full is None or f"{full:%H:%M}" == full_at)
    if kw.get("partial_share"):
        held = set(r["group"][: int(0.5 * len(r["group"]))])
        assert held <= set(asked[62:])                                             # the held-back markets come after FinzData's own, and all of them arrive
    if kw.get("yahoo_mode") == "down":
        assert len(set(asked)) == len(asked)                                       # nobody asked twice: 62 own + the first 57 of the group, 10 left


# ---- the main run keeps itself inside its deadline, whatever the timers allow

def test_the_main_run_shapes_the_yahoo_budgets_to_end_inside_its_deadline(world, monkeypatch):
    from mich_futures.yahoo import daily as ydaily
    from mich_futures.yahoo import run as yrun
    seen = {}
    monkeypatch.setattr(ydaily, "run", lambda group, active, **kw: seen.setdefault("daily", kw) and {"calls": 0})
    monkeypatch.setattr(yrun, "refresh_front", lambda only=None, **kw: seen.setdefault("front", kw) and {"calls": 0})
    fut, st = world
    seed(world)

    def main(now):
        key = Key(vendor(), 10_000)
        key.now = now
        return prun.run(today=date(2026, 12, 24), now=now, make_client=lambda: KeyClient(key), daily=prun.yahoo_daily, front=prun.yahoo_front)
    monkeypatch.delenv(prun.DEADLINE_ENV, raising=False)
    assert main(at(6, 30)) == 0
    # 24 minutes minus the six kept for what follows the Yahoo update (FinzData's calls, the front series, the build): under its own 22 minutes
    assert 1000 < seen["daily"]["budget_s"] <= prun.MAIN_DEADLINE_S - prun.RESERVE_AFTER_DAILY_S
    assert 600 < seen["front"]["budget_s"] <= prun.MAIN_DEADLINE_S - prun.RESERVE_AFTER_FRONT_S
    seen.clear()
    monkeypatch.setenv(prun.DEADLINE_ENV, "3000")                              # the timers raised: Yahoo gets its own full budgets
    assert main(at(7, 30)) == 0
    from mich_futures.yahoo import daily as yd
    assert seen["daily"]["budget_s"] == yd.BUDGET_S and seen["front"]["budget_s"] == yrun.FRONT_BUDGET_S
    seen.clear()
    monkeypatch.setenv(prun.DEADLINE_ENV, "nonsense")                          # a bad value falls back to the default
    assert prun.main_deadline() == prun.MAIN_DEADLINE_S
    monkeypatch.setenv(prun.DEADLINE_ENV, "-5")
    assert prun.main_deadline() == prun.MAIN_DEADLINE_S


def test_a_top_up_has_no_deadline_and_no_yahoo(world, monkeypatch):
    from mich_futures.yahoo import daily as ydaily
    monkeypatch.setattr(ydaily, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a top-up asked Yahoo")))
    fut, st = world
    seed(world)
    key = Key(vendor(), 10_000)
    go(vendor(), topup=True, now=at(7, 35), key=key)


def test_a_main_run_with_little_time_left_gives_finzdata_calls_a_short_budget(world, monkeypatch):
    fut, st = world
    seed(world)
    monkeypatch.setenv(prun.DEADLINE_ENV, "60")                                  # nothing left after the reserves: the half minute every step is given
    ticks = iter(range(0, 10_000, 20))
    key = Key(vendor(), 10_000)
    key.now = at(6, 30)
    prun.run(today=date(2026, 12, 24), now=at(6, 30), make_client=lambda: KeyClient(key), daily=lambda g, a: {"calls": 0}, front=lambda s: {"calls": 0},
             clock=lambda: next(ticks))
    assert any("time budget of 30" in w for w in status(st)["warnings"])
