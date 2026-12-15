"""Per-symbol stores, bounds and the runner child serving two symbols. Plumbing data for QQQ is citronix's synthetic set moved into 2023
(conftest.make_mini_qqq): it proves the wiring and is never served."""
from __future__ import annotations

from datetime import date

import pytest

from mich_composer.spec import SpecError
from mich_composer.templates import by_builtin
from mich_worker.cache import Cache
from mich_worker.jobs import Jobs
from mich_worker.runner import RunnerHandle
from mich_worker.symbols import build_stores, describe

from .conftest import fixtures_dir, make_mini_qqq, needs_data, needs_qqq_synthetic, qqq_synthetic_dir

pytestmark = [needs_data, needs_qqq_synthetic]
QQQ_COLLAR = {**by_builtin("SPY_30D_95_110_COLLAR"), "underlying": "QQQ", "name": "q"}


@pytest.fixture
def registry():
    from options_backtester.instruments.master import InstrumentMaster
    saved = dict(InstrumentMaster._registry)
    yield InstrumentMaster
    InstrumentMaster._registry.clear()
    InstrumentMaster._registry.update(saved)


@pytest.fixture(scope="module")
def options_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("options")
    make_mini_qqq(root / "QQQ", 90)
    return root


def spy_env():
    return {"CITRONIX_HISTORICAL_DATA_DIR": str(fixtures_dir() / "options_data" / "SPY")}


def test_without_a_qqq_folder_only_spy_is_served(tmp_path, monkeypatch, registry):
    monkeypatch.setenv("CITRONIX_HISTORICAL_DATA_DIR", spy_env()["CITRONIX_HISTORICAL_DATA_DIR"])
    stores, problems = build_stores({"MICH_OPTIONS_DIR": str(tmp_path)})
    assert problems == {} and list(stores) == ["SPY"] and describe(stores)["SPY"]["first"] == "2010-01-04" and describe(stores)["SPY"]["last"] == "2023-12-29"


def test_a_qqq_folder_adds_qqq_with_the_shared_rates_the_real_dividends_and_its_own_bounds(options_root, monkeypatch, registry):
    monkeypatch.setenv("CITRONIX_HISTORICAL_DATA_DIR", spy_env()["CITRONIX_HISTORICAL_DATA_DIR"])
    stores, problems = build_stores({"MICH_OPTIONS_DIR": str(options_root)})
    assert problems == {} and list(stores) == ["SPY", "QQQ"]
    d = describe(stores)
    assert d["QQQ"]["sessions"] == 90 and d["QQQ"]["first"] == "2023-01-03" and d["QQQ"]["last"] <= "2023-12-29"
    assert stores["QQQ"]._rates and stores["QQQ"]._rates == stores["SPY"]._rates          # the T-bill series of SPY's fixtures, not a flat 4.5%
    assert registry.get_dividend("QQQ", date(2023, 12, 18)) == 0.80826 and registry.get_dividend("SPY", date(2023, 12, 15)) == 1.906


def test_rates_are_always_spys_even_with_a_stray_rates_file_where_citronix_looks(options_root, tmp_path, monkeypatch, registry):
    """citronix reads <data folder>/../../DGS3MO.csv: a different file there must not change QQQ's rates."""
    from options_backtester.runner import historical_engine as he
    monkeypatch.setenv("CITRONIX_HISTORICAL_DATA_DIR", spy_env()["CITRONIX_HISTORICAL_DATA_DIR"])
    root = tmp_path / "x" / "options"
    root.mkdir(parents=True)
    (root / "QQQ").symlink_to(options_root / "QQQ")
    (tmp_path / "x" / "DGS3MO.csv").write_text("DATE,DGS3MO\n2023-01-03,9.99\n")
    assert he.HistoricalDataStore(root / "QQQ")._rates == {date(2023, 1, 3): 0.0999}      # citronix on its own would use the stray file
    stores, problems = build_stores({"MICH_OPTIONS_DIR": str(root)})
    assert problems == {} and stores["QQQ"]._rates == stores["SPY"]._rates and len(stores["QQQ"]._rates) > 1000


