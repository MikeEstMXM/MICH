#!/usr/bin/env python3
"""Pre-run the citronix options strategies and write MICH-shaped results for the private /options section.

Runs on the HOST, inside citronix's own venv (numpy, scipy, pandas, pyarrow live there; the API container never sees
citronix, its 1.1 GB of options data or GitHub):

    ~/code/MikeEstMXM/citronix-f1/.venv/bin/python api/scripts/run_options.py [--force] [--jobs N]

What it does
* 10 strategies + the SPY_BUY_HOLD benchmark x 5 periods, each a separate run from that period's first session,
  through citronix's own `HistoricalBacktestEngine.run_strategy` with default constructor parameters and the same engine
  settings as citronix's CLI (`run_historical_backtest.py`: 100,000 start, 4.5% cash rate).
* Each run is converted to the shape of MICH's /api/backtest result: dates, portfolio and benchmark in dollars starting at
  AMOUNT, drawdowns, and stats computed by MICH's own `mich_engine.metrics` from citronix's daily NAV (not citronix's stats).
* Writes one JSON per (strategy, period) plus manifest.json into the results dir (default ~/data/mich/options-results).
  The manifest is written last, so a reader never sees a half-finished set. A failed run publishes nothing.
* Idempotent: same citronix commit + same code + same settings = nothing to do (use --force to run anyway). Result files
  carry no timestamps, so a forced rerun writes byte-identical files; only the manifest's run time changes.

citronix is read, never written. Its working tree must be on main and clean (override with --allow-dirty / --allow-branch).
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import math
import re
import inspect
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True  # citronix is read, never written: no __pycache__ in its tree either
HERE = Path(__file__).resolve().parent
API_DIR = HERE.parent
sys.path.insert(0, str(API_DIR))  # MICH's own metrics: mich_engine is pure standard library

from mich_engine.metrics import Metrics, compute_metrics, drawdown_series  # noqa: E402

SCHEMA = 1
AMOUNT = 10_000  # every series starts here, like MICH's default "amount"
ENGINE = {"initial_capital": 100_000.0, "risk_free_rate": 0.045}  # what citronix's CLI passes
BENCHMARK = {"key": "SPY_BUY_HOLD", "label": "SPY buy and hold"}
SHORT_YEAR_MIN = 0.95  # a calendar-year period (2020, 2022 are ~0.997 y) still gets a CAGR; MICH itself blanks anything under 1 y

# key -> (class name in citronix, label). Order is the order shown in the app.
STRATEGIES: list[tuple[str, str, str]] = [
    ("SPY_30D_95_110_COLLAR", "SPYCollar95_110Strategy", "Collar 95/110"),
    ("TREND_PUT_SPREAD", "TrendPutSpreadStrategy", "Trend put spread"),
    ("PARTIAL_COVERED_CALL", "PartialCoveredCallStrategy", "Partial covered call"),
    ("SPY_PUT_SPREAD_COLLAR", "SPYPutSpreadCollarStrategy", "Put-spread collar"),
    ("BULL_PUT_SPREAD", "BullPutCreditSpreadStrategy", "Bull put spread"),
    ("CONDITIONAL_BXMC", "ConditionalBXMCStrategy", "Conditional covered call"),
    ("CITRON_HMM_BXMC", "CitronHMMBXMCStrategy", "Regime covered call"),
    ("RISK_BUDGET_PUT_SPREAD", "RiskBudgetedVariancePremiumStrategy", "Risk-budget put spread"),
    ("DELTA_BUDGET_COLLAR", "RiskBudgetedDeltaCollarStrategy", "Delta-budget collar"),
    ("CITRON_HMM_COLLAR", "CitronHMMCollarStrategy", "Regime collar"),
]
BENCHMARK_CLASS = "SPYBuyHoldStrategy"

# id, label, first year, last year. A period runs from its first session on/after Jan 1 to its last on/before Dec 31.
PERIODS: list[tuple[str, str, int, int]] = [
    ("2010-2023", "2010\u20132023", 2010, 2023),
    ("2010-2015", "2010\u20132015", 2010, 2015),
    ("2016-2023", "2016\u20132023", 2016, 2023),
    ("2020", "2020", 2020, 2020),
    ("2022", "2022", 2022, 2022),
]

# key -> (label, unit). Settings are what a person would set; plumbing (seed, iterations, bins, sub-windows) is left out.
PARAM_LABELS = {
    "target_dte": ("Target expiry", "days"),
    "sma_window": ("Trend average", "sessions"),
    "risk_budget_pct": ("Risk budget", "of NAV"),
    "use_delta_selection": ("Strikes by delta", ""),
    "target_put_delta": ("Put delta", ""),
    "target_call_delta": ("Call delta", ""),
    "lookback": ("Training window", "sessions"),
    "refit_interval": ("Refit every", "sessions"),
    "min_train_sessions": ("Minimum training", "sessions"),
    "candidate_states": ("Candidate regimes", ""),
    "entropy_window": ("Entropy window", "sessions"),
    "entropy_threshold": ("Entropy threshold", ""),
    "entropy_persistence_days": ("Entropy persistence", "days"),
    "entropy_exit_hysteresis": ("Entropy exit hysteresis", ""),
    "bernoulli_window": ("Trend test window", "sessions"),
    "bernoulli_z_threshold": ("Trend test threshold", ""),
    "signal_lag": ("Signal lag", "sessions"),
}
SKIP_PARAMS = {"self", "name", "description", "underlying_symbol", "execution_delay_sessions", "strict_physical_expiration",
               "random_state", "n_iter", "entropy_bins", "entropy_sub_window"}


# --------------------------------------------------------------------------------------------------------------------
# conversion (pure: no citronix import, so it is testable without the 1.1 GB of data)
# --------------------------------------------------------------------------------------------------------------------
def _f(x: float | None, nd: int = 6) -> float | None:
    return None if x is None else round(x, nd)


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def stats_dict(m: Metrics, end_value: float) -> dict:
    """The keys, rounding and meaning of `stats` in /api/backtest (mich_api/service.py), plus `cagr_under_year`."""
    dd = m.max_drawdown
    cagr, short = m.cagr, False
    if cagr is None and m.years >= SHORT_YEAR_MIN and end_value > 0:
        # MICH's own rule blanks CAGR under one year. A calendar-year period is ~0.997 y: annualise it the same way
        # (end / start) ** (1 / years) - 1 and say so, so the page shows the number instead of a dash.
        cagr, short = (end_value / AMOUNT) ** (1.0 / m.years) - 1.0, True
    return {
        "end_value": round(end_value, 2), "total_return": _f(m.total_return), "cagr": _f(cagr), "cagr_under_year": short,
        "years": round(m.years, 4), "volatility": _f(m.volatility), "sharpe": _f(m.sharpe),
        "max_drawdown": {"depth": _f(dd.depth), "peak_date": _iso(dd.peak_date), "trough_date": _iso(dd.trough_date),
                         "recovery_date": _iso(dd.recovery_date), "sessions_to_trough": dd.sessions_peak_to_trough,
                         "sessions_to_recovery": dd.sessions_trough_to_recovery},
    }


def _curve(run: dict) -> tuple[list[date], list[float]]:
    """Dates and NAV scaled so the run starts at AMOUNT (citronix starts at 100,000)."""
    scale = AMOUNT / run["initial_capital"]
    pts = run["equity_curve"]
    return [date.fromisoformat(p["date"]) for p in pts], [p["nav"] * scale for p in pts]


def convert(strategy: dict, period: dict, run: dict, bench_run: dict) -> dict:
    """One citronix run (+ the benchmark run of the same period) -> a MICH-shaped result.

    `strategy` is the manifest entry (key, label, description, params), `period` the manifest period entry.
    """
    dates, eq = _curve(run)
    bdates, beq = _curve(bench_run)
    if dates != bdates:
        raise ValueError(f"{strategy['key']} {period['id']}: the strategy and the benchmark do not cover the same sessions")
    if len(dates) < 2:
        raise ValueError(f"{strategy['key']} {period['id']}: fewer than two sessions")
    if any(not (0 < v < math.inf) for v in eq) or any(not (0 < v < math.inf) for v in beq):
        raise ValueError(f"{strategy['key']} {period['id']}: a non-positive or non-finite NAV")
    m, bm = compute_metrics(dates, eq, AMOUNT), compute_metrics(dates, beq, AMOUNT)
    return {
        "schema": SCHEMA,
        "strategy": {k: strategy[k] for k in ("key", "label", "description", "params")},
        "benchmark": dict(BENCHMARK),
        "period": {k: period[k] for k in ("id", "label")},
        "amount": AMOUNT,
        "range": {"from": _iso(dates[0]), "to": _iso(dates[-1]), "sessions": len(dates)},
        "series": {
            "dates": [d.isoformat() for d in dates],
            "portfolio": [round(x, 2) for x in eq],
            "benchmark": [round(x, 2) for x in beq],
            "drawdown": [round(x, 5) for x in drawdown_series(eq, AMOUNT)],
            "benchmark_drawdown": [round(x, 5) for x in drawdown_series(beq, AMOUNT)],
        },
        "stats": {"portfolio": stats_dict(m, eq[-1]), "benchmark": stats_dict(bm, beq[-1])},
    }


def _fmt_value(name: str, v) -> str:
    unit = PARAM_LABELS.get(name, ("", ""))[1]
    if isinstance(v, bool):
        return "yes" if v else "no"
    if name.endswith("_pct") and isinstance(v, (int, float)):
        text = f"{v * 100:.1f}%"
    elif isinstance(v, (tuple, list)):
        text = ", ".join(str(x) for x in v)
    else:
        text = f"{v:g}" if isinstance(v, float) else str(v)
    if unit == "sessions" and text == "1":
        unit = "session"
    if unit == "days" and text == "1":
        unit = "day"
    text = f"{text} {unit}" if unit else text
    return text.replace("-", "\u2212")  # real minus sign


def _label(name: str) -> str:
    return PARAM_LABELS[name][0] if name in PARAM_LABELS else name.replace("_", " ").capitalize()


def _scalar_params(obj) -> list[dict]:
    """The constructor parameters of `obj` that are plain numbers/flags/tuples, with the value the instance holds."""
    out = []
    for name, p in inspect.signature(type(obj).__init__).parameters.items():
        if name in SKIP_PARAMS or p.default is inspect.Parameter.empty:
            continue
        if not isinstance(p.default, (int, float, bool, tuple)):
            continue  # governor / cost model / policies are objects, not settings
        out.append({"key": name, "label": _label(name), "value": _fmt_value(name, getattr(obj, name, p.default))})
    return out


# Only read when strikes are chosen by delta; with the flag off the strategy uses fixed strikes and these would be settings that do nothing.
DELTA_ONLY = {"use_delta_selection", "target_put_delta", "target_call_delta"}


def describe_strategy(key: str, label: str, strat) -> dict:
    """Manifest entry for one strategy instance built with default parameters."""
    params = _scalar_params(strat)
    if getattr(strat, "use_delta_selection", None) is False:
        params = [p for p in params if p["key"] not in DELTA_ONLY]
    gov = getattr(strat, "governor", None)
    if gov is not None:  # the Citron strategies carry their settings in the regime governor
        params += [{**p, "group": "Regime governor"} for p in _scalar_params(gov)]
    return {"key": key, "label": label, "description": strat.description, "params": params}


# --------------------------------------------------------------------------------------------------------------------
# running (needs citronix)
# --------------------------------------------------------------------------------------------------------------------
_STORE = None  # built once in the parent; forked workers share it copy-on-write
_CITRONIX: dict = {}


def _load_citronix(citronix_dir: Path):
    sys.path.insert(0, str(citronix_dir))
    from options_backtester.runner import historical_engine as he
    from options_backtester.strategies import citron_hmm_regime as hmm
    _CITRONIX["classes"] = {**{n: getattr(he, n) for n in dir(he) if n.endswith("Strategy")},
                            **{n: getattr(hmm, n) for n in dir(hmm) if n.endswith("Strategy")}}
    _CITRONIX["engine"] = he.HistoricalBacktestEngine
    return he


def _make(class_name: str):
    return _CITRONIX["classes"][class_name]()


def _period_dates(p: tuple[str, str, int, int]) -> tuple[str, str]:
    return f"{p[2]}-01-01", f"{p[3]}-12-31"


def _run_task(task: tuple[dict, dict, str]) -> tuple[str, str, dict, float]:
    strategy, period, class_name = task
    t = time.time()
    eng = _CITRONIX["engine"](data_store=_STORE, initial_capital=ENGINE["initial_capital"], risk_free_rate=ENGINE["risk_free_rate"])
    start, end = period["_start"], period["_end"]
    run = eng.run_strategy(_make(class_name), start, end)
    bench = eng.run_strategy(_make(BENCHMARK_CLASS), start, end)
    return strategy["key"], period["id"], convert(strategy, period, run, bench), time.time() - t


# --------------------------------------------------------------------------------------------------------------------
# files
# --------------------------------------------------------------------------------------------------------------------
def result_filename(strategy_key: str, period_id: str) -> str:
    return f"{strategy_key}__{period_id}.json"


def _atomic_write(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _git(citronix_dir: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(citronix_dir), *args], check=True, capture_output=True, text=True).stdout.strip()


def code_version() -> str:
    """Changes when this script or MICH's metrics change, so a rerun is not skipped after either."""
    h = hashlib.sha256()
    for p in (Path(__file__), API_DIR / "mich_engine" / "metrics.py"):
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def up_to_date(out: Path, commit: str, strategies: list[dict], dirty: bool = False) -> bool:
    try:
        man = json.loads((out / "manifest.json").read_text())
    except (OSError, ValueError):
        return False
    same = (man.get("schema") == SCHEMA and man.get("citronix", {}).get("commit") == commit
            and man.get("citronix", {}).get("dirty") is False and not dirty  # results from a modified tree never count as current
            and man.get("code_version") == code_version() and man.get("engine") == ENGINE
            and [s["key"] for s in man.get("strategies", [])] == [s["key"] for s in strategies]
            and [p["id"] for p in man.get("periods", [])] == [p[0] for p in PERIODS]
            and len(man.get("results", [])) == len(strategies) * len(PERIODS))
    if not same:
        return False
    try:  # content, not just size: a changed or corrupted file means the set is not current
        return all(hashlib.sha256((out / r["file"]).read_bytes()).hexdigest() == r["sha256"] for r in man["results"])
    except (OSError, KeyError, TypeError):
        return False


