"""Contract codes, expiry months and which codes get asked for."""
from datetime import date

import pytest

from mich_futures.yahoo import contracts as c


def test_codes_and_symbols():
    assert c.contract_code("ES", 3, 2027) == "ESH27"
    assert c.yahoo_symbol("6E", 12, 2026, "CME") == "6EZ26.CME"
    assert c.contract_code("CL", 1, 2030) == "CLF30"
    assert [c.month_code(m) for m in range(1, 13)] == list("FGHJKMNQUVXZ")
    with pytest.raises(ValueError):
        c.month_code(13)


@pytest.mark.parametrize("code,expected", [
    ("ESH27", ("ES", 3, 2027)),
    ("ESH27.CME", ("ES", 3, 2027)),
    ("6EZ26.CME", ("6E", 12, 2026)),         # root starts with a digit
    ("M2KU27.CME", ("M2K", 9, 2027)),        # digit inside the root
    ("GFF27.CME", ("GF", 1, 2027)),          # root ends in a month letter: only the last three characters are month + year
    ("ZBM28.CBT", ("ZB", 6, 2028)),
    ("DXZ27.NYB", ("DX", 12, 2027)),
])
def test_parse_contract(code, expected):
    assert c.parse_contract(code) == expected


@pytest.mark.parametrize("bad", ["ES=F", "ESH7", "ESA27", "H27", "esh27", "ESH2027", ""])
def test_parse_contract_refuses(bad):
    with pytest.raises(ValueError):
        c.parse_contract(bad)


def test_expiry_month():
    assert c.expiry_month("ESH27.CME") == "2027-03"
    assert c.expiry_month("CLF28.NYM") == "2028-01"       # named by its month, though it stops trading the month before
    assert c.expiry_month("NGZ35") == "2035-12"


def test_round_trip_every_month():
    for y in (2026, 2031):
        for m in range(1, 13):
            sym = c.yahoo_symbol("ZC", m, y, "CBT")
            assert c.parse_contract(sym) == ("ZC", m, y)
            assert c.expiry_month(sym) == f"{y}-{m:02d}"


def test_front_and_split():
    assert c.is_front("ES=F") and not c.is_front("ESH27.CME")
    assert c.split_symbol("ESH27.CME") == ("ESH27", "CME")
    assert c.split_symbol("ES=F") == ("ES=F", "")


def drive(root, today, exists, **kw):
    """Run a Discovery against a set of existing symbols; returns the symbols asked for and the ones found."""
    d = c.Discovery(root, "X", today, **kw)
    asked, found = [], []
    while (s := d.next_symbol()) is not None:
        asked.append(s)
        ok = s in exists
        if ok:
            found.append(s)
        d.report(ok)
    return asked, found


def test_discovery_quarterly_market_probes_cycle_only_after_two_years():
    today = date(2026, 12, 24)
    exists = {f"ES{m}{y}.X" for y in (27, 28) for m in "HMUZ"} | {"ESZ26.X"}
    asked, found = drive("ES", today, exists)
    assert sorted(found) == sorted(exists)
    # 2026 and 2027 month by month (24 codes), 2028 only H M U Z, 2029 asked for H M U Z and found nothing: stop
    assert len(asked) == 24 + 4 + 4
    assert asked[-4:] == ["ESH29.X", "ESM29.X", "ESU29.X", "ESZ29.X"]
    assert not any(s.endswith("30.X") for s in asked)


def test_discovery_monthly_market_walks_every_month_until_the_listing_ends():
    today = date(2026, 12, 24)
    exists = {f"CL{c.month_code(m)}{y % 100}.X" for y in range(2027, 2031) for m in range(1, 13)}
    asked, found = drive("CL", today, exists)
    assert len(found) == 48
    assert "CLF31.X" in asked and "CLF32.X" not in asked      # first empty year ends the walk


def test_discovery_nothing_listed_stops_after_two_years():
    asked, found = drive("ZZ", date(2026, 12, 24), set())
    assert found == [] and len(asked) == 24


def test_discovery_respects_last_year_cap():
    exists = {f"ZN{m}{y}.X" for y in range(27, 60) for m in "HMUZ"}
    asked, found = drive("ZN", date(2026, 12, 24), exists, last_year=2030)
    assert max(c.parse_contract(s)[2] for s in asked) == 2030


def test_discovery_handles_a_year_that_only_lists_december():
    today = date(2026, 12, 24)
    exists = {f"CL{c.month_code(m)}27.X" for m in range(1, 13)} | {"CLZ28.X", "CLZ29.X"}
    _, found = drive("CL", today, exists)
    assert "CLZ29.X" in found


def test_discovery_can_look_back_at_expired_years_without_ending_the_walk_on_them():
    today = date(2026, 12, 24)
    exists = {"ESZ25.X", "ESH27.X"}
    asked, found = drive("ES", today, exists, first_year=2024)
    assert asked[0] == "ESF24.X" and "ESZ25.X" in found and "ESH27.X" in found
    assert asked.index("ESF26.X") > asked.index("ESZ25.X")


def test_years_outside_2000_2099_are_refused():
    with pytest.raises(ValueError):
        c.contract_code("ES", 3, 1999)
    with pytest.raises(ValueError):
        c.yahoo_symbol("ES", 3, 2100, "CME")
    asked, _ = drive("ES", date(2026, 12, 24), set(), first_year=1980)
    assert asked[0] == "ESF00.X"
