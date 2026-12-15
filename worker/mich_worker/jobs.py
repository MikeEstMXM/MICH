"""The job queue: one job at a time, a cache in front of it.

submit() validates the spec itself (the worker never trusts the API), answers from the cache when the same (citronix commit, code
version, spec, dates) has been run, joins an identical job already waiting or running, and otherwise queues. A single thread takes
jobs in order and hands each to the runner process with a timeout.
"""
from __future__ import annotations

import collections
import logging
import threading
import time
import uuid
from typing import Any, Callable

from mich_composer.builtins import builtin_hash, is_builtin
from mich_composer.spec import SpecError, check_dates, spec_hash, validate

from .cache import Cache

log = logging.getLogger("mich.worker")


class QueueFull(Exception):
    pass


def summary_of(core: dict, with_benchmark: bool = False) -> dict:
    """The headline numbers of a result. A built-in's also carry its benchmark's (SPY buy and hold): the picker's last row is read from them."""
    s = core["stats"]["portfolio"]
    out = {"cagr": s["cagr"], "max_dd": s["max_drawdown"]["depth"], "end_value": s["end_value"]}
    if with_benchmark:
        b = core["stats"]["benchmark"]
        out["benchmark"] = {"cagr": b["cagr"], "max_dd": b["max_drawdown"]["depth"]}
    return out


# a person's own Run goes before the save-time pre-runs, and those before the window-matched ones (nothing running is interrupted)
PRIORITIES = {"user": 0, "prerun": 1, "background": 2}


class Job:
    def __init__(self, spec: dict, spec_hash_: str, d_from: str, d_to: str, ref: str | None, priority: str = "user") -> None:
        self.priority = priority
        self.builtin: str | None = spec.get("builtin") if set(spec) == {"builtin"} else None   # a built-in's "spec" is just its key
        self.id = uuid.uuid4().hex[:16]
        self.spec, self.hash, self.d_from, self.d_to, self.ref = spec, spec_hash_, d_from, d_to, ref
        self.status = "queued"
        self.queued_at = time.time()
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.error: str | None = None
        self.summary: dict | None = None
        self.cached = False
        self.seconds: float | None = None

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.hash, self.d_from, self.d_to)

    @property
    def order(self) -> tuple[int, float]:
        return (PRIORITIES[self.priority], self.queued_at)