def summarise(strategies: list[dict], periods: list[dict], results: dict[tuple[str, str], dict]) -> dict:
    """{period: {strategy | SPY_BUY_HOLD: {cagr, max_dd}}}: what the picker lists side by side. Numbers are the result files' own."""
    out: dict[str, dict] = {}
    for per in periods:
        row: dict[str, dict] = {}
        bench = None
        for st in strategies:
            r = results[(st["key"], per["id"])]
            s = r["stats"]["portfolio"]
            row[st["key"]] = {"cagr": s["cagr"], "max_dd": s["max_drawdown"]["depth"]}
            b = r["stats"]["benchmark"]
            cur = {"cagr": b["cagr"], "max_dd": b["max_drawdown"]["depth"]}
            if bench is not None and cur != bench:
                raise ValueError(f"the benchmark differs between strategies in {per['id']}")
            bench = cur
        row[BENCHMARK["key"]] = bench
        out[per["id"]] = row
    return out


RESULT_FILE_RE = re.compile(r"^[A-Z0-9_]{1,48}__[0-9]{4}(-[0-9]{4})?\.json$")  # what this script writes (and nothing else is ever deleted)


def publish(out: Path, strategies: list[dict], periods: list[dict], results: dict[tuple[str, str], dict], citronix: dict,
            run_seconds: float) -> dict:
    """Write every result file, then the manifest (last, so readers never see a half-finished set); drop our own stale files.

    Everything that can fail (summary, JSON encoding, NaN) happens before the first byte is written."""
    entries, blobs = [], {}
    for st in strategies:
        for per in periods:
            # allow_nan=False: NaN/Infinity are not JSON and would break the page's JSON.parse
            data = json.dumps(results[(st["key"], per["id"])], separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
            name = result_filename(st["key"], per["id"])
            blobs[name] = data
            entries.append({"strategy": st["key"], "period": per["id"], "file": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {
        "schema": SCHEMA, "summary": summarise(strategies, periods, results), "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "run_seconds": round(run_seconds, 1), "code_version": code_version(), "citronix": citronix,
        "engine": ENGINE, "amount": AMOUNT, "benchmark": BENCHMARK,
        "strategies": strategies, "periods": [{k: v for k, v in p.items() if not k.startswith("_")} for p in periods],
        "results": entries,
    }
    manifest_bytes = json.dumps(manifest, indent=1, ensure_ascii=False, allow_nan=False).encode() + b"\n"
    existing = [p for p in out.iterdir()] if out.is_dir() else []
    if existing and not (out / "manifest.json").exists() and not all(RESULT_FILE_RE.match(p.name) or p.name == ".run.lock" for p in existing):
        raise ValueError(f"{out} has files that are not ours and no manifest.json: refusing to publish into it")
    out.mkdir(parents=True, exist_ok=True)
    for name, data in blobs.items():
        _atomic_write(out / name, data)
    _atomic_write(out / "manifest.json", manifest_bytes)
    for stale in out.iterdir():  # results of a strategy or period that is no longer in the list; nothing else is touched
        if RESULT_FILE_RE.match(stale.name) and stale.name not in blobs:
            stale.unlink()
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--citronix", default=os.environ.get("CITRONIX_DIR", "~/code/MikeEstMXM/citronix-f1"), help="citronix checkout (main)")
    ap.add_argument("--out", default=os.environ.get("MICH_OPTIONS_DIR", "~/data/mich/options-results"), help="results directory")
    ap.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="parallel runs (default: 4)")
    ap.add_argument("--force", action="store_true", help="run even if the results are current")
    ap.add_argument("--allow-dirty", action="store_true", help="accept uncommitted changes in citronix (the manifest records it)")
    ap.add_argument("--allow-branch", action="store_true", help="accept a citronix branch other than main")
    args = ap.parse_args(argv)
    citronix, out = Path(args.citronix).expanduser().resolve(), Path(args.out).expanduser()

    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(var, "1")  # parallelism comes from processes, not BLAS threads
    t0 = time.time()
    try:
        commit, branch = _git(citronix, "rev-parse", "HEAD"), _git(citronix, "rev-parse", "--abbrev-ref", "HEAD")
        dirty = bool(_git(citronix, "status", "--porcelain", "--untracked-files=no"))
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"cannot read the citronix checkout at {citronix}: {e}", file=sys.stderr)
        return 2
    if branch != "main" and not args.allow_branch:
        print(f"citronix is on '{branch}', not main (use --allow-branch to run anyway)", file=sys.stderr)
        return 2
    if dirty and not args.allow_dirty:
        print("citronix has uncommitted changes to tracked files (use --allow-dirty to run anyway)", file=sys.stderr)
        return 2

    if out.resolve() == citronix or citronix in out.resolve().parents:
        print("--out is inside the citronix checkout: refusing (citronix is never written)", file=sys.stderr)
        return 2
    _load_citronix(citronix)
    strategies = [describe_strategy(key, label, _make(cls)) for key, cls, label in STRATEGIES]
    if not args.force and up_to_date(out, commit, strategies, dirty):
        print(f"results in {out} are current for citronix {commit[:10]}; nothing to do (--force to rerun)")
        return 0

    out.mkdir(parents=True, exist_ok=True)
    lock = open(out / ".run.lock", "w")  # held until the process ends: two runs must not interleave their files
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print(f"another run is writing {out}", file=sys.stderr)
        return 3

    global _STORE
    he = sys.modules["options_backtester.runner.historical_engine"]
    print(f"citronix {commit[:10]} ({branch}{', dirty' if dirty else ''}); indexing SPY options data ...", flush=True)
    _STORE = he.HistoricalDataStore()
    periods = []
    for p in PERIODS:
        start, end = _period_dates(p)
        sessions = _STORE.get_sessions(start, end)
        if len(sessions) < 2:
            print(f"no sessions for period {p[0]}", file=sys.stderr)
            return 1
        periods.append({"id": p[0], "label": p[1], "from": sessions[0].isoformat(), "to": sessions[-1].isoformat(),
                        "sessions": len(sessions), "_start": start, "_end": end})
    if _STORE.end_date.year > 2023:
        print(f"the data store reaches {_STORE.end_date}: 2024+ options data is synthetic and must not be used", file=sys.stderr)
        return 1

    by_key = {s["key"]: s for s in strategies}
    tasks = [(by_key[key], per, cls) for key, cls, _ in STRATEGIES for per in periods]
    # the slow ones first, so the pool does not end waiting on one long run
    tasks.sort(key=lambda t: ("HMM" not in t[0]["key"], -t[1]["sessions"]))
    results: dict[tuple[str, str], dict] = {}
    import multiprocessing
    with ProcessPoolExecutor(max_workers=max(1, args.jobs), mp_context=multiprocessing.get_context("fork")) as pool:
        try:
            for fut in as_completed([pool.submit(_run_task, t) for t in tasks]):
                key, pid, res, secs = fut.result()
                results[(key, pid)] = res
                print(f"  [{len(results):>2}/{len(tasks)}] {key:<24} {pid:<10} {secs:6.1f}s", flush=True)
        except BaseException:  # a failed run publishes nothing, and does not wait for the rest of the queue
            pool.shutdown(wait=True, cancel_futures=True)
            raise

    try:
        manifest = publish(out, strategies, periods, results, {"commit": commit, "branch": branch, "dirty": dirty}, time.time() - t0)
    except ValueError as e:
        print(f"not published: {e}", file=sys.stderr)
        return 1
    entries = manifest["results"]
    print(f"wrote {len(entries)} results + manifest to {out} in {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