def test_synthetic_2024_data_is_not_served_as_qqq_and_spy_keeps_running(tmp_path, monkeypatch, registry):
    monkeypatch.setenv("CITRONIX_HISTORICAL_DATA_DIR", spy_env()["CITRONIX_HISTORICAL_DATA_DIR"])
    (tmp_path / "QQQ").symlink_to(qqq_synthetic_dir())
    stores, problems = build_stores({"MICH_OPTIONS_DIR": str(tmp_path)})
    assert list(stores) == ["SPY"] and "synthetic and must not be used" in problems["QQQ"]
    assert registry.get_dividend("QQQ", date(2023, 12, 18)) != 0.80826      # nothing was installed for the refused symbol


def test_a_bad_qqq_folder_is_reported_and_leaves_spy_alone(tmp_path, monkeypatch, registry):
    monkeypatch.setenv("CITRONIX_HISTORICAL_DATA_DIR", spy_env()["CITRONIX_HISTORICAL_DATA_DIR"])
    (tmp_path / "QQQ").mkdir()
    (tmp_path / "QQQ" / "2023-01-03.parquet").write_bytes(b"not a parquet file")
    stores, problems = build_stores({"MICH_OPTIONS_DIR": str(tmp_path)})
    assert list(stores) == ["SPY"] and "QQQ" in problems
    (tmp_path / "QQQ" / "2023-01-03.parquet").unlink()
    (tmp_path / "QQQ" / "chain.parquet").write_bytes(b"x")           # a name that is no date
    stores, problems = build_stores({"MICH_OPTIONS_DIR": str(tmp_path)})
    assert list(stores) == ["SPY"] and "QQQ" in problems


def test_a_folder_that_holds_another_symbols_options_is_not_served_as_qqq(tmp_path, monkeypatch, registry):
    monkeypatch.setenv("CITRONIX_HISTORICAL_DATA_DIR", spy_env()["CITRONIX_HISTORICAL_DATA_DIR"])
    (tmp_path / "QQQ").mkdir()
    for f in sorted((fixtures_dir() / "options_data" / "SPY").glob("2020-01-0*.parquet"))[:3]:
        (tmp_path / "QQQ" / f.name).symlink_to(f)
    stores, problems = build_stores({"MICH_OPTIONS_DIR": str(tmp_path)})
    assert list(stores) == ["SPY"] and "does not hold QQQ options" in problems["QQQ"]


def test_the_dividend_window_is_the_one_the_file_declares_not_its_first_ex_date(tmp_path):
    from datetime import date
    from mich_worker.symbols import dividend_window
    assert dividend_window("QQQ") == (date(2012, 1, 1), date(2023, 12, 31))   # QQQ's first 2012 ex-date is 03-16: data from 2012-01-03 is complete
    (tmp_path / "XYZ.csv").write_text("ex_date,amount,source\n2020-03-20,0.5,x\n2020-06-19,0.6,x\n")
    assert dividend_window("XYZ", tmp_path) == (date(2020, 3, 20), date(2020, 6, 19))   # no declared window: the first and last ex-date
    (tmp_path / "XYZ.csv").write_text("# covers: 2020-01-01..2020-12-31 (x)\nex_date,amount,source\n2020-03-20,0.5,x\n")
    assert dividend_window("XYZ", tmp_path) == (date(2020, 1, 1), date(2020, 12, 31))


def test_a_declared_window_that_does_not_hold_the_files_own_ex_dates_is_an_error(tmp_path):
    from datetime import date
    from mich_worker.symbols import _checked_window, load_dividends
    (tmp_path / "XYZ.csv").write_text("# covers: 2020-04-01..2020-12-31 (x)\nex_date,amount,source\n2020-03-20,0.5,x\n")
    with pytest.raises(ValueError, match="declares it covers"):
        _checked_window("XYZ", load_dividends("XYZ", tmp_path), tmp_path)
    (tmp_path / "XYZ.csv").write_text("# covers: 2020-01-01..2020-12-31 (x)\nex_date,amount,source\n2020-03-20,0.5,x\n")
    assert _checked_window("XYZ", load_dividends("XYZ", tmp_path), tmp_path) == (date(2020, 1, 1), date(2020, 12, 31))
    assert _checked_window("QQQ", load_dividends("QQQ")) == (date(2012, 1, 1), date(2023, 12, 31))


