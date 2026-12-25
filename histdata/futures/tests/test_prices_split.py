"""The source split: who is in Yahoo's group and why not, which Yahoo bars are held back, how a Yahoo volume is treated, the order of the calls.
Pure functions, no files."""
from datetime import date, timedelta

import pytest
from _pricing import bar, stored, yrow

from mich_futures.prices import board as boardlib
from mich_futures.prices import resolve as resolvelib
from mich_futures.prices import split

SESSIONS = [(date(2026, 12, 1) + timedelta(days=i)).isoformat() for i in range(0, 23) if (date(2026, 12, 1) + timedelta(days=i)).weekday() < 5]
CARRIED = {"ES", "CL", "NQ"}
OK = {"ES": "confirmed", "CL": "confirmed", "NQ": "confirmed"}


def both(sym="ES", month="2027-03", days=SESSIONS, base=100.0, code=None, fclose=None, yclose=None, yflag=None):
    """FinzData's and Yahoo's bars for the same contract and days, identical unless a function says otherwise."""
    code = code or f"{sym}H27"
    f = [bar(sym, code, month, d, (fclose(i) if fclose else base + i)) for i, d in enumerate(days)]
    y = [yrow(sym, code, month, d, (yclose(i) if yclose else base + i), (yflag(i) if yflag else "")) for i, d in enumerate(days)]
    return f, y


def verdict(f, y, sym="ES", status=OK, active="2027-03", carried=CARRIED, live=None):
    g = split.decide(live or [sym], stored(*f), y, status, {sym: active} if active else {}, carried)
    return g.verdicts[sym]


# ---- the group

def test_identical_closes_in_a_carried_market_put_it_in_the_yahoo_group():
    f, y = both()
    v = verdict(f, y)
    assert (v.group, v.reason, v.shared, v.sessions, v.differing) == (split.YAHOO, "agree", len(SESSIONS), len(SESSIONS), 0)
    g = split.decide(["ES"], stored(*f), y, OK, {"ES": "2027-03"}, CARRIED)
    assert g.yahoo == ["ES"] and g.finz == [] and g.of("ES") == split.YAHOO and g.of("UNKNOWN") == split.FINZ


@pytest.mark.parametrize("status", ["weak", "unchecked", "mismatch", "no_data", None])
def test_a_mapping_that_is_not_confirmed_is_never_in_the_group(status):
    f, y = both()
    assert verdict(f, y, status={"ES": status}).reason == split.NOT_CONFIRMED


def test_a_market_without_a_yahoo_root_is_FinzDatas():
    f, y = both(sym="FDAX", code="FDAXH27")
    assert verdict(f, y, sym="FDAX", status={"FDAX": "confirmed"}).reason == split.NO_ROOT


def test_a_market_whose_most_active_contract_yahoo_does_not_carry_is_FinzDatas():
    f, y = both()
    f2, y2 = both(month="2027-06", code="ESM27", base=500.0)       # Yahoo has June, the most active contract is March, which Yahoo lacks
    assert verdict(f + f2, y2).reason == split.NOT_CARRIED
    assert verdict(f + f2, y2, active="2027-06").group == split.YAHOO          # ... and with June as the most active it qualifies
    old = [dict(r, date=d) for r, d in zip(y, ["2026-11-02"] * len(y))]        # Yahoo's bars of March stopped a month ago: not carried any more
    assert verdict(f + f2, old + y2).reason == split.NOT_CARRIED
    assert verdict(f, y, active=None).reason == split.NO_ACTIVE


def test_too_few_shared_closes_or_too_few_sessions_is_no_evidence_not_a_disagreement():
    f, y = both(days=SESSIONS[:9])
    assert verdict(f, y).reason == split.NO_EVIDENCE and verdict(f, y).shared == 9
    # twelve contracts on two sessions: twelve closes, but two sessions
    f, y = [], []
    for k in range(12):
        a, b = both(month=f"2027-{k + 1:02d}", code=f"ESX{k}", days=SESSIONS[:2], base=100.0 + k)
        f += a
        y += b
    v = verdict(f, y)
    assert (v.reason, v.shared, v.sessions) == (split.NO_EVIDENCE, 24, 2)
    # a market FinzData has never been asked about (ZS, ZT, ZW the day this was written): nothing to compare yet
    assert verdict([], both()[1]).reason == split.NO_EVIDENCE and verdict([], both()[1]).shared == 0


