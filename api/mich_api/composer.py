"""The composer's API side: previews, saved strategies (SQLite), and the hand-off to the options worker.

The API never imports citronix. Everything that needs a backtest goes to `mich-options-worker` over an internal HTTP link
(`MICH_WORKER_URL`); everything else (validation, the plain-words description, the payoff curve, the minimum capital) is the pure
`mich_composer` package, run right here.

Saved strategies live in `MICH_COMPOSER_DIR/composer.db`. Each save queues the five standard periods on the worker; the worker's
answers are picked up lazily (`reconcile`, on any read) rather than by a background thread, so the API holds no state that a restart
could lose: the database says what is done, queued or still to send.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
import threading
import time
import http.client
import urllib.error
import urllib.request
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

from mich_composer import preview as pv
from mich_composer import spec as sp
from mich_composer.describe import code_line, describe, params
from mich_composer.shape import wrap
from mich_composer.templates import templates

from . import matched as mt
from .errors import ApiError, bad

log = logging.getLogger("mich.api")

MAX_SAVED = 50
MAX_BODY = 16 * 1024
ID_RE = re.compile(r"MINE_[0-9A-F]{8}")
JOB_RE = re.compile(r"[0-9a-f]{16}")
RECONCILE_EVERY_S = 2.0
WORKER_TIMEOUT_S = 5.0
FINAL = ("done", "failed")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def unavailable(msg: str = "The strategy composer is not available right now.") -> ApiError:
    return ApiError(503, "composer_unavailable", msg, headers={"Retry-After": "30"})


def spec_error(e: sp.SpecError) -> ApiError:
    """422 naming the first problem, plus every problem as `errors` ({field, message, leg}) and as blocking `facts` ({leg, text, blocking})."""
    first = e.errors[0]
    facts = [{"leg": x.get("leg"), "text": x["message"], "blocking": True} for x in e.errors]
    return bad("invalid_spec", first["message"], first["field"] or None, errors=e.errors, facts=facts)


def parse_spec(spec: Any) -> dict:
    try:
        return sp.validate(spec)
    except sp.SpecError as e:
        raise spec_error(e) from None


def parse_dates(body: dict, underlying: str = sp.DEFAULT_UNDERLYING, known: dict[str, tuple[str, str]] | None = None) -> tuple[str, str]:
    try:
        return sp.check_dates(body.get("from"), body.get("to"), underlying, known)
    except sp.SpecError as e:
        raise spec_error(e) from None


def only_keys(body: object, allowed: set[str]) -> dict:
    if not isinstance(body, dict):
        raise bad("invalid_body", "the body must be a JSON object")
    extra = set(body) - allowed
    if extra:
        raise bad("unknown_field", f"unknown field '{sorted(extra)[0]}'", sorted(extra)[0])
    return body


# ---- the worker link ----------------------------------------------------------------------------------------------------
class WorkerClient:
    def __init__(self, base_url: str | None, timeout: float = WORKER_TIMEOUT_S) -> None:
        self.base = base_url.rstrip("/") if base_url else None
        self.timeout = timeout
        self._health: tuple[float, dict | None] = (0.0, None)

    def call(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> tuple[int, dict]:
        """-> (status, json). Raises 503 `composer_unavailable` when the worker cannot be reached or answers garbage."""
        if not self.base:
            raise unavailable()
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:   # noqa: S310  (our own internal URL)
                return r.status, json.loads(r.read(60_000_000))
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read(1_000_000))
            except (ValueError, OSError):
                raise unavailable("The composer worker gave an unreadable answer.") from None
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError, TimeoutError):
            raise unavailable("The composer worker cannot be reached.") from None

    def health(self) -> dict | None:
        """The worker's /healthz, cached for 15 s; None = down or not configured."""
        t, h = self._health
        if time.monotonic() - t < 15:
            return h
        try:
            code, body = self.call("GET", "/healthz", timeout=1.5)
            h = body if code == 200 else None
        except ApiError:
            h = None
        self._health = (time.monotonic(), h)
        return h

    @staticmethod
    def _version_of(h: dict) -> str:
        return f"{str(h.get('citronix') or '')[:12]}-{h.get('code_version') or ''}"

    def version(self) -> str:
        """What the worker's results are stamped with (its citronix commit and code version, from /healthz): a window-matched run of another version is run again."""
        return self._version_of(self.health() or {})

    def snapshot(self) -> tuple[dict[str, tuple[str, str]], str] | None:
        """(bounds, version) from ONE /healthz answer, so a pass over the window-matched runs plans and stamps with the same facts. None = the worker cannot say."""
        h = self.health()
        syms = ((h or {}).get("runner") or {}).get("symbols")
        if not h or not isinstance(syms, dict) or not syms:
            return None
        return ({s: (v["first"], v["last"]) for s, v in syms.items() if isinstance(v, dict) and "first" in v and "last" in v}, self._version_of(h))

    def bounds(self) -> dict[str, tuple[str, str]] | None:
        """{symbol: (first, last)} of the options data the worker has, from its /healthz (cached with it). None = the worker is down or too old to say."""
        h = self.health()
        syms = ((h or {}).get("runner") or {}).get("symbols")
        if not isinstance(syms, dict) or not syms:
            return None
        return {s: (v["first"], v["last"]) for s, v in syms.items() if isinstance(v, dict) and "first" in v and "last" in v}


