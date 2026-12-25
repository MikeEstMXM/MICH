"""Builds the shared API examples (`api-examples/`, repo root) from fixed synthetic inputs.

Every private answer a page depends on is built here through the real app (the real routes, the real Access check, the real
composer and options code, a real worker server with a fake runner for the composer's runs), then written as
`{request, [sent,] status, body}` into one JSON file. `tests/api/test_examples.py` fails when an answer stops matching its file;
`python -m tests.examples_regen` (`just examples`) rewrites the files and shows the diff. The web tests load the same files.

Nothing here is real: prices, dates, accounts and results are made up. Dates, ids and clocks are pinned where the API makes them
(the paper clock, command ids, `created`, `generated_at`); what cannot be pinned is normalised in `settle()` and `build_all()`.
"""
from __future__ import annotations

import dataclasses
import json
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from mich_api import composer as composer_mod
from mich_api import paper as paper_mod
from mich_api.access import AccessSettings, Verifier
from mich_api.composer import Composer, WorkerClient
from mich_api.config import Settings
from mich_api.main import create_app
from mich_api.options import OptionsStore
from mich_composer.templates import templates
from scripts import run_options as ro

from . import futures_kit, worker_kit
from .api import world
from .api.access_kit import AUD, HEADER, OWNER, TEAM, Certs, Clock, Key
from .options_kit import fake_run

EXAMPLES = Path(__file__).resolve().parents[2] / "api-examples"   # the repo root's folder (/examples in the Docker test images)
NOW = "2026-12-15T15:00:30Z"        # the paper clock: what "now" is for every example
CREATED = "2026-12-15T15:00:30Z"    # `created` of a saved strategy
GENERATED = "2026-12-14T07:20:00+00:00"   # `generated_at` of the pre-run manifest
COMMIT = "c" * 40
SPY_SPOT = (700.0, "2026-12-11")
QQQ_SPOT = (500.0, "2026-12-11")

# What needs a real worker server (absent from the API's Docker test image): see `build_all`.
WORKER_EXAMPLES = ["composer/run-queued", "composer/run-done", "composer/run-failed", "composer/run-unknown",
                   "composer/strategy-saved", "composer/strategies-running", "composer/strategies-done-and-failed",
                   "composer/strategy-name-taken", "composer/strategy-already-saved", "composer/strategy-deleted", "options/meta-with-saved", "options/result-saved"]
PLAIN_EXAMPLES = ["options/meta", "options/meta-worker-down", "options/result", "options/result-unknown-strategy", "options/meta-unavailable",
                  "errors/unauthorized", "errors/forbidden",
                  "futures/board", "futures/board-unavailable", "futures/market", "futures/market-single", "futures/market-unknown", "futures/front",
                  "futures/front-none", "futures/closes", "futures/closes-unavailable",
                  "composer/templates", "composer/preview-collar", "composer/preview-mix", "composer/preview-psc", "composer/preview-qqq-collar",
                  "composer/preview-no-spot", "composer/preview-refused", "composer/strategies-empty", "composer/save-unavailable",
                  "paper/state", "paper/state-trader-silent", "paper/state-out-of-sync", "paper/state-needs-reinit", "paper/state-unavailable",
                  "paper/start-accepted", "paper/start-pending", "paper/start-below-minimum", "paper/start-refused-by-trader",
                  "paper/start-trader-silent", "paper/stop-accepted", "paper/stop-stopped", "paper/stop-unknown-book", "paper/reinit-accepted", "paper/reinit-not-needed"]
NAMES = PLAIN_EXAMPLES + WORKER_EXAMPLES


# ---------------------------------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------------------------------
_KEY: Key | None = None


def _key() -> Key:
    global _KEY
    if _KEY is None:
        _KEY = Key("examples")
    return _KEY


def canon(x):
    """Floats rounded to 6 places (two machines may differ in the last bits of a Black-Scholes price), `-0.0` as `0.0`."""
    if isinstance(x, float):
        r = round(x, 6)
        return 0.0 if r == 0 else r
    if isinstance(x, dict):
        return {k: canon(v) for k, v in x.items()}
    if isinstance(x, list):
        return [canon(v) for v in x]
    return x