def test_one_close_that_differs_takes_the_market_out_and_the_reason_says_so():
    f, y = both(yclose=lambda i: 100.0 + i + (0.25 if i == 5 else 0))
    v = verdict(f, y)
    assert (v.group, v.reason, v.differing) == (split.FINZ, split.DISAGREE, 1)
    assert split.decide(["ES"], stored(*f), y, OK, {"ES": "2027-03"}, CARRIED).disagreeing() == frozenset({"ES"})


def test_rounding_noise_is_not_a_difference_but_a_hundredth_of_a_percent_is():
    f, y = both(yclose=lambda i: (100.0 + i) * (1 + 1e-12))
    assert verdict(f, y).group == split.YAHOO
    f, y = both(yclose=lambda i: (100.0 + i) * (1 + 1e-4))                   # J1 and KRW differ by this much on every day
    assert verdict(f, y).reason == split.DISAGREE


def test_partial_and_spike_bars_are_left_out_of_the_evidence_both_ways():
    # a differing partial bar does not demote (it is a frozen morning snapshot) ...
    f, y = both(yclose=lambda i: 100.0 + i + (3.0 if i == 4 else 0), yflag=lambda i: "partial" if i == 4 else "")
    v = verdict(f, y)
    assert v.group == split.YAHOO and v.shared == len(SESSIONS) - 1
    # ... and does not count as agreement either: a market with nothing but partial bars has no evidence
    f, y = both(yflag=lambda i: "partial,ohlc")
    assert verdict(f, y).reason == split.NO_EVIDENCE
    f, y = both(yclose=lambda i: 100.0 + i + (9.0 if i == 6 else 0), yflag=lambda i: "spike" if i == 6 else "")
    assert verdict(f, y).group == split.YAHOO
    # other flags (ohlc, vol_repeat) are about the volume and the range, not the close: they stay in
    f, y = both(yflag=lambda i: "ohlc,vol_repeat")
    assert verdict(f, y).group == split.YAHOO


def test_a_disagreement_leaves_the_window_and_the_market_comes_back_when_it_is_clean():
    days = SESSIONS
    f, y = both(days=days, yclose=lambda i: 100.0 + i + (0.5 if i == 0 else 0))          # the first day (Dec 1) differs
    assert verdict(f, y).reason == split.DISAGREE
    later = [(date(2026, 12, 23) + timedelta(days=k)).isoformat() for k in range(1, 20) if (date(2026, 12, 23) + timedelta(days=k)).weekday() < 5]
    f2, y2 = both(days=later, base=130.0)
    # 30 days on, Dec 1 is out of the window and the clean sessions since then are enough
    assert verdict(f + f2, y + y2).group == split.YAHOO
    assert split.decide(["ES"], stored(*(f + f2)), y + y2, OK, {"ES": "2027-03"}, CARRIED).verdicts["ES"].last_shared == later[-1]


def test_the_vendor_correcting_a_final_bar_restores_the_agreement():
    f, y = both(fclose=lambda i: 100.0 + i + (1.0 if i == 7 else 0))
    assert verdict(f, y).reason == split.DISAGREE
    fixed, _ = both()                                                                     # the corrected bars replace the stored ones
    assert verdict(fixed, y).group == split.YAHOO


def test_the_summary_names_every_finzdata_market_with_its_evidence():
    f, y = both()
    g = split.decide(["ES", "FDAX"], stored(*f), y, OK, {"ES": "2027-03", "FDAX": "2027-03"}, CARRIED)
    assert g.summary() == {"yahoo": ["ES"], "finzdata": {"FDAX": {"reason": "no_yahoo_root", "shared": 0, "sessions": 0, "differing": 0}}}


