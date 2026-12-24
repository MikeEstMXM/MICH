"""The whole job with fake sources: idempotent, atomic, sentiment.json last, a failed source leaves the last good output."""
import json
from datetime import date, timedelta

import pytest

from mich_futures import atomic, cftc, config, run, vendor
from mich_futures.definitions import HEADLINE_SYMBOLS

TODAY = date(2026, 12, 23)


def make_rows(n=70, last=date(2026, 12, 22), extra=("ZZNEW",), drop=()):
    ds = [last - timedelta(days=n - 1 - i) for i in range(n)]
    rows = []
    for s in list(HEADLINE_SYMBOLS) + list(extra):
        if s in drop:
            continue
        for i, d in enumerate(ds):
            p = 100.0 + i * 0.5
            rows.append((s, d.isoformat(), p, p + 1, p - 1, p, 1000.0))
    return rows


def fake_cftc(_today=None):
    return [("gpe5-46if", "Asset Manager", "13874A", "2026-12-15", 1000.0, 700.0, 200.0)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MICH_FUTURES_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("MICH_STATUS_DIR", str(tmp_path / "status"))
    monkeypatch.setattr(config, "MIN_SYMBOLS", 10)         # the fake window has 16 symbols
    return tmp_path


def status(env):
    return json.loads((env / "status" / "futures_update.json").read_text())


def files(env):
    out = env / "out"
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in out.iterdir() if p.is_file()}


def test_first_run_writes_everything_and_reports(env):
    rc = run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    assert rc == 0 and status(env)["state"] == "ok"
    out = env / "out"
    assert (out / "bars.parquet").exists() and (out / "cftc.parquet").exists() and (out / "sentiment.json").exists()
    doc = json.loads((out / "sentiment.json").read_text())
    assert len(doc["markets"]) == 16 and {m["symbol"] for m in doc["markets"]} >= {"ES", "ZZNEW"}   # unknown symbol flows through
    st = status(env)
    assert st["last_date"] == "2026-12-22" and st["symbols"] == 16 and st["last_success_utc"] and st["cftc"] == "ok"
    assert st["files_changed"] == ["bars.parquet", "cftc.parquet", "sentiment.json"]


def test_second_identical_run_changes_no_data_file(env):
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    before = files(env)
    rc = run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    assert rc == 0 and files(env) == before                          # same bytes and same mtimes
    assert status(env)["files_changed"] == [] and status(env)["new_bars"] == 0


def test_sentiment_json_is_written_last(env, monkeypatch):
    order = []
    real = atomic.write_bytes
    monkeypatch.setattr(run, "write_bytes", lambda p, b: (order.append(p.name), real(p, b))[1])
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    assert order.index("sentiment.json") > order.index("bars.parquet") and order.index("sentiment.json") > order.index("cftc.parquet")
    assert order[-1] == "futures_update.json"                          # the status file last of all


def test_atomic_write_leaves_no_temp_file_and_skips_identical(tmp_path):
    p = tmp_path / "x.json"
    assert atomic.write_bytes(p, b"1") is True
    assert atomic.write_bytes(p, b"1") is False
    assert atomic.write_bytes(p, b"2") is True and p.read_bytes() == b"2"
    assert [f.name for f in tmp_path.iterdir()] == ["x.json"]


def test_vendor_failure_keeps_the_last_good_output_and_exits_1(env):
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    good = files(env)

    def boom(_t):
        raise vendor.VendorError("GET failed (503) for /api/v1/manifest/futures_daily")
    rc = run.run(TODAY, fetch_bars=boom, fetch_cftc=fake_cftc)
    assert rc == 1 and files(env) == good
    st = status(env)
    assert st["state"] == "failed" and "503" in st["errors"][0] and st["last_success_utc"]      # last success kept


def test_partial_vendor_build_is_refused(env):
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    good = files(env)
    rc = run.run(TODAY, fetch_bars=lambda t: make_rows()[:100], fetch_cftc=fake_cftc)
    assert rc == 1 and files(env) == good


