"""The conversion from a citronix run to a MICH-shaped result, and the files the pre-run script publishes."""
from __future__ import annotations

import json
import shutil
from datetime import date

import pytest

from mich_engine.metrics import compute_metrics, drawdown_series
from scripts import run_options as ro
from ..options_kit import PERIODS, build, fake_run, sessions, strategy_entry

DAYS = sessions(date(2020, 1, 2), 260)
PERIOD = {"id": "2020", "label": "2020", "from": DAYS[0].isoformat(), "to": DAYS[-1].isoformat(), "sessions": len(DAYS)}


def conv(drift=0.0003, bench_drift=0.0005):
    return ro.convert(strategy_entry("TREND_PUT_SPREAD"), PERIOD, fake_run("X", DAYS, drift), fake_run("SPY_BUY_HOLD", DAYS, bench_drift))


def test_series_start_at_the_amount_and_follow_the_nav():
    run = fake_run("X", DAYS, 0.0003)
    r = ro.convert(strategy_entry("X"), PERIOD, run, fake_run("SPY_BUY_HOLD", DAYS, 0.0005))
    assert r["amount"] == ro.AMOUNT == 10_000
    nav0, nav = run["equity_curve"][0]["nav"], [p["nav"] for p in run["equity_curve"]]
    assert r["series"]["portfolio"][0] == round(nav0 / 10, 2)  # 100,000 -> 10,000 scale
    assert r["series"]["portfolio"][-1] == round(nav[-1] / 10, 2)
    assert r["series"]["dates"] == [d.isoformat() for d in DAYS]
    assert r["range"] == {"from": DAYS[0].isoformat(), "to": DAYS[-1].isoformat(), "sessions": len(DAYS)}
    assert all(len(r["series"][k]) == len(DAYS) for k in r["series"])


def test_stats_come_from_michs_own_metrics_on_the_scaled_nav():
    run = fake_run("X", DAYS, 0.0003)
    r = ro.convert(strategy_entry("X"), PERIOD, run, fake_run("SPY_BUY_HOLD", DAYS, 0.0005))
    eq = [p["nav"] / 10 for p in run["equity_curve"]]
    m = compute_metrics(DAYS, eq, 10_000)
    s = r["stats"]["portfolio"]
    assert s["volatility"] == pytest.approx(m.volatility, abs=1e-6) and s["sharpe"] == pytest.approx(m.sharpe, abs=1e-6)
    assert s["total_return"] == pytest.approx(m.total_return, abs=1e-6)
    assert s["max_drawdown"]["depth"] == pytest.approx(m.max_drawdown.depth, abs=1e-6)
    assert s["max_drawdown"]["peak_date"] == m.max_drawdown.peak_date.isoformat()
    assert s["max_drawdown"]["trough_date"] == m.max_drawdown.trough_date.isoformat()
    assert r["series"]["drawdown"] == [round(x, 5) for x in drawdown_series(eq, 10_000)]
    assert min(r["series"]["drawdown"]) == pytest.approx(m.max_drawdown.depth, abs=1e-5)


def test_cagr_is_shown_for_a_calendar_year_and_blank_for_a_short_run():
    r = conv()  # 260 sessions = 0.997 years: MICH's own metrics say None, the page needs a number
    p, b = r["stats"]["portfolio"], r["stats"]["benchmark"]
    assert p["years"] < 1 and p["cagr_under_year"] is True and b["cagr_under_year"] is True
    assert p["cagr"] == pytest.approx((p["end_value"] / 10_000) ** (1 / p["years"]) - 1, abs=1e-4)
    assert compute_metrics(DAYS, [x * 10 for x in [1.0] * len(DAYS)], 10).cagr is None  # (MICH itself still blanks it)
    short = sessions(date(2020, 1, 2), 100)
    r1 = ro.convert(strategy_entry("X"), PERIOD, fake_run("X", short, 0.0003), fake_run("B", short, 0.0005))
    assert r1["stats"]["portfolio"]["cagr"] is None and r1["stats"]["portfolio"]["cagr_under_year"] is False
    days = sessions(date(2010, 1, 4), 800)
    per = {**PERIOD, "id": "2010-2015", "label": "x"}
    r2 = ro.convert(strategy_entry("X"), per, fake_run("X", days, 0.0003), fake_run("SPY_BUY_HOLD", days, 0.0005))
    for side in ("portfolio", "benchmark"):
        assert r2["stats"][side]["cagr"] is not None and r2["stats"][side]["cagr_under_year"] is False
    m = compute_metrics(days, [p["nav"] / 10 for p in fake_run("X", days, 0.0003)["equity_curve"]], 10_000)
    assert r2["stats"]["portfolio"]["cagr"] == pytest.approx(m.cagr, abs=1e-6)  # a full run is MICH's number untouched