ENVELOPE = ["request", "sent", "status", "body"]


def dumps(x) -> str:
    """Two-space JSON, keys sorted, small arrays and objects of plain values on one line (a 121-point curve stays a page, not five)."""
    def small(v) -> str | None:
        one = json.dumps(v, sort_keys=True, ensure_ascii=False)
        return one if len(one) <= 100 else None

    def go(v, depth: int) -> str:
        pad = "  " * (depth + 1)
        if isinstance(v, (dict, list)) and not v:
            return json.dumps(v)
        if isinstance(v, dict):
            s = small(v)
            if s is not None:
                return s
            keys = sorted(v, key=lambda k: ENVELOPE.index(k) if depth == 0 and k in ENVELOPE else 99) if depth == 0 else sorted(v)
            return "{\n" + ",\n".join(f"{pad}{json.dumps(k, ensure_ascii=False)}: {go(v[k], depth + 1)}" for k in keys) + "\n" + "  " * depth + "}"
        if isinstance(v, list):
            s = small(v)
            if s is not None:
                return s
            if all(not isinstance(i, (dict, list)) for i in v):   # a long run of numbers or dates: several to a line
                lines, cur = [], ""
                for i in v:
                    part = json.dumps(i, ensure_ascii=False) + ","
                    if cur and len(cur) + 1 + len(part) > 100:
                        lines.append(cur)
                        cur = part
                    else:
                        cur = f"{cur} {part}" if cur else part
                lines.append(cur.rstrip(","))
                return "[\n" + "\n".join(pad + ln for ln in lines) + "\n" + "  " * depth + "]"
            return "[\n" + ",\n".join(pad + go(i, depth + 1) for i in v) + "\n" + "  " * depth + "]"
        return json.dumps(v, ensure_ascii=False)

    return go(canon(x), 0) + "\n"


def load_example(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.json").read_text())


def on_disk() -> set[str]:
    return {p.relative_to(EXAMPLES).with_suffix("").as_posix() for p in EXAMPLES.rglob("*.json")}


def pending() -> set[str]:
    """Examples agreed and committed before the API builds them (`api-examples/pending.txt`, one name per line): the page can be built against them now."""
    f = EXAMPLES / "pending.txt"
    return {ln.strip() for ln in f.read_text().splitlines() if ln.strip() and not ln.startswith("#")} if f.is_file() else set()


@contextmanager
def clock_and_ids():
    """The paper bridge on a fixed clock with counting command ids (00..01, 00..02, ...) and a short wait for the trader's answer."""
    at = datetime.fromisoformat(NOW.replace("Z", "+00:00"))
    counter = iter(range(1, 1000))
    old = (paper_mod._age_s, paper_mod.uuid, paper_mod.WAIT_S)

    def age(ts):
        try:
            return (at - datetime.fromisoformat(str(ts).replace("Z", "+00:00"))).total_seconds()
        except (TypeError, ValueError):
            return None

    paper_mod._age_s = age
    paper_mod.uuid = SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=f"{next(counter):032x}"))
    paper_mod.WAIT_S = 0.4
    try:
        yield
    finally:
        paper_mod._age_s, paper_mod.uuid, paper_mod.WAIT_S = old