def test_data_that_starts_before_the_dividend_series_is_not_served(tmp_path, monkeypatch, registry):
    monkeypatch.setenv("CITRONIX_HISTORICAL_DATA_DIR", spy_env()["CITRONIX_HISTORICAL_DATA_DIR"])
    import pandas as pd
    (tmp_path / "QQQ").mkdir()
    src = sorted(make_mini_qqq(tmp_path / "mini", 3).glob("*.parquet"))
    for k, f in enumerate(src):          # the same three sessions, dated 2011 (the dividend file covers 2012-01-01 on)
        df = pd.read_parquet(f)
        df.to_parquet(tmp_path / "QQQ" / f"2011-01-0{k + 3}.parquet", index=False)
    stores, problems = build_stores({"MICH_OPTIONS_DIR": str(tmp_path)})
    assert list(stores) == ["SPY"] and "before the dividend series" in problems["QQQ"]


@pytest.fixture(scope="module")
def runner(options_root):
    r = RunnerHandle({**spy_env(), "MICH_OPTIONS_DIR": str(options_root)})
    r.start()
    assert r.error is None, r.error
    yield r
    r.stop()


def test_the_child_reports_each_symbols_bounds_and_keeps_spys_top_level_keys(runner):
    assert runner.info["first"] == "2010-01-04" and runner.info["sessions"] > 3000       # the keys that always meant SPY
    assert runner.info["problems"] == {} and set(runner.info["symbols"]) == {"SPY", "QQQ"} and runner.bounds()["QQQ"][0] == "2023-01-03" and runner.bounds()["SPY"] == ("2010-01-04", "2023-12-29")


def test_a_qqq_job_runs_on_qqq_data_against_a_qqq_benchmark(runner):
    out = runner.run(QQQ_COLLAR, "2023-01-03", "2023-05-15", 120)
    assert out["ok"], out
    core = out["core"]
    assert core["range"]["from"] == "2023-01-03" and core["range"]["sessions"] > 60
    spy = runner.run({**by_builtin("SPY_30D_95_110_COLLAR")}, "2023-01-03", "2023-05-15", 120)
    assert spy["ok"] and spy["core"]["stats"]["benchmark"]["end_value"] != core["stats"]["benchmark"]["end_value"]   # each against its own buy and hold
    assert core["stats"]["portfolio"]["end_value"] != spy["core"]["stats"]["portfolio"]["end_value"]


def test_a_job_for_a_symbol_the_worker_has_no_data_for_is_an_error_not_spy(tmp_path):
    r = RunnerHandle({**spy_env(), "MICH_OPTIONS_DIR": str(tmp_path)})    # a folder with no QQQ in it
    r.start()
    try:
        assert r.error is None and list(r.info["symbols"]) == ["SPY"]
        out = r.run(QQQ_COLLAR, "2023-01-03", "2023-05-15", 60)
        assert not out["ok"] and "no QQQ options data" in out["error"]
    finally:
        r.stop()


def test_the_queue_checks_a_jobs_dates_against_its_symbols_window(runner, tmp_path):
    jobs = Jobs(Cache(tmp_path, "c" * 40, "t"), lambda *a: {"ok": False, "error": "x", "seconds": 0}, bounds=runner.bounds)
    with pytest.raises(SpecError) as e:
        jobs.submit(QQQ_COLLAR, "2022-06-01", "2023-03-01")       # SPY could run this; QQQ's data starts 2023-01-03
    assert e.value.errors[0]["field"] == "from" and "2023-01-03" in e.value.errors[0]["message"]
    jobs.submit(by_builtin("SPY_30D_95_110_COLLAR"), "2022-06-01", "2023-03-01")
    jobs.submit(QQQ_COLLAR, "2023-01-03", "2023-03-01")