def test_scale_does_not_change_the_stats():
    """Starting NAV is irrelevant: 100,000 or 250,000 give the same stats and the same $10,000 series."""
    a = ro.convert(strategy_entry("X"), PERIOD, fake_run("X", DAYS, 0.0003), fake_run("B", DAYS, 0.0005))
    b = ro.convert(strategy_entry("X"), PERIOD, fake_run("X", DAYS, 0.0003, start=250_000.0), fake_run("B", DAYS, 0.0005, start=250_000.0))
    assert a["stats"] == b["stats"] and a["series"]["portfolio"] == b["series"]["portfolio"]


def test_shape_matches_the_public_backtest_result(client):
    """series and stats carry exactly the keys /api/backtest returns, so the web components can take either."""
    public = client.get("/api/backtest", params={"h": "AAA:100", "from": "2024-01-02", "to": "2024-03-15", "slip": "0", "fill": "close"}).json()
    r = conv()
    assert set(r["series"]) == set(public["series"])
    for side in ("portfolio", "benchmark"):
        assert set(r["stats"][side]) == set(public["stats"][side]) | {"cagr_under_year"}
        assert set(r["stats"][side]["max_drawdown"]) == set(public["stats"][side]["max_drawdown"])


def test_strategy_and_benchmark_must_cover_the_same_sessions():
    with pytest.raises(ValueError, match="same sessions"):
        ro.convert(strategy_entry("X"), PERIOD, fake_run("X", DAYS, 0.0003), fake_run("SPY_BUY_HOLD", DAYS[1:], 0.0005))


def test_a_broken_nav_is_refused_not_published():
    bad = fake_run("X", DAYS, 0.0003)
    bad["equity_curve"][10]["nav"] = 0.0
    with pytest.raises(ValueError, match="non-positive"):
        ro.convert(strategy_entry("X"), PERIOD, bad, fake_run("SPY_BUY_HOLD", DAYS, 0.0005))
    with pytest.raises(ValueError, match="fewer than two"):
        ro.convert(strategy_entry("X"), PERIOD, fake_run("X", DAYS[:1], 0.0003), fake_run("B", DAYS[:1], 0.0005))


def test_the_ten_strategies_the_five_periods_and_the_benchmark():
    assert [k for k, _, _ in ro.STRATEGIES] == [
        "SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD", "PARTIAL_COVERED_CALL", "SPY_PUT_SPREAD_COLLAR", "BULL_PUT_SPREAD",
        "CONDITIONAL_BXMC", "CITRON_HMM_BXMC", "RISK_BUDGET_PUT_SPREAD", "DELTA_BUDGET_COLLAR", "CITRON_HMM_COLLAR"]
    assert [p[0] for p in ro.PERIODS] == ["2010-2023", "2010-2015", "2016-2023", "2020", "2022"]
    assert ro.BENCHMARK["key"] == "SPY_BUY_HOLD"
    assert [ro._period_dates(p) for p in ro.PERIODS][3] == ("2020-01-01", "2020-12-31")


# -- params as display data ------------------------------------------------------------------------------------------
class _Gov:
    def __init__(self, lookback: int = 819, entropy_threshold: float = 1.5, candidate_states: tuple = (2, 3, 4)):
        self.lookback, self.entropy_threshold, self.candidate_states = lookback, entropy_threshold, candidate_states


class _Strat:
    description = "A strategy"

    def __init__(self, target_dte: int = 35, risk_budget_pct: float = 0.005, use_delta_selection: bool = False, target_put_delta: float = 0.15, target_call_delta: float = 0.25, governor=None, cost_model=None,
                 underlying_symbol: str = "SPY", name: str = "n"):
        self.target_dte, self.risk_budget_pct, self.use_delta_selection = target_dte, risk_budget_pct, use_delta_selection
        self.target_put_delta, self.target_call_delta = target_put_delta, target_call_delta
        self.governor = governor or _Gov()


def test_delta_settings_are_shown_only_when_strikes_are_chosen_by_delta():
    by = {p["key"]: p["value"] for p in ro.describe_strategy("K", "Label", _Strat(use_delta_selection=True))["params"]}
    assert by["use_delta_selection"] == "yes" and by["target_put_delta"] == "0.15" and by["target_call_delta"] == "0.25"