class Rig:
    """One app over a throwaway folder: options results, optional paper spool and composer, with the owner's token ready."""

    def __init__(self, tmp: Path, *, results: bool = True, paper: bool = False, composer: Composer | None = None, extra_allowed: bool = False,
                 futures: Path | None = None):
        self.tmp = tmp
        self.key = _key()
        access = AccessSettings(team_domain=TEAM, aud=AUD, allowed_emails=frozenset({OWNER}))
        data = tmp / "data"
        if not data.exists():
            world.build(data)
        self.results = tmp / "options-results"
        if results and not self.results.exists():
            build_results(self.results)
        self.paper_dir = tmp / "paper" if paper else None
        if self.paper_dir:
            (self.paper_dir / "public" / "commands").mkdir(parents=True, exist_ok=True)
            (self.paper_dir / "inbox").mkdir(exist_ok=True)
        cfg = Settings(data_dir=data, index_dir=tmp / "no-index", cache_dir=tmp / "cache", run_rate_burst=1000, run_rate_per_min=1000,
                       light_rate_burst=1000, light_rate_per_min=1000, options_dir=self.results, access=access, futures_dir=futures or tmp / "no-futures",
                       paper_dir=self.paper_dir, composer_dir=None, worker_url=None)
        self.client = TestClient(create_app(cfg, Verifier(access, fetch=Certs(self.key), clock=Clock()), composer=composer))

    def close(self):
        self.client.close()

    @property
    def H(self) -> dict:
        return {HEADER: self.key.token()}

    def call(self, method: str, path: str, sent=None, *, headers: dict | None = None) -> dict:
        h = self.H if headers is None else headers
        r = self.client.request(method, path, json=sent, headers=h) if sent is not None else self.client.request(method, path, headers=h)
        out: dict = {"request": f"{method} {path}", "status": r.status_code}
        if sent is not None:
            out["sent"] = sent
        out["body"] = r.json()
        return out


# ---------------------------------------------------------------------------------------------------------------------
# options results: two strategies x two periods, a dozen sparse "sessions" each
# ---------------------------------------------------------------------------------------------------------------------
def _month_starts(first_year: int, last_year: int) -> list[date]:
    days = []
    for y in range(first_year, last_year + 1):
        for m in range(1, 13):
            d = date(y, m, 1)
            while d.weekday() > 4:
                d += timedelta(days=1)
            days.append(d)
    days.append(date(last_year, 12, 31))
    return days


def build_results(out: Path) -> dict:
    """A results folder the way run_options.py publishes it, from a made-up NAV on the first weekday of each month (13 and 25 points)."""
    strategies = [
        {"key": "SPY_30D_95_110_COLLAR", "label": "Collar 95/110", "description": "Hold SPY, buy a 5% out-of-the-money put and sell a 10% out-of-the-money call every 30 days.",
         "params": [{"key": "target_dte", "label": "Days to expiry", "value": "30 days"}, {"key": "put_pct", "label": "Put strike", "value": "95% of SPY", "group": "Legs"}]},
        {"key": "TREND_PUT_SPREAD", "label": "Trend put spread", "description": "Hold SPY and buy a put spread when the trend turns down.",
         "params": [{"key": "sma_window", "label": "Trend window", "value": "100 sessions"}]},
    ]
    periods, results = [], {}
    for pid, label, y0, y1 in (("2020", "2020", 2020, 2020), ("2019-2020", "2019\u20132020", 2019, 2020)):
        days = _month_starts(y0, y1)
        per = {"id": pid, "label": label, "from": days[0].isoformat(), "to": days[-1].isoformat(), "sessions": len(days)}
        periods.append(per)
        bench = fake_run("SPY_BUY_HOLD", days, 0.004, 0.01)
        for i, st in enumerate(strategies):
            results[(st["key"], pid)] = ro.convert(st, per, fake_run(st["key"], days, 0.002 + 0.001 * i, 0.01), bench)
    man = ro.publish(out, strategies, periods, results, {"commit": COMMIT, "branch": "main", "dirty": False}, 1.5)
    path = out / "manifest.json"
    man = {**json.loads(path.read_text()), "generated_at": GENERATED}   # the one clock value the script writes
    path.write_text(json.dumps(man))
    return man


