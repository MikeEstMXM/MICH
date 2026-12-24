"""CFTC client: query shape, parsing, merge, parquet round trip (network faked)."""
from datetime import date
from urllib.parse import unquote_plus

import pytest

from mich_futures import cftc
from mich_futures.definitions import AM, LEV, MM


def test_fetch_asks_each_dataset_for_its_codes_and_participant_columns(monkeypatch):
    urls = []

    def fake(url, tries=4):
        urls.append(unquote_plus(url))
        return [{"cftc_contract_market_code": "1170E1", "report_date_as_yyyy_mm_dd": "2026-12-15T00:00:00.000",
                 "open_interest_all": "1000", "lev_money_positions_long": "100", "lev_money_positions_short": "300",
                 "asset_mgr_positions_long": "10", "asset_mgr_positions_short": "5", "m_money_positions_long_all": "7",
                 "m_money_positions_short_all": "3"}]
    monkeypatch.setattr(cftc, "_get_json", fake)
    rows = cftc.fetch(date(2026, 12, 24))
    assert len(urls) == 3 and all("publicreporting.cftc.gov/resource/" in u for u in urls)
    assert any("gpe5-46if.json" in u and "asset_mgr_positions_long" in u and "'13874A'" in u for u in urls)
    assert any("gpe5-46if.json" in u and "lev_money_positions_long" in u and "'1170E1'" in u for u in urls)
    assert any("72hh-3qpy.json" in u and "m_money_positions_long_all" in u and "'088691'" in u for u in urls)
    assert all("report_date_as_yyyy_mm_dd >= '2022-" in u for u in urls)               # about four years back
    lev = [r for r in rows if r[1] == "Leveraged Funds"][0]
    assert lev == ("gpe5-46if", "Leveraged Funds", "1170E1", "2026-12-15", 1000.0, 100.0, 300.0)
    assert {r[1] for r in rows} == {AM[1], LEV[1], MM[1]}


def test_fetch_with_no_rows_is_an_error(monkeypatch):
    monkeypatch.setattr(cftc, "_get_json", lambda url, tries=4: [])
    with pytest.raises(cftc.CftcError):
        cftc.fetch(date(2026, 12, 24))


def test_merge_new_wins_and_history_is_oldest_first(tmp_path):
    a = [("gpe5-46if", "Asset Manager", "13874A", "2026-12-08", 10.0, 5.0, 1.0)]
    b = [("gpe5-46if", "Asset Manager", "13874A", "2026-12-08", 10.0, 6.0, 1.0),
         ("gpe5-46if", "Asset Manager", "13874A", "2026-12-01", 10.0, 4.0, 1.0)]
    m = cftc.merge(a, b)
    assert len(m) == 2 and m[1][5] == 6.0
    h = cftc.history(m)[("gpe5-46if", "Asset Manager", "13874A")]
    assert [r["date"] for r in h] == ["2026-12-01", "2026-12-08"]
    p = tmp_path / "c.parquet"
    p.write_bytes(cftc.to_parquet_bytes(m))
    assert cftc.from_parquet(p) == m and cftc.from_parquet(tmp_path / "none.parquet") == []


def test_an_error_object_from_socrata_is_a_cftc_error_not_a_crash(monkeypatch):
    monkeypatch.setattr(cftc, "_get_json", lambda url, tries=4: {"error": True, "message": "Query coordinator error"})
    with pytest.raises(cftc.CftcError):
        cftc.fetch(date(2026, 12, 24))