def test_window_that_ends_before_our_data_is_refused(env):
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    good = files(env)
    old = make_rows(last=date(2026, 12, 18), extra=tuple(f"Z{i}" for i in range(20)))
    assert run.run(TODAY, fetch_bars=lambda t: old, fetch_cftc=fake_cftc) == 1 and files(env) == good


def test_cftc_failure_is_a_warning_and_keeps_last_reports(env):
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    cftc_before = files(env)["cftc.parquet"]

    def down(_t):
        raise cftc.CftcError("CFTC request failed (URLError)")
    rc = run.run(TODAY, fetch_bars=lambda t: make_rows(last=date(2026, 12, 23)), fetch_cftc=down)
    st = status(env)
    assert rc == 0 and st["state"] == "warn" and st["cftc"] == "failed" and st["last_date"] == "2026-12-23"
    assert files(env)["cftc.parquet"] == cftc_before                   # untouched
    es = [m for m in json.loads((env / "out" / "sentiment.json").read_text())["markets"] if m["symbol"] == "ES"][0]
    assert es["positioning"]["net_pct"] == 50.0                         # still from the last good reports


def test_new_session_appends_and_old_bars_are_kept_when_the_window_moves(env):
    run.run(TODAY, fetch_bars=lambda t: make_rows(n=70), fetch_cftc=fake_cftc)
    # next day the vendor window has dropped its 10 oldest bars and gained one
    nxt = [r for r in make_rows(n=71, last=date(2026, 12, 23)) if r[1] >= (date(2026, 12, 23) - timedelta(days=60)).isoformat()]
    run.run(date(2026, 12, 24), fetch_bars=lambda t: nxt, fetch_cftc=fake_cftc)
    es = [m for m in json.loads((env / "out" / "sentiment.json").read_text())["markets"] if m["symbol"] == "ES"][0]
    assert es["bars"] == 71 and es["last_date"] == "2026-12-23"
    assert status(env)["new_bars"] == 16


def test_roll_rewrite_is_rebased_and_reported(env):
    base_rows = make_rows(n=70)
    run.run(TODAY, fetch_bars=lambda t: base_rows, fetch_cftc=fake_cftc)
    ds = sorted({r[1] for r in base_rows})
    first, last = ds[40], ds[62]                                        # vendor rewrites a recent block of ES by +1 %
    rew = [(s, d, *(round(x * 1.01, 2) for x in (o, h, l, c)), v) if s == "ES" and first <= d <= last else (s, d, o, h, l, c, v)
           for s, d, o, h, l, c, v in base_rows]
    run.run(TODAY, fetch_bars=lambda t: rew, fetch_cftc=fake_cftc)
    st = status(env)
    assert [r["symbol"] for r in st["rebased"]] == ["ES"] and st["state"] == "warn"
    es = [m for m in json.loads((env / "out" / "sentiment.json").read_text())["markets"] if m["symbol"] == "ES"][0]
    closes = es["chart"]["close"]
    assert closes[39] == pytest.approx(closes[40] / (1 + 0.5 / (100 + 40 * 0.5)) , rel=2e-3)   # no 1 % step at the old edge