# ---------------------------------------------------------------------------------------------------------------------
# paper: the trader's state.json (schema 1, as mich_paper/snapshot.py writes it) and its command answers, all made up
# ---------------------------------------------------------------------------------------------------------------------
def paper_state(**over) -> dict:
    st = {
        "schema": 1, "generated_at": "2026-12-15T15:00:25Z", "trader_started": "2026-12-14T11:00:00Z", "citronix_commit": COMMIT,
        "status": {"state": "ok", "reason": None, "out_of_sync": False, "needs_reinit": False},
        "account": {"number": None, "initialised": True, "last_reconcile": {"at": "2026-12-15T15:00:00Z", "ok": True}},
        "unallocated": 100000.6,
        "minimums": {"as_of": "2026-12-15T14:55:00Z", "spot": 700.0, "strategies": {
            "SPY_30D_95_110_COLLAR": {"label": "Collar 95/110", "amount": 73920.4},
            "CONDITIONAL_BXMC": {"label": "Conditional covered call", "amount": 147834.0},
            "TREND_PUT_SPREAD": {"label": "Trend put spread", "amount": None, "reason": "it opens its hedge only when the trend turns down"}}},
        "strategies": {"SPY_30D_95_110_COLLAR": {"label": "Collar 95/110", "defaults": {"target_dte": 30}},
                       "CONDITIONAL_BXMC": {"label": "Conditional covered call", "defaults": {"target_dte": 35}},
                       "TREND_PUT_SPREAD": {"label": "Trend put spread", "defaults": {"sma_window": 100}}},
        "books": [
            {
                "id": 1, "code": "SPY_30D_95_110_COLLAR", "label": "Collar 95/110", "status": "running", "started": "2026-12-14T15:20:00Z", "stopped": None,
                "allocated": 75000.0, "cash": 2529.8, "value": 76111.3, "marks_missing": [], "settings": {"target_dte": 30}, "defaults": {"target_dte": 30},
                "citronix_commit": COMMIT, "start_spot": 700.0, "next_run": "2026-12-16T15:05:00+00:00", "stopping_at": None,
                "positions": [
                    {"symbol": "SPY", "kind": "stock", "right": None, "strike": None, "expiry": None, "qty": 103, "avg_price": 703.4, "mark": 707.1, "value": 72831.3},
                    {"symbol": "SPY270115C00780000", "kind": "option", "right": "call", "strike": 780.0, "expiry": "2027-01-15", "qty": -1, "avg_price": 5.5, "mark": 5.1, "value": -510.0},
                    {"symbol": "SPY270115P00650000", "kind": "option", "right": "put", "strike": 650.0, "expiry": "2027-01-15", "qty": 1, "avg_price": 5.7, "mark": 5.9, "value": 590.0}],
                "nav": [{"date": "2026-12-14", "nav": 75000.0, "spy": 700.0, "kind": "start"}, {"date": "2026-12-14", "nav": 75010.0, "spy": 703.0, "kind": "eod"},
                        {"date": "2026-12-15", "nav": 76111.3, "spy": 707.0, "kind": "eod"}],
                "fills": [{"ts": "2026-12-14T15:32:30Z", "symbol": "SPY270115P00650000", "qty": 1, "price": 5.7, "cash": -570.0, "source": "run"},
                          {"ts": "2026-12-14T15:32:00Z", "symbol": "SPY270115C00780000", "qty": -1, "price": 5.5, "cash": 550.0, "source": "run"},
                          {"ts": "2026-12-14T15:31:00Z", "symbol": "SPY", "qty": 103, "price": 703.4, "cash": -72450.2, "source": "run"}],
                "note": None,
            },
            {   # a book that was stopped: no positions, its final value, the day it stopped
                "id": 2, "code": "CONDITIONAL_BXMC", "label": "Conditional covered call", "status": "stopped", "started": "2026-12-10T15:20:00Z", "stopped": "2026-12-12T15:10:00Z",
                "allocated": 150000.0, "cash": 151200.5, "value": 151200.5, "marks_missing": [], "settings": {"target_dte": 35}, "defaults": {"target_dte": 35},
                "citronix_commit": COMMIT, "start_spot": 690.0, "next_run": None, "stopping_at": None, "positions": [],
                "nav": [{"date": "2026-12-10", "nav": 150000.0, "spy": 690.0, "kind": "start"}, {"date": "2026-12-11", "nav": 150800.0, "spy": 695.0, "kind": "eod"}],
                "fills": [], "note": "stopped by the owner",
            }],
        "recent_fills": [{"ts": "2026-12-14T15:32:30Z", "book_id": 1, "symbol": "SPY270115P00650000", "qty": 1, "price": 5.7, "cash": -570.0, "source": "run"},
                         {"ts": "2026-12-14T15:32:00Z", "book_id": 1, "symbol": "SPY270115C00780000", "qty": -1, "price": 5.5, "cash": 550.0, "source": "run"},
                         {"ts": "2026-12-14T15:31:00Z", "book_id": 1, "symbol": "SPY", "qty": 103, "price": 703.4, "cash": -72450.2, "source": "run"}],
        "events": [{"ts": "2026-12-12T15:10:00Z", "level": "info", "kind": "book_stopped", "message": "book 2: Conditional covered call stopped"}],
        "runs": [{"id": 1, "day": "2026-12-14", "kind": "decide", "trigger": "schedule", "started_at": "2026-12-14T15:05:00Z", "finished_at": "2026-12-14T15:06:10Z", "status": "ok"}],
        "schedule": {"decide_at_et": None, "next_run": "2026-12-16T15:05:00+00:00"},
    }
    st.update(over)
    return st