# ---- the order of the calls

def test_the_finzdata_group_is_asked_first_then_yahoo_markets_that_missed_the_session_full_size_before_minis():
    g = split.Groups({"ES": split.Verdict(split.YAHOO, "agree"), "MES": split.Verdict(split.YAHOO, "agree"), "CL": split.Verdict(split.FINZ, "no_evidence"),
                      "MCL": split.Verdict(split.FINZ, "no_evidence"), "NQ": split.Verdict(split.YAHOO, "agree"), "FDAX": split.Verdict(split.FINZ, "no_yahoo_root"),
                      "FDXM": split.Verdict(split.FINZ, "no_yahoo_root")})
    order = split.call_order(["MES", "ES", "MCL", "CL", "NQ", "FDXM", "FDAX"], g)
    assert set(order[:2]) == {"CL", "FDAX"} and set(order[2:4]) == {"MCL", "FDXM"}      # FinzData's own group first, its minis after its full-size markets
    assert order[4:] == ["ES", "NQ", "MES"]                                              # then Yahoo's, again the mini last
    # a market that already failed goes behind the healthy ones of its kind
    assert split.call_order(["CL", "FDAX"], g, tried={"CL": {"failed": True, "date": "2026-12-24"}}) == ["FDAX", "CL"]
    # asked today (the hourly top-up): behind the ones not yet asked, inside the tier
    assert split.call_order(["CL", "FDAX"], g, tried={"FDAX": {"date": "2026-12-24"}}, skip_day="2026-12-24") == ["CL", "FDAX"]
    # the stalest newest bar first
    assert split.call_order(["CL", "FDAX"], g, newest={"CL": "2026-12-23", "FDAX": "2026-12-21"}) == ["FDAX", "CL"]


def test_the_rotation_re_checks_the_one_asked_longest_ago_first_never_asked_before_asked():
    tried = {"ES": {"date": "2026-12-24"}, "NQ": {"date": "2026-12-20"}, "CL": {"date": "2026-12-22", "failed": True}}
    assert split.rotation(["ES", "NQ", "CL", "ZN"], tried=tried) == ["ZN", "NQ", "ES", "CL"]
    assert split.is_minor("MES") and split.is_minor("NIY") and not split.is_minor("ES") and not split.is_minor("NOPE")


# ---- Yahoo bars that are held back

def test_a_partial_bar_on_the_newest_session_holds_back_the_whole_market_that_session():
    f, y = both(month="2027-03", days=SESSIONS)
    f2, y2 = both(month="2027-06", code="ESM27", days=SESSIONS, base=300.0)
    y2[-1]["flag"] = "partial"
    nxt = y + y2
    assert resolvelib.doubtful_newest(nxt) == frozenset({("ES", SESSIONS[-1])})
    res = resolvelib.resolve({}, nxt, OK, hold=resolvelib.Hold(withheld=resolvelib.doubtful_newest(nxt)))
    dates = {m: max(c.bars) for m, c in res.contracts["ES"].items()}
    assert dates == {"2027-03": SESSIONS[-2], "2027-06": SESSIONS[-2]}                  # March's good newest bar waits too: the board never shows half a session
    # without the hold the good bar of March would lead
    res = resolvelib.resolve({}, nxt, OK)
    assert max(res.contracts["ES"]["2027-03"].bars) == SESSIONS[-1]


def test_a_partial_bar_on_an_older_session_holds_nothing_back():
    f, y = both(days=SESSIONS)
    y[3]["flag"] = "partial"
    assert resolvelib.doubtful_newest(y) == frozenset()


