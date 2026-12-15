"""Window-matched pre-runs: the picker's like-for-like numbers across indexes.

A period chip keeps its id on every index but a chip that starts before an index's data does runs from that index's first day
(`2010-2023` on QQQ is 2012-2023). A strategy on an index whose data starts earlier (every SPY strategy, built-in or saved) ran the longer
span under that id, so on a QQQ page its row would sit under a label that is not its own. This module runs those strategies over the
page index's window as well, so the picker compares like with like:

    SPY built-ins  (citronix classes)  ─┐
    SPY saved strategies (specs)        ─┴─►  for each other index P and each chip that starts before P's data: one run over P's window

Runs go to the worker at the lowest priority (`background`: behind a person's own Run and behind the save-time pre-runs), at most
`MAX_IN_FLIGHT` at a time, and are cached by the worker like every other run. The table below is the API's memory of what each run came to,
stamped with what it was for (the strategy's spec hash, the window, the worker's code+citronix version): a stamp that no longer matches
means the run is queued again. Nothing here raises to the caller: a worker that is down leaves everything as it is for the next read.

The reverse (an index with later data under an earlier index's chip: QQQ rows on an SPY page) is shown as it is, the strategy's own numbers.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

SCHEMA_SQL = """
create table if not exists matched_runs (
  subject text not null, symbol text not null, period text not null,
  ident text not null, d_from text not null, d_to text not null, version text not null,
  status text not null, job_id text, cagr real, max_dd real, end_value real, bench_cagr real, bench_max_dd real, error text,
  attempts integer not null default 0, updated_at text not null, primary key (subject, symbol, period));
"""
MAX_IN_FLIGHT = 3        # queued or running on the worker at once: a person's save or Run is never stuck behind a wall of these
MAX_ATTEMPTS = 3         # a run that failed (a timeout, a worker hiccup) is tried again after RETRY_AFTER_S, this many times in all; then it stays failed
RETRY_AFTER_S = 600
SILENT_FOR_S = 900       # an open run the worker has not been able to report on for this long is given up on (a failed attempt)
OPEN = ("queued", "running")
BENCH_KEY = "SPY_BUY_HOLD"   # the picker's benchmark row (mich_composer.shape.BENCHMARK["key"])


@dataclass(frozen=True)
class Target:
    """One run that should exist: `subject` (a built-in key or a saved strategy id) over `symbol`'s window of `period`."""
    subject: str
    symbol: str
    period: str
    ident: str                   # what the run is of: "builtin", or the saved strategy's spec hash
    d_from: str
    d_to: str
    spec: dict | None = None     # a saved strategy's spec; None for a built-in

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.subject, self.symbol, self.period)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def windows(periods: list[dict], bounds: dict[str, tuple[str, str]] | None, lengths_ok: Callable[[str, str], bool]) -> list[tuple[str, dict, str, str]]:
    """[(symbol, period, from, to)] for every index whose data starts inside a standard period: that period over the index's own span.
    `bounds` is {symbol: (first, last)} from the worker; None (worker silent) = no windows."""
    out = []
    for sym, (first, last) in sorted((bounds or {}).items()):
        for per in periods:
            if per["from"] >= first:
                continue   # the chip does not relabel on this index: the ordinary pre-run is already like for like
            d_from, d_to = first, min(per["to"], last)
            if lengths_ok(d_from, d_to):
                out.append((sym, per, d_from, d_to))
    return out


def targets(periods: list[dict], bounds: dict[str, tuple[str, str]] | None, subjects: list[tuple[str, str, str, dict | None]],
            lengths_ok: Callable[[str, str], bool]) -> list[Target]:
    """Every run that should exist. `subjects` = [(id, its own index, ident, spec or None)]. A subject is run over an index's window only if its own
    data starts earlier than that index's (QQQ rows on QQQ pages, or on SPY pages, are the ordinary runs) and reaches the window's end."""
    out: list[Target] = []
    for sym, per, d_from, d_to in windows(periods, bounds, lengths_ok):
        for sid, own, ident, spec in subjects:
            ob = (bounds or {}).get(own)
            if ob is None or ob[0] >= d_from or ob[1] < d_to or own == sym:
                continue
            out.append(Target(sid, sym, per["id"], ident, d_from, d_to, spec))
    return out