def _reply(status: str, message: str, **extra) -> dict:
    """What the trader writes to public/commands/<id>.json (mich_paper/commands.py `_result`), minus the id."""
    return {"status": status, "message": message, "at": "2026-12-15T15:00:31Z", **extra}


def paper_examples(tmp: Path) -> dict:
    """Each answer is made by its own app, so the command ids restart at 00..01 and the trader's reply (written before the request) finds its file."""
    out: dict = {}

    def one(name: str, state: dict | None, method: str, path: str, sent=None, trader: dict | None = None) -> None:
        with clock_and_ids():
            r = Rig(tmp / name.replace("/", "-"), paper=True)
            try:
                if state is not None:
                    (r.paper_dir / "public" / "state.json").write_text(json.dumps(state))
                if trader is not None:
                    (r.paper_dir / "public" / "commands" / f"{1:032x}.json").write_text(json.dumps({"id": f"{1:032x}", **trader}))
                out[name] = r.call(method, path, sent)
            finally:
                r.close()

    s = paper_state()
    one("paper/state", s, "GET", "/api/options/paper")
    one("paper/state-trader-silent", paper_state(generated_at="2026-12-15T12:00:25Z"), "GET", "/api/options/paper")
    one("paper/state-out-of-sync", paper_state(status={"state": "out_of_sync", "reason": "a position in the account is not in any book", "out_of_sync": True,
                                                        "needs_reinit": False, "since": "2026-12-15T14:00:00Z"}), "GET", "/api/options/paper")
    needs_reinit = paper_state(status={"state": "needs_reinit", "reason": "the paper account was reset", "out_of_sync": False, "needs_reinit": True,
                                       "since": "2026-12-15T14:00:00Z", "new_account": {"number": None, "cash": 100000.0}, "archives_books": 1})
    one("paper/state-needs-reinit", needs_reinit, "GET", "/api/options/paper")
    one("paper/state-unavailable", None, "GET", "/api/options/paper")
    start = {"strategy": "SPY_30D_95_110_COLLAR", "amount": 80000}
    one("paper/start-accepted", s, "POST", "/api/options/paper/start", start, _reply(
        "accepted", "started; the first orders go out at the next run window",
        result={"book": 2, "strategy": "SPY_30D_95_110_COLLAR", "amount": 80000.0, "minimum": 73920.4, "settings": {"target_dte": 30}, "note": ""}))
    one("paper/start-pending", s, "POST", "/api/options/paper/start", start)   # nobody answers within the wait
    one("paper/start-below-minimum", s, "POST", "/api/options/paper/start", {**start, "amount": 1000})
    one("paper/start-refused-by-trader", s, "POST", "/api/options/paper/start", start, _reply("refused", "Collar 95/110 cannot open a leg at today's SPY price: no option quotes"))
    one("paper/start-trader-silent", paper_state(generated_at="2026-12-15T12:00:25Z"), "POST", "/api/options/paper/start", start)
    one("paper/stop-accepted", s, "POST", "/api/options/paper/stop", {"book": 1},
        _reply("accepted", "stopping: positions are closed at the next run", result={"book": 1, "status": "stopping"}))
    one("paper/stop-stopped", s, "POST", "/api/options/paper/stop", {"book": 1},
        _reply("accepted", "stopped", result={"book": 1, "status": "stopped"}))   # a book with nothing to close
    one("paper/stop-unknown-book", s, "POST", "/api/options/paper/stop", {"book": 9})
    one("paper/reinit-accepted", needs_reinit, "POST", "/api/options/paper/reinit", {"confirm": "reinit"},
        _reply("accepted", "re-initialised", result={"archived": "books-2026-12-15.db", "initialised": True}))
    one("paper/reinit-not-needed", s, "POST", "/api/options/paper/reinit", {"confirm": "reinit"})
    return out


