"""The Yahoo store: merge keeps every bar, files are rewritten only when something changed."""
import pyarrow.parquet as pq

from mich_futures.yahoo.store import SCHEMA, Store


def b(d, close, flag="", vol=1.0):
    return {"date": d, "open": close, "high": close + 1, "low": close - 1, "close": close, "volume": vol, "flag": flag}


def test_save_writes_the_documented_columns(tmp_path):
    s = Store(tmp_path)
    rows, changed = s.save("ES", "ESH27.CME", [b("2026-12-22", 100.0), b("2026-12-21", 99.0)])
    assert changed and [r["date"] for r in rows] == ["2026-12-21", "2026-12-22"]
    t = pq.read_table(s.bar_path("ESH27.CME"))
    assert t.schema.equals(SCHEMA)
    r = t.to_pylist()[0]
    assert (r["our_symbol"], r["yahoo_symbol"], r["contract"], r["expiry_month"], r["kind"], r["source"]) == \
        ("ES", "ESH27.CME", "ESH27", "2027-03", "contract", "yahoo")


def test_front_series_has_no_expiry(tmp_path):
    s = Store(tmp_path)
    rows, _ = s.save("ES", "ES=F", [b("2026-12-22", 100.0)])
    assert (rows[0]["contract"], rows[0]["expiry_month"], rows[0]["kind"]) == ("ES=F", "", "front")


def test_same_data_again_changes_nothing(tmp_path):
    s = Store(tmp_path)
    s.save("ES", "ESH27.CME", [b("2026-12-21", 99.0), b("2026-12-22", 100.0)])
    p = s.bar_path("ESH27.CME")
    before = (p.read_bytes(), p.stat().st_mtime_ns)
    _, changed = s.save("ES", "ESH27.CME", [b("2026-12-21", 99.0), b("2026-12-22", 100.0)])
    assert not changed and (p.read_bytes(), p.stat().st_mtime_ns) == before


def test_old_bars_yahoo_no_longer_serves_are_kept_and_served_dates_are_updated(tmp_path):
    s = Store(tmp_path)
    s.save("ES", "ESH27.CME", [b("2026-12-01", 90.0), b("2026-12-02", 91.0), b("2026-12-03", 92.0)])
    rows, changed = s.save("ES", "ESH27.CME", [b("2026-12-03", 92.5), b("2026-12-04", 93.0)])      # window moved; one bar corrected
    assert changed
    assert [(r["date"], r["close"]) for r in rows] == [("2026-12-01", 90.0), ("2026-12-02", 91.0), ("2026-12-03", 92.5), ("2026-12-04", 93.0)]
    assert [r["close"] for r in s.load("ESH27.CME")] == [90.0, 91.0, 92.5, 93.0]


def test_an_empty_answer_keeps_what_we_have(tmp_path):
    s = Store(tmp_path)
    s.save("ES", "ESH27.CME", [b("2026-12-01", 90.0)])
    rows, changed = s.save("ES", "ESH27.CME", [])
    assert not changed and len(rows) == 1


def test_flags_follow_the_merged_series(tmp_path):
    s = Store(tmp_path)
    s.save("ES", "ESH27.CME", [b("2026-12-01", 100.0), b("2026-12-02", 160.0), b("2026-12-03", 101.0)])
    assert [r["flag"] for r in s.load("ESH27.CME")] == ["", "spike", ""]
    s.save("ES", "ESH27.CME", [b("2026-12-02", 100.5)])                 # corrected: no spike any more
    assert [r["flag"] for r in s.load("ESH27.CME")] == ["", "", ""]


def test_symbols_cannot_escape_the_folder(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        Store(tmp_path).bar_path("../x")


def test_combined_files_split_contracts_and_front(tmp_path):
    s = Store(tmp_path)
    s.save("ES", "ESH27.CME", [b("2026-12-22", 100.0)])
    s.save("ES", "ESM27.CME", [b("2026-12-22", 101.0)])
    s.save("ES", "ES=F", [b("2026-12-22", 99.0), b("2026-12-21", 98.0)])
    s.save("CL", "CLG27.NYM", [b("2026-12-22", 70.0)])
    counts = s.build_combined()
    assert counts == {"contract": 3, "front": 2}
    t = pq.read_table(tmp_path / "contract_bars.parquet").to_pylist()
    assert [(r["our_symbol"], r["contract"]) for r in t] == [("CL", "CLG27"), ("ES", "ESH27"), ("ES", "ESM27")]
    f = pq.read_table(tmp_path / "front_bars.parquet").to_pylist()
    assert [r["date"] for r in f] == ["2026-12-21", "2026-12-22"]


def test_combined_files_exist_even_when_empty(tmp_path):
    assert Store(tmp_path).build_combined() == {"contract": 0, "front": 0}
    assert pq.read_table(tmp_path / "contract_bars.parquet").num_rows == 0


def test_catalogue_round_trip_is_stable(tmp_path):
    s = Store(tmp_path)
    cat = s.load_catalogue()
    assert cat["symbols"] == {}
    cat["symbols"]["ESH27.CME"] = {"status": "found", "bars": 3}
    assert s.save_catalogue(cat) and not s.save_catalogue(cat)
    assert s.load_catalogue()["symbols"]["ESH27.CME"]["bars"] == 3


def test_reflag_all_applies_new_rules_to_stored_files(tmp_path):
    import pyarrow as pa
    from mich_futures.yahoo.store import table_bytes
    s = Store(tmp_path)
    s.save("ES", "ESH27.CME", [b("2026-12-01", 100.0), b("2026-12-02", 160.0), b("2026-12-03", 101.0)])
    p = s.bar_path("ESH27.CME")
    rows = pq.read_table(p).to_pylist()
    for r in rows:
        r["flag"] = ""                                                   # as if written before the spike rule existed
    p.write_bytes(table_bytes(pa.Table.from_pylist(rows, schema=SCHEMA)))
    assert s.reflag_all() == 1
    assert [r["flag"] for r in s.load("ESH27.CME")] == ["", "spike", ""]
    assert s.reflag_all() == 0