def test_status_and_exit_code_for_a_stale_window(env):
    rc = run.run(date(2026, 12, 31), fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    st = status(env)
    assert rc == 0 and st["state"] == "warn" and any("days behind" in w for w in st["warnings"])


def test_dry_run_writes_nothing(env):
    run.run(TODAY, dry_run=True, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    assert not (env / "out" / "sentiment.json").exists() and not (env / "status" / "futures_update.json").exists()


def test_a_second_run_at_the_same_time_exits_quietly(env, capsys):
    import fcntl
    (env / "status").mkdir(parents=True, exist_ok=True)
    held = open(env / "status" / "futures.lock", "w")
    fcntl.flock(held, fcntl.LOCK_EX)
    try:
        assert run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc) == 0
    finally:
        held.close()
    assert "another futures update is running" in capsys.readouterr().out
    assert not (env / "out" / "sentiment.json").exists()


def test_nan_none_and_nonpositive_prices_never_reach_the_store(env):
    rows = make_rows()
    rows.append(("ES", "2026-12-21", float("nan"), None, 1.0, float("nan"), 1.0))      # NaN close: dropped
    rows.append(("NQ", "2026-12-21", None, 5.0, 4.0, 4.5, None))                       # None open and volume: close stands in
    rows.append(("YM", "2026-12-20", 1.0, 1.0, 1.0, float("inf"), 1.0))
    assert run.run(TODAY, fetch_bars=lambda t: rows, fetch_cftc=fake_cftc) == 0
    from mich_futures import bars
    st = bars.from_parquet(env / "out" / "bars.parquet")
    assert all(b[0][3] == b[0][3] and b[0][3] > 0 for by in st.values() for b in by.values())
    assert run.run(TODAY, fetch_bars=lambda t: rows, fetch_cftc=fake_cftc) == 0


def test_future_dated_rows_are_ignored(env):
    rows = make_rows() + [("ZZNEW", "2027-12-22", 1.0, 1.0, 1.0, 1.0, 1.0)]
    assert run.run(TODAY, fetch_bars=lambda t: rows, fetch_cftc=fake_cftc) == 0
    st = status(env)
    assert st["last_date"] == "2026-12-22" and any("ignored" in w for w in st["warnings"])
    assert run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc) == 0      # and nothing is locked out afterwards


def test_a_partial_newest_day_is_refused_and_a_thin_one_warned(env):
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    good = files(env)
    rows = make_rows(extra=tuple(f"Z{i}" for i in range(20)))
    last = max(r[1] for r in rows)
    partial = [r for r in rows if r[1] != last] + [r for r in rows if r[1] == last][:8]     # 8 of 35 symbols on the newest day
    assert run.run(TODAY, fetch_bars=lambda t: partial, fetch_cftc=fake_cftc) == 1 and files(env) == good
    thin = [r for r in rows if r[1] != last] + [r for r in rows if r[1] == last][:22]       # 22 of 35: above the floor, below 70 %
    assert run.run(TODAY, fetch_bars=lambda t: thin, fetch_cftc=fake_cftc) == 0
    assert any("newest day" in w for w in status(env)["warnings"])


def test_a_failed_run_keeps_the_last_numbers_in_the_status_file(env):
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)

    def boom(_t):
        raise vendor.VendorError("down")
    run.run(TODAY, fetch_bars=boom, fetch_cftc=fake_cftc)
    st = status(env)
    assert st["state"] == "failed" and st["last_date"] == "2026-12-22" and st["symbols"] == 16 and st["summary"]


def test_a_build_failure_writes_nothing(env, monkeypatch):
    run.run(TODAY, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    good = files(env)

    def bad_dumps(_doc):
        raise ValueError("Out of range float values are not JSON compliant")
    monkeypatch.setattr(run, "dumps", bad_dumps)
    assert run.run(TODAY, fetch_bars=lambda t: make_rows(last=date(2026, 12, 23)), fetch_cftc=fake_cftc) == 1
    assert files(env) == good                                            # bars.parquet too: nothing half-written


def test_dry_run_touches_nothing_at_all(env, tmp_path):
    from mich_futures.run import main
    run.run(TODAY, dry_run=True, fetch_bars=lambda t: make_rows(), fetch_cftc=fake_cftc)
    assert not (env / "out").exists() and not (env / "status").exists()


def test_invalid_today_is_a_clean_usage_error(env, capsys):
    from mich_futures.run import main
    with pytest.raises(SystemExit) as e:
        main(["--today", "yesterday"])
    assert e.value.code == 2 and "YYYY-MM-DD" in capsys.readouterr().err