# ---------------------------------------------------------------------------------------------------------------------
# composer
# ---------------------------------------------------------------------------------------------------------------------
COLLAR = templates()[0]["spec"]
PSC = templates()[2]["spec"]
MIX = {"version": 2, "name": "Collar 95/110", "underlying": "SPY", "core": {"pct": 60}, "dte": 30, "when": {}, "execution": {"slippage": 0, "no_quote": "use_last"},
       "legs": [{"side": "buy", "type": "put", "strike": {"pct_of_spot": 95, "snap": "down"}, "qty": {"risk_budget_pct": 1.5}, "exit": {"type": "expiry"}},
                {"side": "sell", "type": "call", "strike": {"delta": 0.25}, "qty": {"per_100_shares": 0.6}, "exit": {"type": "expiry"}}]}
COLLAR_PREVIEW = {**COLLAR, "name": "Collar 95/110", "execution": {"slippage": 0, "no_quote": "use_last"}}
PSC_PREVIEW = {**PSC, "name": "Put-spread collar", "execution": {"slippage": 0.05, "no_quote": "use_last_or_zero"}}


def _composer(tmp: Path, *, worker_url: str | None, with_dir: bool = True, spot=None) -> Composer:
    results = tmp / "options-results"
    if not results.exists():
        build_results(results)

    def spot_of(sym: str):
        if spot is False:
            raise composer_mod.ApiError(503, "no_price", "no price")
        return QQQ_SPOT if sym == "QQQ" else SPY_SPOT

    return Composer(tmp / "composer" if with_dir else None, WorkerClient(worker_url, timeout=3), lambda: OptionsStore(results).meta()["periods"], spot_of)


def composer_plain_examples(tmp: Path) -> dict:
    """No worker needed: templates, previews, the empty list, and the refusal when nothing is configured."""
    out: dict = {}
    r = Rig(tmp / "c1", composer=_composer(tmp / "c1", worker_url=None))
    try:
        out["composer/templates"] = r.call("GET", "/api/options/templates")
        for name, spec in (("collar", COLLAR_PREVIEW), ("mix", MIX), ("psc", PSC_PREVIEW), ("qqq-collar", {**COLLAR_PREVIEW, "underlying": "QQQ", "name": "QQQ collar"})):
            out[f"composer/preview-{name}"] = r.call("POST", "/api/options/preview", {"spec": spec})
        out["composer/preview-refused"] = r.call("POST", "/api/options/preview", {"spec": {**COLLAR, "legs": [
            {"side": "sell", "type": "call", "strike": {"pct_of_spot": 105}, "qty": {"per_100_shares": 1.5}}]}})
        out["composer/strategies-empty"] = r.call("GET", "/api/options/strategies")
    finally:
        r.close()
    r = Rig(tmp / "c2", composer=_composer(tmp / "c2", worker_url=None, spot=False))
    try:
        out["composer/preview-no-spot"] = r.call("POST", "/api/options/preview", {"spec": COLLAR_PREVIEW})
    finally:
        r.close()
    r = Rig(tmp / "c3", composer=_composer(tmp / "c3", worker_url=None, with_dir=False))
    try:
        out["composer/save-unavailable"] = r.call("POST", "/api/options/strategies", {"name": "Mine", "spec": COLLAR_PREVIEW})
    finally:
        r.close()
    return out


def _wait(cond, timeout: float = 15.0, show=lambda: None):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting; state: {show()!r}")