# ---- saved strategies ---------------------------------------------------------------------------------------------------
SCHEMA_SQL = """
create table if not exists strategies (
  id text primary key, name text not null, name_key text not null unique, spec text not null, spec_hash text not null, created_at text not null);
create table if not exists runs (
  strategy_id text not null references strategies(id) on delete cascade, period text not null, status text not null, job_id text,
  cagr real, max_dd real, end_value real, error text, updated_at text not null, primary key (strategy_id, period));
""" + mt.SCHEMA_SQL


class Unknown(Exception):
    """The worker cannot say, right now, what data it has for the strategy's symbol."""


class Composer:
    def __init__(self, directory: Path | None, worker: WorkerClient, periods: Callable[[], list[dict]], spot: Callable[[str], tuple[float, str]],
                 builtins: Callable[[], list[str]] | None = None):
        """`builtins` = the keys of the built-in strategies the picker lists (SPY); they get window-matched runs too. None = none."""
        self.dir = Path(directory) if directory else None
        self.worker, self._periods, self._spot = worker, periods, spot
        self._builtins = builtins or (lambda: [])
        self._matched = mt.Matched(worker.call)
        self._matched_lock = threading.Lock()   # one pass at a time over the window-matched runs (a save's forced reconcile and a read's must not interleave)
        self._lock = threading.Lock()
        self._last_reconcile = 0.0
        self._sent: list[float] = []
        self._ready = False

    # -- database --
    def _db(self) -> sqlite3.Connection:
        if self.dir is None:
            raise unavailable("Saved strategies are not configured.")
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(self.dir / "composer.db", timeout=5, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("pragma foreign_keys=on")
            if not self._ready:
                con.execute("pragma journal_mode=wal")
                con.executescript(SCHEMA_SQL)
                self._ready = True
            return con
        except (sqlite3.Error, OSError):
            log.exception("composer database")
            raise unavailable("Saved strategies cannot be read right now.") from None

    @property
    def configured(self) -> bool:
        return self.dir is not None

    # -- preview and templates (no worker, no database) --
    def preview(self, spec_in: Any) -> dict:
        spec = parse_spec(spec_in)
        sym = spec["underlying"]
        try:
            spot, as_of = self._spot(sym)
        except ApiError:
            spot, as_of = None, None   # the shape does not need the price; strikes then read on a 100-dollar underlying
        S0 = spot or 100.0
        mc = pv.min_capital(spec, S0) if spot else {"amount": None, "reason": f"{sym}'s latest price is not available right now"}
        mc["spot_as_of"] = as_of
        pay = pv.payoff(spec, S0)
        return {"spec": spec, "spec_hash": sp.spec_hash(spec), "sentence": describe(spec), "code_line": code_line(spec), "params": params(spec),
                "spot": spot, "spot_as_of": as_of, "underlying": sym, "curve": pay["curve"], "reference": pay["reference"], "legs": pv.legs_today(spec, S0),
                "min_capital": mc, "facts": pv.facts(spec, S0), "notes": pay["notes"], "assumptions": pv.assumptions(sym),
                "basis": f"P&L as a fraction of capital at expiry, net of estimated premiums; {sym} move as a fraction"}

    @staticmethod
    def templates() -> dict:
        return {"templates": templates(), "limits": limits()}

    # -- throttle for runs (the worker has its own queue cap; this keeps one tab from filling it) --
    def _throttle(self, n: int = 1) -> None:
        now = time.monotonic()
        with self._lock:
            self._sent = [t for t in self._sent if now - t < 60]
            if len(self._sent) + n > 20:
                raise ApiError(429, "rate_limited", "Too many runs in a minute.", headers={"Retry-After": "15"})
            self._sent.extend([now] * n)

    # -- runs --
    def start_run(self, body: object) -> tuple[int, dict]:
        b = only_keys(body, {"spec", "strategy", "from", "to"})
        if ("spec" in b) == ("strategy" in b):
            raise bad("invalid_body", "give either spec or strategy (the id of a saved one)")
        if "strategy" in b:
            spec = self.get_spec(b["strategy"])
        else:
            spec = parse_spec(b["spec"])
        d_from, d_to = parse_dates(b, spec["underlying"], self._known(spec["underlying"]))
        self._throttle()
        code, out = self.worker.call("POST", "/jobs", {"spec": spec, "from": d_from, "to": d_to, "priority": "user",
                                                       **({"ref": b["strategy"]} if "strategy" in b else {})})
        return self._passthrough(code, out, 202)

    def _known(self, underlying: str) -> dict[str, tuple[str, str]] | None:
        """What the worker says it has, for validating dates. SPY needs no answer (its window is fixed); any other symbol needs the worker up."""
        known = self.worker.bounds()
        if known is None and underlying != sp.DEFAULT_UNDERLYING:
            raise unavailable("The composer worker cannot say which data it has right now.")
        return known

    def _need_data(self, underlying: str) -> None:
        """A strategy on a symbol the worker has no data for cannot be run, so it is not saved (its pre-runs would have nothing to run on): 422 naming `underlying`."""
        if underlying != sp.DEFAULT_UNDERLYING and sp.data_bounds(underlying, self._known(underlying)) is None:
            raise spec_error(sp.SpecError([{"field": "underlying", "message": f"there is no {underlying} options data loaded", "leg": None}]))

    def symbols(self) -> dict[str, dict]:
        """{symbol: {available, date_min, date_max}} for the page: what can be run today (a symbol the worker has no data for is unavailable)."""
        known = self.worker.bounds() if self.worker.base else None
        out = {}
        for s in sp.UNDERLYINGS:
            b = sp.data_bounds(s, known) if known is not None or s == sp.DEFAULT_UNDERLYING else None
            out[s] = {"available": b is not None, "date_min": b[0] if b else None, "date_max": b[1] if b else None}
        return out

    def _range(self, spec: dict, per: dict) -> tuple[str, str] | None:
        """A standard period as this spec's symbol can run it: clipped to the data it has (QQQ starts in 2012, so '2010-2015' runs 2012-2015).
        None = the period has too little of that symbol's data to run (less than MIN_RANGE_DAYS). Raises `Unknown` when the worker cannot say
        what data it has (down, restarting, or the symbol's folder is not there right now): the caller waits, it does not fail the run."""
        sym = spec["underlying"]
        b = sp.data_bounds(sym, self.worker.bounds())
        if b is None:
            raise Unknown()
        d_from, d_to = max(per["from"], b[0]), min(per["to"], b[1])
        return (d_from, d_to) if (date.fromisoformat(d_to) - date.fromisoformat(d_from)).days >= sp.MIN_RANGE_DAYS else None

    @staticmethod
    def _passthrough(code: int, out: dict, ok_status: int) -> tuple[int, dict]:
        if code in (200, 202) and "job" in out:
            return (200 if code == 200 else ok_status), public_job(out["job"])
        err = out.get("error") or {}
        if code == 422:
            raise ApiError(422, err.get("code", "invalid_spec"), err.get("message", "invalid"), extra={k: v for k, v in err.items() if k == "errors"})
        if code == 429:
            raise ApiError(429, "queue_full", "The backtest queue is full. Try again in a few minutes.", headers={"Retry-After": "60"})
        raise unavailable("The composer worker could not take the job.")

    def get_run(self, job_id: str) -> dict:
        if not JOB_RE.fullmatch(job_id or ""):
            raise bad("invalid_job", "not a job id", "id")
        code, out = self.worker.call("GET", f"/jobs/{job_id}?result=1", timeout=20)
        if code == 404:
            raise ApiError(404, "unknown_job", "No such run. It may have been lost when the worker restarted; start it again.")
        if code != 200 or "job" not in out:
            raise unavailable("The composer worker could not answer.")
        res = public_job(out["job"])
        if "result" in out:
            spec = out["job"].get("spec") or sp.validate({"version": 2, "core": {"pct": 100}})
            ref = out["job"].get("ref")
            key, label = "CUSTOM", spec.get("name") or "Custom strategy"
            if ref and ID_RE.fullmatch(ref):
                row = self._row(ref)
                if row:
                    key, label = ref, row["name"]
            rng = out["result"]["range"]
            period = {"id": "custom", "label": f"{rng['from']} \u2013 {rng['to']}"}
            res["result"] = wrap({"key": key, "label": label, "description": describe(spec), "params": params(spec)}, period, out["result"], spec["underlying"])
        return res

    # -- saved strategies --
    def _row(self, sid: str) -> sqlite3.Row | None:
        with closing(self._db()) as db:
            return db.execute("select * from strategies where id=?", (sid,)).fetchone()

    @staticmethod
    def _ok(row: sqlite3.Row) -> bool:
        """Can this code read the stored spec? A row it cannot (a spec from a newer version after a rollback, a hand edit) is skipped and logged, never a 500 for the whole list."""
        try:
            _load(row["spec"])
            return True
        except ValueError:
            log.warning("saved strategy %s has a spec this version cannot read; skipped", row["id"] if "id" in row.keys() else row["strategy_id"])
            return False

    @staticmethod
    def _hash(row: sqlite3.Row) -> str:
        """The spec's hash as this code computes it. The `spec_hash` column holds what the code that saved the row computed: a version 1 spec saved
        before QQQ hashes differently now (its normalised form gained fields), so the column is never used to look a result up or to compare."""
        return sp.spec_hash(_load(row["spec"]))

    def get_spec(self, sid: Any) -> dict:
        if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
            raise bad("invalid_strategy", "not a saved strategy id", "strategy")
        row = self._row(sid)
        if row is None:
            raise ApiError(404, "unknown_strategy", "No saved strategy with that id.")
        if not self._ok(row):
            raise ApiError(422, "unreadable_strategy", "This saved strategy was written by a different version and cannot be read here.")
        return _load(row["spec"])

    def save(self, body: object) -> tuple[int, dict]:
        """Create a saved strategy (201), or overwrite the one named by `id` (200): there is no save-as. A changed spec drops its old
        results and queues the five periods again; a rename alone keeps them. One transaction: checks and writes cannot interleave."""
        b = only_keys(body, {"id", "name", "spec"})
        spec = parse_spec(b.get("spec"))
        self._need_data(spec["underlying"])
        name = sp.clean_name(b.get("name", spec["name"]))
        if not name:
            raise bad("invalid_name", f"give it a plain name of 1 to {sp.NAME_MAX} characters", "name")
        spec = {**spec, "name": name}
        h = sp.spec_hash(spec)
        sid = b.get("id")
        if sid is not None and (not isinstance(sid, str) or not ID_RE.fullmatch(sid)):
            raise bad("invalid_strategy", "not a saved strategy id", "id")
        periods = self._periods()
        stale: list[str] = []
        with closing(self._db()) as db:
            db.execute("begin immediate")
            try:
                old = db.execute("select * from strategies where id=?", (sid,)).fetchone() if sid else None
                if sid and old is None:
                    raise ApiError(404, "unknown_strategy", "No saved strategy with that id.")
                if old is None and db.execute("select count(*) from strategies").fetchone()[0] >= MAX_SAVED:
                    raise ApiError(409, "too_many", f"At most {MAX_SAVED} saved strategies. Delete one first.")
                same = next((r for r in db.execute("select * from strategies where id is not ?", (sid,)) if self._ok(r) and self._hash(r) == h), None)
                if same:
                    raise ApiError(409, "already_saved", f"This is the same strategy as '{same['name']}'.", extra={"id": same["id"]})
                clash = db.execute("select id from strategies where name_key=? and id is not ?", (name.casefold(), sid)).fetchone()
                if clash:
                    raise ApiError(409, "name_taken", f"You already have a strategy called '{name}'.", extra={"id": clash["id"]})
                text = json.dumps(spec, separators=(",", ":"))
                if old is None:
                    for _ in range(20):
                        sid = "MINE_" + secrets.token_hex(4).upper()
                        if not db.execute("select 1 from strategies where id=?", (sid,)).fetchone():
                            break
                    db.execute("insert into strategies(id,name,name_key,spec,spec_hash,created_at) values (?,?,?,?,?,?)", (sid, name, name.casefold(), text, h, _now()))
                    fresh = True
                else:
                    db.execute("update strategies set name=?, name_key=?, spec=?, spec_hash=? where id=?", (name, name.casefold(), text, h, sid))
                    fresh = not self._ok(old) or self._hash(old) != h
                    if fresh:
                        stale = self._open_jobs(db, sid) + self._matched.forget(db, sid)   # its window-matched numbers were the old spec's: gone with its other runs
                        db.execute("delete from runs where strategy_id=?", (sid,))
                if fresh:
                    for per in periods:
                        db.execute("insert into runs(strategy_id,period,status,updated_at) values (?,?,?,?)", (sid, per["id"], "pending", _now()))
                db.execute("commit")
            except sqlite3.IntegrityError:
                db.execute("rollback")
                raise ApiError(409, "name_taken", f"You already have a strategy called '{name}'.") from None
            except BaseException:
                if db.in_transaction:
                    db.execute("rollback")
                raise
        self._cancel(stale)
        self.reconcile(force=True)
        return (201 if old is None else 200), self.one(sid)

    @staticmethod
    def _open_jobs(db: sqlite3.Connection, sid: str) -> list[str]:
        return [r["job_id"] for r in db.execute("select job_id from runs where strategy_id=? and status in ('queued','running') and job_id is not null", (sid,))]

    def _cancel(self, job_ids: list[str]) -> None:
        """Best effort: tell the worker to drop pre-runs nobody wants any more (a deleted or overwritten strategy)."""
        for j in job_ids:
            try:
                self.worker.call("DELETE", f"/jobs/{j}", timeout=2)
            except ApiError:
                return

    def delete(self, sid: str) -> dict:
        if not ID_RE.fullmatch(sid or ""):
            raise bad("invalid_strategy", "not a saved strategy id", "id")
        with closing(self._db()) as db:
            stale = self._open_jobs(db, sid)
            if db.execute("delete from strategies where id=?", (sid,)).rowcount == 0:
                raise ApiError(404, "unknown_strategy", "No saved strategy with that id.")
            stale += self._matched.forget(db, sid)
        self._cancel(stale)
        return {"deleted": sid}

    def _runs_of(self, db: sqlite3.Connection, sid: str) -> dict:
        return {r["period"]: {"status": r["status"], "cagr": r["cagr"], "max_dd": r["max_dd"], "error": r["error"]}
                for r in db.execute("select * from runs where strategy_id=?", (sid,))}

    def _entry(self, db: sqlite3.Connection, r: sqlite3.Row) -> dict:
        spec = _load(r["spec"])
        return {"id": r["id"], "key": r["id"], "name": r["name"], "label": r["name"], "description": describe(spec), "params": params(spec),
                "code_line": code_line(spec), "sentence": describe(spec), "spec": spec, "spec_hash": self._hash(r), "created": r["created_at"],
                "mine": True, "underlying": spec["underlying"], "runs": self._runs_of(db, r["id"])}

    def one(self, sid: str) -> dict:
        with closing(self._db()) as db:
            r = db.execute("select * from strategies where id=?", (sid,)).fetchone()
            return self._entry(db, r)

    def listing(self) -> dict:
        self.reconcile()
        with closing(self._db()) as db:
            rows = db.execute("select * from strategies order by created_at, id").fetchall()
            return {"strategies": [self._entry(db, r) for r in rows if self._ok(r)], "limits": limits()}

    # -- keeping the pre-runs moving --
    def reconcile(self, force: bool = False) -> None:
        """Send what is still to send, pick up what finished. Cheap when there is nothing open; never raises (a down worker is retried)."""
        if self.dir is None or not self.worker.base:
            return
        now = time.monotonic()
        with self._lock:
            if not force and now - self._last_reconcile < RECONCILE_EVERY_S:
                return
            self._last_reconcile = now
        try:
            periods_list = self._periods()
            periods = {p["id"]: p for p in periods_list}
        except ApiError:
            return
        try:
            with closing(self._db()) as db:
                todo = db.execute("select r.*, s.spec, s.spec_hash as shash from runs r join strategies s on s.id=r.strategy_id where r.status not in ('done','failed')").fetchall()
                for r in todo:
                    per = periods.get(r["period"])
                    if per is None:
                        continue
                    if not self._ok(r):
                        continue
                    spec = _load(r["spec"])
                    try:
                        self._advance(db, r, spec, per)
                    except ApiError:
                        return   # the worker is down: leave everything as it is and try again on the next read
                self._reconcile_matched(db, periods_list)   # after the strategies' own runs: these are the lowest priority
        except ApiError:
            return

    # -- window-matched runs (see mich_api/matched.py) --
    def _matched_targets(self, db: sqlite3.Connection, periods: list[dict], bounds: dict[str, tuple[str, str]]) -> list[mt.Target]:
        """The runs that should exist now: every built-in the picker lists and every readable saved strategy, over each other index's window.
        Raises ApiError when the built-in list cannot be read (the manifest is being rewritten): the caller then leaves the table alone."""
        subjects: list[tuple[str, str, str, dict | None]] = [(k, sp.DEFAULT_UNDERLYING, "builtin", None) for k in self._builtins()]
        for r in db.execute("select * from strategies order by created_at, id"):
            if self._ok(r):
                spec = _load(r["spec"])
                subjects.append((r["id"], spec["underlying"], sp.spec_hash(spec), spec))
        ok = lambda a, b: (date.fromisoformat(b) - date.fromisoformat(a)).days >= sp.MIN_RANGE_DAYS   # noqa: E731
        return mt.targets(periods, bounds, subjects, ok)

    def _reconcile_matched(self, db: sqlite3.Connection, periods: list[dict]) -> None:
        """One pass: plan, bring the table in line, move the runs along. Plans only from facts it could read (one health answer, the manifest): if either is
        missing the table is left exactly as it is, never emptied. Only one pass runs at a time; a read that finds one running skips the part (the 5 s loop does it)."""
        snap = self.worker.snapshot()
        if snap is None:
            return   # the worker cannot say what data it has
        if not self._matched_lock.acquire(blocking=False):
            return
        try:
            bounds, version = snap
            try:
                want = self._matched_targets(db, periods, bounds)
            except ApiError:
                return
            self._cancel(self._matched.sync(db, want, version))
            self._matched.advance(db, want, version, short_error)
        finally:
            self._matched_lock.release()

    def _advance(self, db: sqlite3.Connection, r: sqlite3.Row, spec: dict, per: dict) -> None:
        job = None
        if r["status"] in ("queued", "running") and r["job_id"]:
            code, out = self.worker.call("GET", f"/jobs/{r['job_id']}")
            if code == 200:
                job = out["job"]
            elif code == 404:   # the worker restarted and forgot it
                db.execute("update runs set status='pending', job_id=null, updated_at=? where strategy_id=? and period=? and (select spec_hash from strategies where id=?)=?",
                           (_now(), r["strategy_id"], r["period"], r["strategy_id"], r["shash"]))
                return
            else:
                return
        else:
            try:
                rng = self._range(spec, per)
            except Unknown:
                return   # the worker cannot say what data it has yet: stay pending, ask again on the next read
            if rng is None:
                db.execute("update runs set status='failed', error=?, updated_at=? where strategy_id=? and period=? and (select spec_hash from strategies where id=?)=?",
                           (f"no {spec['underlying']} data in this period", _now(), r["strategy_id"], r["period"], r["strategy_id"], r["shash"]))
                return
            code, out = self.worker.call("POST", "/jobs", {"spec": spec, "from": rng[0], "to": rng[1], "ref": r["strategy_id"], "priority": "prerun"})
            if code in (200, 202) and "job" in out:
                job = out["job"]
            elif code == 429:
                return   # queue full: stay pending
            else:
                db.execute("update runs set status='failed', error=?, updated_at=? where strategy_id=? and period=? and (select spec_hash from strategies where id=?)=?",
                           (short_error((out.get("error") or {}).get("message", "the worker refused the job")), _now(), r["strategy_id"], r["period"], r["strategy_id"], r["shash"]))
                return
        st = job["status"]
        s = job.get("summary") or {}
        # only if the strategy still has the spec this job was for (a save may have overwritten it while we were talking to the worker)
        db.execute("update runs set status=?, job_id=?, cagr=?, max_dd=?, end_value=?, error=?, updated_at=? where strategy_id=? and period=? "
                   "and (select spec_hash from strategies where id=?)=?",
                   (st, job["id"], s.get("cagr"), s.get("max_dd"), s.get("end_value"), short_error(job.get("error")), _now(), r["strategy_id"], r["period"],
                    r["strategy_id"], r["shash"]))

    # -- what /api/options/meta and /result add --
    def meta_extra(self) -> dict:
        """{strategies: [...], summary: {period: {id: {cagr, max_dd}}}, results: [{strategy, period}], matched: {...}} for the saved strategies.
        `matched` = {index: {period: {strategy | SPY_BUY_HOLD: {cagr, max_dd}}}}: the SPY strategies (built-ins and saved) and SPY buy and hold over that
        index's window of the period, for the picker on that index's pages; a run that is not done yet has no entry. `matched_pending` = how many are still to go (the page
        asks again while it is above 0)."""
        if not self.configured:
            return {"strategies": [], "summary": {}, "results": [], "matched": {}, "matched_pending": 0}
        self.reconcile()
        with closing(self._db()) as db:
            rows = db.execute("select * from strategies order by created_at, id").fetchall()
            out_s, summary, results = [], {}, []
            for r in rows:
                if not self._ok(r):
                    continue
                e = self._entry(db, r)
                out_s.append({"key": e["key"], "label": e["label"], "description": e["description"], "params": e["params"], "mine": True, "underlying": e["underlying"],
                              "code_line": e["code_line"], "spec_hash": e["spec_hash"], "created": e["created"],
                              "runs": {p: v["status"] for p, v in e["runs"].items()}})
                for p, v in e["runs"].items():
                    if v["status"] == "done":
                        summary.setdefault(p, {})[e["key"]] = {"cagr": v["cagr"], "max_dd": v["max_dd"]}
                        results.append({"strategy": e["key"], "period": p})
            return {"strategies": out_s, "summary": summary, "results": results, "matched": self._matched.summary(db, {x["key"]: x["spec_hash"] for x in out_s}), "matched_pending": self._matched.pending(db)}

    def result(self, sid: str, period_id: str) -> bytes:
        """A saved strategy's standard-period result, in the same bytes shape as a built-in's."""
        if not self.configured:
            raise bad("invalid_strategy", "strategy must be one of the listed strategies", "strategy")
        row = self._row(sid)
        if row is None:
            raise bad("invalid_strategy", "strategy must be one of the listed strategies", "strategy")
        if not self._ok(row):
            raise ApiError(422, "unreadable_strategy", "This saved strategy was written by a different version and cannot be read here.")
        per = {p["id"]: p for p in self._periods()}.get(period_id)
        if per is None:
            raise bad("invalid_period", "period must be one of the listed periods", "period")
        with closing(self._db()) as db:
            run = db.execute("select status from runs where strategy_id=? and period=?", (sid, period_id)).fetchone()
        if run is None or run["status"] != "done":
            raise ApiError(404, "not_ready", "This period has not been run yet.", extra={"status": run["status"] if run else "missing"})
        spec = _load(row["spec"])
        try:
            rng = self._range(spec, per)
        except Unknown:
            raise unavailable("The composer worker cannot say which data it has right now.") from None
        if rng is None:
            raise ApiError(404, "not_ready", "There is no data for this strategy in this period.", extra={"status": "failed"})
        code, out = self.worker.call("GET", f"/results/{self._hash(row)}?from={rng[0]}&to={rng[1]}", timeout=20)
        if code == 404:   # the worker's cache lost it (wiped, or a new code version): queue the run again
            with closing(self._db()) as db:
                db.execute("update runs set status='pending', job_id=null, updated_at=? where strategy_id=? and period=? and status='done'", (_now(), sid, period_id))
            self._last_reconcile = 0.0
            raise ApiError(404, "not_ready", "The stored result is gone; it is being run again.", extra={"status": "pending"})
        if code != 200:
            raise unavailable("The composer worker could not answer.")
        body = wrap({"key": sid, "label": row["name"], "description": describe(spec), "params": params(spec)},
                    {"id": period_id, "label": per["label"]}, out["result"], spec["underlying"])
        return json.dumps(body, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def _load(text: str) -> dict:
    """A stored spec in its current (version 2) form. Reading never rewrites it: a version 1 spec is migrated here, every time it is read.
    Raises ValueError (SpecError is one) for a row this code cannot read (a future version after a rollback, a hand edit)."""
    return sp.validate(json.loads(text))


def short_error(e: str | None) -> str | None:
    """A short lower-case reason for the page: `timed out after 4 minutes`, `the worker stopped, try again`, or the message itself."""
    if not e:
        return None
    m = re.match(r"timed out after (\d+) s", e)
    if m:
        mins = int(m.group(1)) / 60
        return f"timed out after {mins:g} minute{'s' if mins != 1 else ''}"
    if "runner" in e:
        return "the worker stopped, try again"
    msg = re.sub(r"^[A-Za-z_.]+(Error|Exception): ", "", e).strip().rstrip(".")
    return (msg[:1].lower() + msg[1:])[:100] or "the run failed"


def public_job(j: dict) -> dict:
    """What the page needs: id, status (queued|running|done|failed), ahead (jobs before it), started_at, a short error, timings."""
    out = {k: j.get(k) for k in ("id", "status", "cached", "ahead", "started_at", "queued_s", "run_s", "eta_s", "summary", "from", "to")}
    out["error"] = short_error(j.get("error"))
    return out


def limits() -> dict:
    return {"underlyings": list(sp.UNDERLYINGS), "max_legs": sp.MAX_LEGS, "max_saved": MAX_SAVED, "date_min": sp.DATA_FIRST, "date_max": sp.DATA_LAST, "min_range_days": sp.MIN_RANGE_DAYS,
            "name_max": sp.NAME_MAX, "dte": list(sp.DTE), "core_pct": [0, 100], "pct_of_spot": list(sp.PCT_OF_SPOT), "delta": list(sp.DELTA),
            "per_100_shares": list(sp.PER_100), "risk_budget_pct": list(sp.RISK_BUDGET_PCT), "sma_days": list(sp.SMA_DAYS), "iv_pct": list(sp.IV_PCT),
            "take_profit_pct": list(sp.TAKE_PROFIT_PCT), "stop_loss_pct": list(sp.STOP_LOSS_PCT), "slippage": list(sp.SLIPPAGE)}