class Jobs:
    def __init__(self, cache: Cache, run: Callable[[dict, str, str, float], dict], timeout_s: float = 240.0, max_queue: int = 30,
                 keep: int = 300, max_prerun: int | None = None, bounds: Callable[[], dict[str, tuple[str, str]]] | None = None) -> None:
        self.cache, self._run, self.timeout_s, self.max_queue, self.keep = cache, run, timeout_s, max_queue, keep
        self._bounds = bounds   # {symbol: (first, last)} of the data this worker has; None = SPY's fixed window only
        # pre-runs may use only part of the queue, so a person's own Run always finds room (the API leaves a refused pre-run pending and retries)
        self.max_prerun = max_prerun if max_prerun is not None else max(1, (max_queue * 2) // 3)
        self._lock = threading.Condition()
        self._queue: list[Job] = []
        self._jobs: dict[str, Job] = {}
        self._current: Job | None = None
        self._recent: collections.deque[float] = collections.deque(maxlen=20)   # seconds of real (uncached) runs
        self._stop = False
        self._thread = threading.Thread(target=self._loop, name="mich-worker-queue", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        with self._lock:
            self._stop = True
            self._lock.notify_all()

    # ---- API used by the server ----
    def submit(self, spec_in: Any, d_from: Any, d_to: Any, ref: str | None = None, priority: str = "user", builtin: Any = None) -> Job:
        """Queue a composer spec, or (`builtin` = one of the ten built-in keys, spec_in None) that citronix strategy on SPY's data over the window."""
        if priority not in PRIORITIES:
            raise ValueError("priority must be user, prerun or background")
        if builtin is not None:
            if spec_in is not None or not is_builtin(builtin):
                raise ValueError("give either a spec or the key of a built-in strategy")
            spec, h, underlying = {"builtin": builtin}, builtin_hash(builtin), "SPY"
        else:
            spec = validate(spec_in)           # SpecError -> the server answers 422
            h, underlying = spec_hash(spec), spec["underlying"]
        d_from, d_to = check_dates(d_from, d_to, underlying, self._bounds() if self._bounds else None)
        with self._lock:
            for j in list(self._queue) + ([self._current] if self._current else []):
                if j.key == (h, d_from, d_to):
                    if j.status == "queued" and PRIORITIES[priority] < PRIORITIES[j.priority]:
                        j.priority = priority   # a person asked for what was only a pre-run: it moves up
                    return j
            job = Job(spec, h, d_from, d_to, ref, priority)
            hit = self.cache.get(h, d_from, d_to)
            if hit is not None:
                job.status, job.cached = "done", True
                job.started_at = job.finished_at = time.time()
                job.summary, job.seconds = summary_of(hit["core"], bool(job.builtin)), hit.get("run_seconds")
                self._remember(job)
                return job
            if len(self._queue) >= self.max_queue or (priority != "user" and sum(1 for j in self._queue if j.priority != "user") >= self.max_prerun):
                raise QueueFull()
            self._queue.append(job)
            self._remember(job)
            self._lock.notify_all()
            return job

    def _remember(self, job: Job) -> None:
        self._jobs[job.id] = job
        if len(self._jobs) > self.keep:
            for jid in [j.id for j in sorted(self._jobs.values(), key=lambda x: x.queued_at) if j.status in ("done", "failed")][:len(self._jobs) - self.keep]:
                self._jobs.pop(jid, None)

    def cancel(self, job_id: str) -> str:
        """Drop a job that has not started (a deleted or overwritten strategy's pre-run). -> cancelled | running | finished | unknown."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return "unknown"
            if job.status == "queued" and job in self._queue:
                self._queue.remove(job)
                job.status, job.finished_at, job.error = "failed", time.time(), "cancelled"
                return "cancelled"
            return "running" if job.status == "running" else "finished"

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def view(self, job: Job) -> dict:
        with self._lock:
            ahead = self._ahead(job)
            now = time.time()
            return {"id": job.id, "status": job.status, "ref": job.ref, "cached": job.cached, "ahead": ahead, "priority": job.priority,
                    "started_at": None if job.started_at is None else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(job.started_at)),
                    "queued_s": round((job.started_at or now) - job.queued_at, 1),
                    "run_s": None if job.started_at is None else round((job.finished_at or now) - job.started_at, 1),
                    "error": job.error, "summary": job.summary, "from": job.d_from, "to": job.d_to,
                    "spec_hash": job.hash, "spec": job.spec, "eta_s": self._eta(job)}

    def _ahead(self, job: Job) -> int | None:
        """Jobs that will run before this one: 0 while it runs, None once it is over."""
        if job.status == "running":
            return 0
        if job.status != "queued":
            return None
        return sum(1 for j in self._queue if j.order < job.order) + (1 if self._current else 0)

    def _eta(self, job: Job) -> float | None:
        if job.status in ("done", "failed") or not self._recent:
            return None
        typical = sorted(self._recent)[len(self._recent) // 2]
        return round(typical * ((self._ahead(job) or 0) + 1), 0)

    def stats(self) -> dict:
        with self._lock:
            rec = sorted(self._recent)
            return {"queued": len(self._queue), "running": self._current.id if self._current else None, "known_jobs": len(self._jobs),
                    "recent_run_s": {"n": len(rec), "median": rec[len(rec) // 2] if rec else None, "max": rec[-1] if rec else None}}

    # ---- the one worker thread ----
    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._queue and not self._stop:
                    self._lock.wait()
                if self._stop:
                    return
                job = min(self._queue, key=lambda j: j.order)
                self._queue.remove(job)
                job.status, job.started_at = "running", time.time()
                self._current = job
            try:
                out = self._run(job.spec, job.d_from, job.d_to, self.timeout_s)
            except BaseException as e:  # noqa: BLE001  (a bug must fail the job, not the queue)
                log.exception("job %s crashed", job.id)
                out = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300], "seconds": 0.0}
            if out.get("ok"):
                try:
                    self.cache.put(job.hash, job.d_from, job.d_to, out["core"], out.get("seconds", 0.0))
                    summary = summary_of(out["core"], bool(job.builtin))
                except Exception as e:  # noqa: BLE001
                    log.exception("could not store the result of %s", job.id)
                    out, summary = {"ok": False, "error": f"could not store the result: {e}"[:300], "seconds": 0.0}, None
            with self._lock:
                job.finished_at = time.time()
                job.seconds = out.get("seconds")
                if out.get("ok"):
                    job.status, job.summary = "done", summary
                    self._recent.append(float(out.get("seconds", 0.0)))
                else:
                    job.status, job.error = "failed", out.get("error", "failed")
                    log.warning("job %s failed: %s", job.id, job.error)
                self._current = None
                self._lock.notify_all()