def composer_worker_examples(tmp: Path) -> dict:
    """With a real worker server and a fake runner: runs, saved strategies, the meta that lists them."""
    out: dict = {}
    w = worker_kit.Worker(tmp)
    gate = threading.Event()
    w.runner.gate = gate
    w.runner.days_of = lambda frm, to: [d for d in _month_starts(int(frm[:4]), int(to[:4])) if frm <= d.isoformat() <= to] or [date.fromisoformat(frm)]
    clock = [CREATED]
    old_now = composer_mod._now
    composer_mod._now = lambda: clock[0]
    r = Rig(tmp / "w1", composer=_composer(tmp / "w1", worker_url=w.url))
    fake_ids: dict[str, str] = {}   # what the API or the worker makes up (random ids) -> the id the example shows

    def listing() -> list[dict]:
        return r.call("GET", "/api/options/strategies")["body"]["strategies"]

    def runs_of(name: str) -> dict:
        return next((s for s in listing() if s["name"] == name), {"runs": {}})["runs"]

    try:
        # a run of a spec, then one that fails
        started = r.call("POST", "/api/options/run", {"spec": COLLAR_PREVIEW, "from": "2020-01-02", "to": "2020-12-31"})
        started["body"].update(status="queued", started_at=None, run_s=None)   # whether the worker had taken the job when the answer was made is a race
        out["composer/run-queued"] = started
        job = started["body"]["id"]
        fake_ids[job] = "0000000000000001"
        gate.set()
        _wait(lambda: r.call("GET", f"/api/options/run/{job}")["body"]["status"] == "done")
        out["composer/run-done"] = r.call("GET", f"/api/options/run/{job}")
        w.runner.fail = "Timeout: the strategy needs more than 4 minutes"
        fid = r.call("POST", "/api/options/run", {"spec": {**COLLAR_PREVIEW, "name": "Slow one", "dte": 45}, "from": "2020-01-02", "to": "2020-12-31"})["body"]["id"]
        fake_ids[fid] = "0000000000000002"
        _wait(lambda: r.call("GET", f"/api/options/run/{fid}")["body"]["status"] == "failed")
        out["composer/run-failed"] = r.call("GET", f"/api/options/run/{fid}")
        out["composer/run-unknown"] = r.call("GET", "/api/options/run/0123456789abcdef")
        w.runner.fail = None

        # saved strategies: the first with its runs going, then done; a second whose runs fail
        gate.clear()
        saved = r.call("POST", "/api/options/strategies", {"name": "My collar", "spec": COLLAR_PREVIEW})
        a = saved["body"]["id"]
        fake_ids[a] = "MINE_0000000A"
        for run in saved["body"]["runs"].values():   # whether the first job had started when the answer was made is a race
            if run["status"] == "running":
                run["status"] = "queued"
        out["composer/strategy-saved"] = saved
        _wait(lambda: sorted(v["status"] for v in runs_of("My collar").values()) == ["queued", "running"], show=lambda: runs_of("My collar"))   # the 2nd is sent at the next reconcile
        out["composer/strategies-running"] = r.call("GET", "/api/options/strategies")
        gate.set()
        _wait(lambda: runs_of("My collar") and all(v["status"] == "done" for v in runs_of("My collar").values()), show=lambda: runs_of("My collar"))
        clock[0] = "2026-12-15T15:01:10Z"
        w.runner.fail = "RuntimeError: no option quotes for 2019-03-04"
        b = r.call("POST", "/api/options/strategies", {"name": "Put spread", "spec": PSC_PREVIEW})["body"]["id"]
        fake_ids[b] = "MINE_0000000B"
        _wait(lambda: runs_of("Put spread") and all(v["status"] == "failed" for v in runs_of("Put spread").values()), show=lambda: runs_of("Put spread"))
        out["composer/strategies-done-and-failed"] = r.call("GET", "/api/options/strategies")
        out["composer/strategy-name-taken"] = r.call("POST", "/api/options/strategies", {"name": "my COLLAR", "spec": MIX})
        out["composer/strategy-already-saved"] = r.call("POST", "/api/options/strategies", {"name": "Another name", "spec": PSC_PREVIEW})
        w.runner.fail = None
        out["options/meta-with-saved"] = r.call("GET", "/api/options/meta")
        out["options/result-saved"] = r.call("GET", f"/api/options/result?strategy={a}&period=2020")
        out["composer/strategy-deleted"] = r.call("DELETE", f"/api/options/strategies/{b}")
    finally:
        composer_mod._now = old_now
        gate.set()
        r.close()
        w.stop()
    return {k: _pin(v, fake_ids) for k, v in out.items()}