def test_a_spike_flag_or_a_jump_the_newest_bar_cannot_show_to_be_real_holds_the_market_back():
    f, y = both(days=SESSIONS)
    y[-1]["flag"] = "spike"
    assert resolvelib.doubtful_newest(y) == frozenset({("ES", SESSIONS[-1])})
    f, y = both(days=SESSIONS, yclose=lambda i: 100.0 if i < len(SESSIONS) - 1 else 130.0)        # +30 % on the newest day, nothing after it to confirm
    assert resolvelib.doubtful_newest(y) == frozenset({("ES", SESSIONS[-1])})
    f, y = both(days=SESSIONS, yclose=lambda i: 100.0 if i < len(SESSIONS) - 1 else 110.0)        # +10 %: a real move
    assert resolvelib.doubtful_newest(y) == frozenset()
    f, y = both(days=SESSIONS, yclose=lambda i: 100.0 if i < len(SESSIONS) - 2 else 130.0)        # the jump held for two days: it was real
    assert resolvelib.doubtful_newest(y) == frozenset()


def test_each_market_is_judged_on_its_own_newest_session():
    f, y = both(sym="ES", days=SESSIONS)
    f2, y2 = both(sym="CL", days=SESSIONS[:-1])
    y2[-1]["flag"] = "partial"                       # CL's newest Yahoo session is the 21st (one earlier); its bar is partial
    assert resolvelib.doubtful_newest(y + y2) == frozenset({("CL", SESSIONS[-2])})


def test_a_market_whose_yahoo_bars_disagree_gets_none_newer_than_finzdatas():
    f, y = both(days=SESSIONS[:-1])
    y = y + [yrow("ES", "ESH27", "2027-03", SESSIONS[-1], 999.0)]
    res = resolvelib.resolve(stored(*f), y, OK, hold=resolvelib.Hold(no_lead=frozenset({"ES"})))
    assert max(res.contracts["ES"]["2027-03"].bars) == SESSIONS[-2]
    assert max(resolvelib.resolve(stored(*f), y, OK).contracts["ES"]["2027-03"].bars) == SESSIONS[-1]      # an agreeing market may lead
    # behind FinzData's newest, Yahoo still fills (older days FinzData's window no longer has)
    older = [yrow("ES", "ESH27", "2027-03", "2026-11-02", 90.0)]
    res = resolvelib.resolve(stored(*f), y + older, OK, hold=resolvelib.Hold(no_lead=frozenset({"ES"})))
    assert "2026-11-02" in res.contracts["ES"]["2027-03"].bars


def test_a_market_is_as_current_as_its_most_active_contract_whichever_source_gave_the_bar():
    f, y = both(sym="ES", days=SESSIONS[:-1])
    _, y2 = both(sym="CL", days=SESSIONS)
    res = resolvelib.resolve(stored(*f), y + y2, OK)
    assert boardlib.headlines(res) == {"ES": ("2027-03", SESSIONS[-2]), "CL": ("2027-03", SESSIONS[-1])}
    # a thinner contract that got the new session does not make the market current while its most active one did not (its request failed)
    f1, _ = both(sym="ES", days=SESSIONS[:-1])
    f1 = [dict(b, volume=1000.0) for b in f1]
    _, y1 = both(sym="ES", days=SESSIONS[:-1])
    _, far = both(sym="ES", month="2027-06", code="ESM27", days=SESSIONS, base=300.0)
    res = resolvelib.resolve(stored(*f1), y1 + far, OK)
    assert boardlib.headlines(res)["ES"] == ("2027-03", SESSIONS[-2])
    assert max(res.contracts["ES"]["2027-06"].bars) == SESSIONS[-1]
    # a market with no live contract still has a date (its newest bar)
    assert boardlib.headlines(resolvelib.resolve({}, [], None)) == {}


# ---- volume

def test_a_yahoo_volume_on_a_contracts_newest_bar_is_not_used_and_an_earlier_one_is():
    f, y = both(days=SESSIONS[:6])
    for i, r in enumerate(y):
        r["volume"] = 1000.0 * (i + 1)
    res = resolvelib.resolve({}, y, OK)
    c = res.contracts["ES"]["2027-03"]
    assert [c.bars[d]["volume"] for d in sorted(c.bars)] == [1000.0, 2000.0, 3000.0, 4000.0, 5000.0, 0.0]
    assert c.bars[SESSIONS[5]]["status"] == "preliminary" and c.bars[SESSIONS[4]]["status"] == "final"
    # the row for the board shows no volume for the newest day, and the day before keeps its own
    row = boardlib._row(c, {d: i for i, d in enumerate(SESSIONS[:6])})
    assert row["volume"] == 0 and row["open_interest"] is None and row["price"] == 105.0


