"""The OptionsDX ingest (worker/scripts/ingest_optionsdx.py): the rules on a small month in the vendor's text format, and the whole run (7z archive -> parquet folder)
including what it must refuse. No real data needed; the end-to-end test needs `7z`."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ingest_optionsdx.py"
spec = importlib.util.spec_from_file_location("ingest_optionsdx", SCRIPT)
io = importlib.util.module_from_spec(spec)
spec.loader.exec_module(io)

HEAD = ("[QUOTE_UNIXTIME], [QUOTE_READTIME], [QUOTE_DATE], [QUOTE_TIME_HOURS], [UNDERLYING_LAST], [EXPIRE_DATE], [EXPIRE_UNIX], [DTE], [C_DELTA], [C_GAMMA], [C_VEGA], [C_THETA], "
        "[C_RHO], [C_IV], [C_VOLUME], [C_LAST], [C_SIZE], [C_BID], [C_ASK], [STRIKE], [P_BID], [P_ASK], [P_SIZE], [P_LAST], [P_DELTA], [P_GAMMA], [P_VEGA], [P_THETA], [P_RHO], [P_IV], "
        "[P_VOLUME], [STRIKE_DISTANCE], [STRIKE_DISTANCE_PCT]")
UNIX = {"2012-01-03": 1325624400, "2012-01-04": 1325710800, "2012-07-04": 1341432000, "2012-07-05": 1341518400}   # 16:00 New York, winter and summer


def line(day: str, exp: str, strike: float, c_bid="1.0", c_ask="1.2", p_bid="0.5", p_ask="0.7", spot=50.0, c_iv="0.25", c_delta="0.5", p_iv="0.26") -> str:
    f = lambda x: x if x != "" else " "
    return (f"{UNIX[day]}, {day} 16:00, {day}, 16.000000, {spot}, {exp}, 0, 30.0, {f(c_delta)}, 0.01, 0.02, -0.01, 0.01, {f(c_iv)}, , 0.0, 1 x 1, {f(c_bid)}, {f(c_ask)}, {strike}, "
            f"{f(p_bid)}, {f(p_ask)}, 1 x 1, 0.0, -0.4, 0.01, 0.02, -0.01, -0.01, {f(p_iv)}, , 1.0, 0.02")


def month(rows: list[str]) -> str:
    return "\r\n".join([HEAD] + rows) + "\r\n"


SESSIONS = {"2012-01-03", "2012-01-04", "2012-07-05"}   # 2012-07-04 is a holiday


def read(tmp_path: Path, rows: list[str]) -> pd.DataFrame:
    f = tmp_path / "m.txt"
    f.write_text(month(rows))
    return io.read_month(f)


def test_the_rules_on_a_small_month(tmp_path):
    rows = [
        line("2012-01-03", "2012-02-17", 50.0),                                    # fine
        line("2012-01-03", "2012-02-17", 56.5, c_bid="3.0", c_ask="2.0"),          # crossed call: only the put is written
        line("2012-01-03", "2012-02-17", 57.0, c_bid="0.0", c_ask="0.0"),          # zero ask: only the put is written
        line("2012-01-03", "2012-02-17", 57.5, c_bid="", c_ask=""),                # empty quote: only the put is written
        line("2012-01-03", "2012-02-17", 58.0, p_bid="0.0", p_ask="0.05"),         # one-sided put is kept
        line("2012-01-03", "2012-02-17", 58.5, c_iv="", c_delta=""),               # empty IV and delta on a quoted call: counted as filled
        line("2012-01-03", "2012-02-17", 50.0),                                    # the same (date, expiry, strike) again: dropped
        line("2012-01-04", "2012-02-17", -1.0),                                    # a strike <= 0: dropped
        line("2012-07-04", "2012-08-17", 50.0),                                    # a day the exchange was closed: dropped whole
    ]
    cleaned, stats = io.clean_month(read(tmp_path, rows), SESSIONS)
    by = {s["date"]: s for s in stats}
    assert set(by) == {"2012-01-03", "2012-01-04", "2012-07-04"} and not by["2012-07-04"]["session"] and by["2012-07-04"]["written"] == 0
    d = by["2012-01-03"]
    assert d["raw_rows"] == 7 and d["duplicates"] == 1 and d["call_quotes"] == 6
    assert d["call_crossed"] == 1 and d["call_zero_ask"] == 1 and d["call_nan"] == 1 and d["call_written"] == 3
    assert d["put_written"] == 6 and d["put_one_sided"] == 1
    assert d["call_iv_filled"] == 1 and d["call_delta_filled"] == 1 and d["written"] == 9
    assert by["2012-01-04"]["bad_strike_or_spot"] == 1
    assert set(cleaned["QUOTE_DATE"]) == {"2012-01-03"}   # the 07-04 holiday and the only (bad) row of 01-04 are gone


needs_7z = pytest.mark.skipif(shutil.which("7z") is None, reason="7z is not installed")


def archive(tmp_path: Path, name: str, rows: list[str]) -> Path:
    d = tmp_path / "arc"
    d.mkdir(exist_ok=True)
    txt = tmp_path / f"{name}.txt"
    txt.write_text(month(rows))
    subprocess.run(["7z", "a", "-bd", str(d / f"{name}.7z"), str(txt)], check=True, stdout=subprocess.DEVNULL)
    return d


@pytest.fixture
def stub(monkeypatch, tmp_path):
    monkeypatch.setattr(io, "nyse_sessions", lambda first=io.FIRST, last=io.LAST: SESSIONS)
    return tmp_path


def run(tmp_path: Path, arcs: Path, **kw) -> None:
    io.ingest("QQQ", arcs, tmp_path / "out", tmp_path / "work", kw.get("replace", False), kw.get("allow_shrink", False), tmp_path / "days.csv")


@needs_7z
def test_a_whole_run_writes_citronixs_files_and_only_the_sessions(stub):
    tmp_path = stub
    rows = [line("2012-01-03", "2012-02-17", 56.5), line("2012-01-03", "2012-02-17", 57.0, c_bid="3.0", c_ask="2.0"), line("2012-01-04", "2012-02-17", 50.0), line("2012-07-04", "2012-08-17", 50.0)]
    run(tmp_path, archive(tmp_path, "qqq_eod_201201", rows))
    out = tmp_path / "out" / "QQQ"
    assert sorted(p.stem for p in out.glob("*.parquet")) == ["2012-01-03", "2012-01-04"] and not (tmp_path / "out" / ".stage-QQQ").exists()
    t = pq.read_table(out / "2012-01-03.parquet")
    assert t.schema.names == io.EXPECTED_SCHEMA and {f.name: str(f.type) for f in t.schema} == io.EXPECTED_TYPES
    df = t.to_pandas()
    assert len(df) == 3 and set(df["occ_symbol"]) == {"QQQ120217C00056500", "QQQ120217P00056500", "QQQ120217P00057000"}   # strike x 1000 in 8 digits; the crossed call is not written
    assert (df["ask"] > 0).all() and (df["ask"] >= df["bid"]).all() and set(df["underlying_symbol"]) == {"QQQ"} and df["underlying_price"].nunique() == 1
    assert str(df["snapshot_timestamp"].iloc[0]) == "2012-01-03 21:00:00+00:00"                                        # 16:00 New York in winter
    # the per-day table says what happened to every vendor date, the holiday included
    days = pd.read_csv(tmp_path / "days.csv").set_index("date")
    assert list(days.index) == ["2012-01-03", "2012-01-04", "2012-07-04"] and not days.loc["2012-07-04", "session"] and days.loc["2012-01-03", "written"] == 3
    # the quarantine and audit are per month file
    assert (tmp_path / "work" / "quarantine" / "QQQ" / "qqq_eod_201201_quarantine.parquet").exists()


@needs_7z
def test_summer_sessions_are_20_utc(stub):
    tmp_path = stub
    run(tmp_path, archive(tmp_path, "m", [line("2012-07-05", "2012-08-17", 50.0)]))
    assert str(pq.read_table(tmp_path / "out" / "QQQ" / "2012-07-05.parquet").to_pandas()["snapshot_timestamp"].iloc[0]) == "2012-07-05 20:00:00+00:00"


@needs_7z
def test_it_refuses_to_publish_nothing_or_less_than_what_is_there_or_to_overwrite(stub):
    tmp_path = stub
    good = archive(tmp_path, "good", [line("2012-01-03", "2012-02-17", 50.0), line("2012-01-04", "2012-02-17", 50.0)])
    run(tmp_path, good)
    out = tmp_path / "out" / "QQQ"
    with pytest.raises(SystemExit, match="not empty"):
        run(tmp_path, good)                                           # an existing folder needs --replace
    small = tmp_path / "small"
    small.mkdir()
    one = archive(small, "one", [line("2012-01-03", "2012-02-17", 50.0)])
    with pytest.raises(SystemExit, match="refusing"):
        run(tmp_path, one, replace=True)                              # fewer sessions than the folder it would replace
    assert len(list(out.glob("*.parquet"))) == 2 and not (tmp_path / "out" / "QQQ.prev").exists()
    run(tmp_path, one, replace=True, allow_shrink=True)
    assert len(list(out.glob("*.parquet"))) == 1 and len(list((tmp_path / "out" / "QQQ.prev").glob("*.parquet"))) == 2   # the old one is kept
    with pytest.raises(SystemExit, match="QQQ.prev already exists"):
        run(tmp_path, good, replace=True, allow_shrink=True)
    empty = tmp_path / "empty"
    empty.mkdir()
    bad = archive(empty, "bad", [line("2012-01-03", "2012-02-17", 50.0, c_bid="0.0", c_ask="0.0", p_bid="0.0", p_ask="0.0")])
    shutil.rmtree(tmp_path / "out")
    with pytest.raises(SystemExit, match="nothing was written"):
        run(tmp_path, bad)
    assert not (tmp_path / "out" / "QQQ").exists()                    # no empty folder is left behind for the worker to find


@needs_7z
def test_an_archive_with_no_text_file_and_a_folder_with_no_archive_are_errors(stub):
    tmp_path = stub
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "a.bin").write_text("x")
    d = tmp_path / "arc2"
    d.mkdir()
    subprocess.run(["7z", "a", "-bd", str(d / "a.7z"), str(tmp_path / "x" / "a.bin")], check=True, stdout=subprocess.DEVNULL)
    with pytest.raises(SystemExit, match="no .txt"):
        run(tmp_path, d)
    with pytest.raises(SystemExit, match="no .7z archive"):
        run(tmp_path, tmp_path / "x")