def _pin(example: dict, fake_ids: dict[str, str]) -> dict:
    """Swap the random ids for fixed ones and the clock-dependent job fields for fixed values (a run's seconds, when it started)."""
    raw = json.dumps(example)
    for real, fake in fake_ids.items():
        raw = raw.replace(real, fake)
    ex = json.loads(raw)
    body = ex["body"]
    if isinstance(body, dict) and "queued_s" in body:
        body["queued_s"] = 0.0 if body["queued_s"] is not None else None
        body["run_s"] = 1.5 if body["run_s"] is not None else None
        body["started_at"] = "2026-12-15T15:00:31Z" if body["started_at"] else None
    return ex


# ---------------------------------------------------------------------------------------------------------------------
# futures: the price board, a market, its front-month series, the Trend view's closes
# ---------------------------------------------------------------------------------------------------------------------
def futures_examples(tmp: Path) -> dict:
    out: dict = {}
    folder = futures_kit.build(tmp / "futures-data")
    r = Rig(tmp / "f1", futures=folder)
    try:
        out["futures/board"] = r.call("GET", "/api/options/futures")
        out["futures/market"] = r.call("GET", "/api/options/futures/ES")
        out["futures/market-single"] = r.call("GET", "/api/options/futures/MES")
        out["futures/market-unknown"] = r.call("GET", "/api/options/futures/NOPE")
        out["futures/front"] = r.call("GET", "/api/options/futures/ES/front")
        out["futures/front-none"] = r.call("GET", "/api/options/futures/MES/front")
        out["futures/closes"] = r.call("GET", "/api/options/futures/closes")
    finally:
        r.close()
    r = Rig(tmp / "f2")       # no futures folder at all: nothing to show yet
    try:
        out["futures/board-unavailable"] = r.call("GET", "/api/options/futures")
        out["futures/closes-unavailable"] = r.call("GET", "/api/options/futures/closes")
    finally:
        r.close()
    return out


# ---------------------------------------------------------------------------------------------------------------------
# options and errors
# ---------------------------------------------------------------------------------------------------------------------
def options_examples(tmp: Path) -> dict:
    out: dict = {}
    r = Rig(tmp / "o1")
    try:
        out["options/meta"] = r.call("GET", "/api/options/meta")
        out["options/result"] = r.call("GET", "/api/options/result?strategy=SPY_30D_95_110_COLLAR&period=2020")
        out["options/result-unknown-strategy"] = r.call("GET", "/api/options/result?strategy=NOPE&period=2020")
        out["errors/unauthorized"] = r.call("GET", "/api/options/meta", headers={})
        out["errors/forbidden"] = r.call("GET", "/api/options/meta", headers={HEADER: r.key.token(email="stranger@example.com")})
    finally:
        r.close()
    r = Rig(tmp / "o2", results=False)    # no manifest: the folder is empty
    try:
        out["options/meta-unavailable"] = r.call("GET", "/api/options/meta")
    finally:
        r.close()
    # the composer is configured but its worker does not answer (port 9 refuses): the meta says so
    r = Rig(tmp / "o3", composer=_composer(tmp / "o3", worker_url="http://127.0.0.1:9"))
    try:
        out["options/meta-worker-down"] = r.call("GET", "/api/options/meta")
    finally:
        r.close()
    return out


# ---------------------------------------------------------------------------------------------------------------------
def build_all(tmp: Path | None = None, *, with_worker: bool | None = None) -> dict[str, dict]:
    """{name: {request, [sent,] status, body}} for every example. `with_worker` None = when worker/ is in the tree (not in the API's Docker test image)."""
    with_worker = worker_kit.AVAILABLE if with_worker is None else with_worker
    own = tmp is None
    tmp = Path(tempfile.mkdtemp(prefix="mich-examples-")) if own else tmp
    try:
        out = {**options_examples(tmp), **futures_examples(tmp), **paper_examples(tmp), **composer_plain_examples(tmp)}
        if with_worker:
            out |= composer_worker_examples(tmp)
        return {k: canon(v) for k, v in sorted(out.items())}
    finally:
        if own:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