def test_a_volume_that_repeats_the_day_before_is_not_used_even_when_it_is_not_the_newest_bar():
    f, y = both(days=SESSIONS[:6])
    for r in y:
        r["volume"] = 5000.0
    y[2]["flag"], y[3]["flag"] = "vol_repeat", "vol_repeat"            # what flag_bars does to a volume equal to the bar before
    c = resolvelib.resolve({}, y, OK).contracts["ES"]["2027-03"]
    assert [c.bars[d]["volume"] for d in sorted(c.bars)] == [5000.0, 5000.0, 0.0, 0.0, 5000.0, 0.0]


def test_the_most_active_contract_is_not_decided_by_yahoos_newest_day_volume():
    d1, d2 = SESSIONS[-2], SESSIONS[-1]
    mar = [yrow("ES", "ESH27", "2027-03", d, c, volume=v) for d, c, v in ((d1, 100.0, 9000.0), (d2, 101.0, 9000.0))]       # the 2nd is a repeat
    jun = [yrow("ES", "ESM27", "2027-06", d, c, volume=v) for d, c, v in ((d1, 200.0, 3000.0), (d2, 201.0, 800000.0))]     # a bogus newest-day volume
    res = resolvelib.resolve({}, mar + jun, OK)
    live, newest, _ = boardlib.live_contracts(res.contracts["ES"])
    assert boardlib.most_active(live, newest).expiry_month == "2027-03"                  # ranked by the day before for both: 9,000 beats 3,000


def test_finzdata_wins_the_volume_where_it_has_the_bar():
    f, y = both(days=SESSIONS[:6])
    for r in y:
        r["volume"] = 123.0
    fb = stored(*[bar("ES", "ESH27", "2027-03", d, 100.0 + i, volume=777.0) for i, d in enumerate(SESSIONS[:6])])
    c = resolvelib.resolve(fb, y, OK).contracts["ES"]["2027-03"]
    assert {b["volume"] for b in c.bars.values()} == {777.0} and {b["source"] for b in c.bars.values()} == {"finzdata"}


def test_a_contract_that_stopped_earlier_with_a_partial_last_bar_holds_nothing_back():
    f, y = both(days=SESSIONS)
    f2, y2 = both(month="2027-01", code="ESF27", days=SESSIONS[:-4], base=300.0)       # an expiring contract that stopped trading four sessions before
    y2[-1]["flag"] = "partial"
    assert resolvelib.doubtful_newest(y + y2) == frozenset()


def test_a_contracts_own_newest_yahoo_volume_is_not_used_even_when_the_market_has_newer_days():
    f, y = both(days=SESSIONS)
    f2, y2 = both(month="2027-01", code="ESF27", days=SESSIONS[:-4], base=300.0)
    for r in y + y2:
        r["volume"] = 1000.0 + hash(r["date"] + r["contract"]) % 7
    res = resolvelib.resolve({}, y + y2, OK)
    old = res.contracts["ES"]["2027-01"]
    assert old.bars[max(old.bars)]["volume"] == 0.0 and old.bars[sorted(old.bars)[-2]]["volume"] > 0


def test_a_call_order_puts_a_market_asked_today_behind_a_fresher_one_only_in_the_top_up():
    g = split.Groups({"CL": split.Verdict(split.FINZ, "x"), "FDAX": split.Verdict(split.FINZ, "x")})
    newest = {"CL": "2026-12-20", "FDAX": "2026-12-22"}
    tried = {"CL": {"date": "2026-12-24"}}
    assert split.call_order(["CL", "FDAX"], g, newest, tried) == ["CL", "FDAX"]                      # the stalest first
    assert split.call_order(["CL", "FDAX"], g, newest, tried, skip_day="2026-12-24") == ["FDAX", "CL"]  # not when it was asked today already