def test_params_are_display_text_and_skip_objects():
    d = ro.describe_strategy("K", "Label", _Strat())
    by = {p["key"]: p for p in d["params"]}
    assert by["target_dte"]["value"] == "35 days" and by["target_dte"]["label"] == "Target expiry"
    assert by["risk_budget_pct"]["value"] == "0.5% of NAV"
    assert not ro.DELTA_ONLY & set(by)  # strikes by delta are off: the flag and its two deltas are not settings of this run
    assert by["candidate_states"]["value"] == "2, 3, 4" and by["candidate_states"]["group"] == "Regime governor"
    assert by["lookback"]["value"] == "819 sessions" and by["entropy_threshold"]["value"] == "1.5"
    assert not {"governor", "cost_model", "underlying_symbol", "name"} & set(by)
    assert all(isinstance(p["value"], str) and isinstance(p["label"], str) for p in d["params"])
    assert d["description"] == "A strategy"


# -- publishing -------------------------------------------------------------------------------------------------------
def test_publish_writes_results_then_manifest_and_is_repeatable(tmp_path):
    m1 = build(tmp_path)
    files = sorted(p.name for p in tmp_path.glob("*.json"))
    assert files == sorted(["manifest.json"] + [f"{s}__{p['id']}.json" for s in ("SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD") for p in PERIODS])
    before = {p.name: p.read_bytes() for p in tmp_path.glob("*.json") if p.name != "manifest.json"}
    m2 = build(tmp_path)
    assert {p.name: p.read_bytes() for p in tmp_path.glob("*.json") if p.name != "manifest.json"} == before  # byte-identical rerun
    assert m1["results"] == m2["results"]
    for e in m2["results"]:
        data = (tmp_path / e["file"]).read_bytes()
        assert len(data) == e["bytes"] and json.loads(data)["strategy"]["key"] == e["strategy"]
    assert not list(tmp_path.glob(".tmp-*"))
    assert m2["citronix"]["commit"] == "c" * 40 and m2["amount"] == 10_000 and m2["benchmark"]["key"] == "SPY_BUY_HOLD"


def test_summary_lists_cagr_and_max_drawdown_per_period_with_the_benchmark(tmp_path):
    man = build(tmp_path)
    assert list(man["summary"]) == [p["id"] for p in PERIODS]
    for per in PERIODS:
        row = man["summary"][per["id"]]
        assert list(row) == ["SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD", "SPY_BUY_HOLD"]
        for key, cell in row.items():
            res = json.loads((tmp_path / f"{key}__{per['id']}.json").read_text()) if key != "SPY_BUY_HOLD" else json.loads((tmp_path / f"SPY_30D_95_110_COLLAR__{per['id']}.json").read_text())
            side = res["stats"]["benchmark" if key == "SPY_BUY_HOLD" else "portfolio"]
            assert cell == {"cagr": side["cagr"], "max_dd": side["max_drawdown"]["depth"]}
            assert cell["max_dd"] <= 0 and cell["cagr"] is not None  # both fake periods are about a year or more


def test_summary_refuses_a_benchmark_that_differs_between_strategies():
    strategies = [strategy_entry("A"), strategy_entry("B")]
    days = sessions(date(2020, 1, 2), 260)
    res = {("A", "2020"): ro.convert(strategies[0], PERIOD, fake_run("A", days, 0.0003), fake_run("B", days, 0.0005)),
           ("B", "2020"): ro.convert(strategies[1], PERIOD, fake_run("B", days, 0.0003), fake_run("B", days, 0.0004))}
    with pytest.raises(ValueError, match="benchmark differs"):
        ro.summarise(strategies, [PERIOD], res)


def test_publish_removes_results_of_strategies_no_longer_listed(tmp_path):
    build(tmp_path, strategy_keys=("SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD"))
    build(tmp_path, strategy_keys=("SPY_30D_95_110_COLLAR",))
    assert not list(tmp_path.glob("TREND_PUT_SPREAD__*"))


def test_result_files_hold_no_timestamp_or_run_time(tmp_path):
    build(tmp_path)
    for p in tmp_path.glob("*__*.json"):
        assert set(json.loads(p.read_text())) == {"schema", "strategy", "benchmark", "period", "amount", "range", "series", "stats"}


def test_up_to_date_needs_same_commit_code_and_all_files(tmp_path, monkeypatch):
    build(tmp_path, strategy_keys=tuple(k for k, _, _ in ro.STRATEGIES))
    man = json.loads((tmp_path / "manifest.json").read_text())
    # the fake periods differ from the real five, so only the commit and file checks are exercised here
    monkeypatch.setattr(ro, "PERIODS", [(p["id"], p["label"], 0, 0) for p in man["periods"]])
    strategies = [{"key": k} for k, _, _ in ro.STRATEGIES]
    assert ro.up_to_date(tmp_path, "c" * 40, strategies)
    assert not ro.up_to_date(tmp_path, "d" * 40, strategies)  # citronix moved
    victim = tmp_path / man["results"][0]["file"]
    victim.write_bytes(victim.read_bytes() + b" ")
    assert not ro.up_to_date(tmp_path, "c" * 40, strategies)  # a file changed
    victim.unlink()
    assert not ro.up_to_date(tmp_path, "c" * 40, strategies)  # a file is missing
    assert not ro.up_to_date(tmp_path / "nope", "c" * 40, strategies)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not in the test image; the script runs on the host")