class Matched:
    """The matched_runs table and the traffic with the worker. `call(method, path, body) -> (status, json)` is the composer's worker link."""

    def __init__(self, call: Callable[..., tuple[int, dict]]) -> None:
        self.call = call

    # -- keeping the table in line with what should exist --
    def sync(self, db: sqlite3.Connection, want: list[Target], version: str) -> list[str]:
        """Add the runs that are missing, queue again those whose stamp no longer matches, drop those nobody wants. -> job ids of open runs that
        are now stale (to cancel on the worker)."""
        have = {(r["subject"], r["symbol"], r["period"]): r for r in db.execute("select * from matched_runs")}
        wanted = {t.key: t for t in want}
        stale: list[str] = []
        for k, r in have.items():
            if k not in wanted:
                if r["job_id"] and r["status"] in OPEN:
                    stale.append(r["job_id"])
                db.execute("delete from matched_runs where subject=? and symbol=? and period=?", k)
        for k, t in wanted.items():
            r = have.get(k)
            if r is None:
                db.execute("insert into matched_runs(subject,symbol,period,ident,d_from,d_to,version,status,updated_at) values (?,?,?,?,?,?,?,?,?)",
                           (*k, t.ident, t.d_from, t.d_to, version, "pending", _now()))
            elif (r["ident"], r["d_from"], r["d_to"], r["version"]) != (t.ident, t.d_from, t.d_to, version):
                if r["job_id"] and r["status"] in OPEN:
                    stale.append(r["job_id"])
                db.execute("update matched_runs set ident=?, d_from=?, d_to=?, version=?, status='pending', job_id=null, cagr=null, max_dd=null, end_value=null, "
                           "bench_cagr=null, bench_max_dd=null, error=null, attempts=0, updated_at=? where subject=? and symbol=? and period=?",
                           (t.ident, t.d_from, t.d_to, version, _now(), *k))
        return stale

    def forget(self, db: sqlite3.Connection, subject: str) -> list[str]:
        """A saved strategy was deleted: its rows go, and so do its runs still waiting on the worker (-> their job ids)."""
        ids = [r["job_id"] for r in db.execute("select job_id from matched_runs where subject=? and status in ('queued','running') and job_id is not null", (subject,))]
        db.execute("delete from matched_runs where subject=?", (subject,))
        return ids

    # -- moving them along --
    def advance(self, db: sqlite3.Connection, want: list[Target], version: str, short_error: Callable[[str | None], str | None]) -> None:
        """Send what is still to send (at most MAX_IN_FLIGHT open at once) and pick up what finished. A worker that is down raises ApiError to the caller,
        who leaves everything as it is. A row is only touched while its stamp is what `want` says it should be (a save may have changed it since), and
        a finished row is never written over."""
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=RETRY_AFTER_S)).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.execute("update matched_runs set status='pending', job_id=null where status='failed' and attempts < ? and updated_at <= ?", (MAX_ATTEMPTS, cutoff))
        by_key = {t.key: t for t in want}
        rows = [r for r in db.execute("select * from matched_runs where status not in ('done','failed') order by period desc, symbol, subject")]
        open_now = sum(1 for r in rows if r["status"] in OPEN)
        for r in rows:
            t = by_key.get((r["subject"], r["symbol"], r["period"]))
            if t is None or (r["ident"], r["d_from"], r["d_to"], r["version"]) != (t.ident, t.d_from, t.d_to, version):
                continue   # not (or no longer) what should exist: the next sync deals with it
            guard = (r["subject"], r["symbol"], r["period"], r["ident"], r["version"])
            where = "where subject=? and symbol=? and period=? and ident=? and version=? and status not in ('done','failed')"
            if r["status"] in OPEN and r["job_id"]:
                code, out = self.call("GET", f"/jobs/{r['job_id']}")
                if code == 404:   # the worker restarted and forgot it: ask for it again
                    db.execute(f"update matched_runs set status='pending', job_id=null, updated_at=? {where}", (_now(), *guard))
                    continue
                if code != 200:   # it cannot say right now: keep waiting, but not for ever (every good answer renews updated_at)
                    if r["updated_at"] <= (datetime.now(timezone.utc) - timedelta(seconds=SILENT_FOR_S)).strftime("%Y-%m-%dT%H:%M:%SZ"):
                        self._failed(db, where, guard, "the worker could not report on it", r["job_id"])
                    continue
                job = out["job"]
            else:
                if open_now >= MAX_IN_FLIGHT:
                    continue
                body: dict = {"from": t.d_from, "to": t.d_to, "ref": t.subject, "priority": "background"}
                body.update({"spec": t.spec} if t.spec is not None else {"builtin": t.subject})
                code, out = self.call("POST", "/jobs", body)
                if code == 429 or code >= 500:
                    continue   # queue full, or the worker is not well right now: stay pending, no try used
                if code not in (200, 202) or "job" not in out:
                    self._failed(db, where, guard, short_error((out.get("error") or {}).get("message", "the worker refused the job")))
                    continue
                job = out["job"]
                if job["status"] in OPEN:
                    open_now += 1
            s = job.get("summary") or {}
            b = s.get("benchmark") or {}
            if job["status"] == "failed":
                self._failed(db, where, guard, short_error(job.get("error")) or "the run failed", job["id"])
                continue
            db.execute(f"update matched_runs set status=?, job_id=?, cagr=?, max_dd=?, end_value=?, bench_cagr=?, bench_max_dd=?, error=null, updated_at=? {where}",
                       (job["status"], job["id"], s.get("cagr"), s.get("max_dd"), s.get("end_value"), b.get("cagr"), b.get("max_dd"), _now(), *guard))

    @staticmethod
    def _failed(db: sqlite3.Connection, where: str, guard: tuple, error: str | None, job_id: str | None = None) -> None:
        db.execute(f"update matched_runs set status='failed', job_id=?, error=?, attempts=attempts+1, updated_at=? {where}", (job_id, error, _now(), *guard))

    # -- what the page reads --
    @staticmethod
    def pending(db: sqlite3.Connection) -> int:
        """How many runs are still going or waiting, including failed ones that will be tried again (one that is given up on is not: it stays a dash)."""
        return db.execute("select count(*) from matched_runs where status not in ('done','failed') or (status='failed' and attempts < ?)", (MAX_ATTEMPTS,)).fetchone()[0]

    @staticmethod
    def summary(db: sqlite3.Connection, saved: dict[str, str]) -> dict:
        """{symbol: {period: {subject | SPY_BUY_HOLD: {cagr, max_dd}}}} for the runs that are done. A run still going (or failed) has no entry: the picker shows a dash.
        The benchmark row is SPY buy and hold over the same window, read from any built-in's run (they all carry it).
        `saved` = {saved strategy id: its current spec hash}: a saved strategy's row counts only if it is of that spec (a save may have changed it since the run was planned)."""
        out: dict[str, dict[str, dict]] = {}
        for r in db.execute("select * from matched_runs where status='done' order by subject"):
            if r["subject"].startswith("MINE_") and saved.get(r["subject"]) != r["ident"]:
                continue
            cell = out.setdefault(r["symbol"], {}).setdefault(r["period"], {})
            cell[r["subject"]] = {"cagr": r["cagr"], "max_dd": r["max_dd"]}
            if r["bench_cagr"] is not None and r["bench_max_dd"] is not None:
                cell.setdefault(BENCH_KEY, {"cagr": r["bench_cagr"], "max_dd": r["bench_max_dd"]})
        return out