def test_refuses_citronix_that_is_not_clean_main(tmp_path, capsys):
    import subprocess
    repo = tmp_path / "cx"
    subprocess.run(["git", "init", "-q", "-b", "feature", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    assert ro.main(["--citronix", str(repo), "--out", str(tmp_path / "out")]) == 2
    assert "not main" in capsys.readouterr().err
    assert ro.main(["--citronix", str(tmp_path / "missing"), "--out", str(tmp_path / "out")]) == 2
    assert not (tmp_path / "out").exists()


# -- publish safety (review findings) -----------------------------------------------------------------------------------
def test_publish_touches_only_its_own_files(tmp_path):
    build(tmp_path)
    (tmp_path / "notes.json").write_text("{}")
    (tmp_path / "package.json").write_text("{}")
    build(tmp_path, strategy_keys=("SPY_30D_95_110_COLLAR",))
    assert (tmp_path / "notes.json").exists() and (tmp_path / "package.json").exists()
    assert not list(tmp_path.glob("TREND_PUT_SPREAD__*"))


def test_publish_refuses_a_directory_that_is_not_ours(tmp_path):
    (tmp_path / "something.json").write_text("{}")
    with pytest.raises(ValueError, match="not ours"):
        build(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["something.json"]


def test_a_publish_that_fails_leaves_the_old_set_untouched(tmp_path, monkeypatch):
    build(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}

    def boom(*a, **k):
        raise ValueError("the benchmark differs between strategies in 2020")
    monkeypatch.setattr(ro, "summarise", boom)
    with pytest.raises(ValueError):
        build(tmp_path, commit="f" * 40)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_nan_is_refused_before_anything_is_written(tmp_path):
    days = sessions(date(2020, 1, 2), 260)
    st = strategy_entry("X")
    res = ro.convert(st, PERIOD, fake_run("X", days, 0.0003), fake_run("B", days, 0.0005))
    res["stats"]["portfolio"]["sharpe"] = float("nan")
    with pytest.raises(ValueError):
        ro.publish(tmp_path / "out", [st], [PERIOD], {("X", "2020"): res}, {"commit": "c", "branch": "main", "dirty": False}, 1.0)
    assert not (tmp_path / "out").exists()
    inf = fake_run("X", days, 0.0003)
    inf["equity_curve"][5]["nav"] = float("inf")
    with pytest.raises(ValueError, match="non-finite"):
        ro.convert(st, PERIOD, inf, fake_run("B", days, 0.0005))


def test_up_to_date_checks_content_and_dirty_state(tmp_path, monkeypatch):
    man = build(tmp_path, strategy_keys=tuple(k for k, _, _ in ro.STRATEGIES))
    monkeypatch.setattr(ro, "PERIODS", [(p["id"], p["label"], 0, 0) for p in man["periods"]])
    strategies = [{"key": k} for k, _, _ in ro.STRATEGIES]
    assert ro.up_to_date(tmp_path, "c" * 40, strategies)
    assert not ro.up_to_date(tmp_path, "c" * 40, strategies, dirty=True)  # a dirty citronix is always rerun
    f = tmp_path / man["results"][0]["file"]
    data = f.read_bytes()
    i = data.index(b"1")
    f.write_bytes(data[:i] + b"2" + data[i + 1:])  # same size, different content
    assert not ro.up_to_date(tmp_path, "c" * 40, strategies)
    f.write_bytes(data)
    assert ro.up_to_date(tmp_path, "c" * 40, strategies)
    m = json.loads((tmp_path / "manifest.json").read_text())
    m["citronix"]["dirty"] = True  # produced by an --allow-dirty run
    (tmp_path / "manifest.json").write_text(json.dumps(m))
    assert not ro.up_to_date(tmp_path, "c" * 40, strategies)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not in the test image; the script runs on the host")
def test_refuses_an_output_dir_inside_citronix(tmp_path, capsys):
    import subprocess
    repo = tmp_path / "cx"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    assert ro.main(["--citronix", str(repo), "--out", str(repo / "results")]) == 2
    assert "inside the citronix" in capsys.readouterr().err
    assert not (repo / "results").exists()
