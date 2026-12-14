"""The worker's HTTP face (standard library only). Meant for a private network: the API container is its only caller.

    GET  /healthz                      -> status, citronix commit, runner state, queue stats
    POST /jobs   {spec, from, to, ref?, priority?: user|prerun} -> 202 {job: {...}}   (200 when the answer was already cached)
    GET  /jobs/<id>[?result=1]          -> {job: {...}, result?: core}
    GET  /results/<spec_hash>?from=&to= -> {result: core, run_seconds}        (404 if that run is not cached)

A `core` is a result without its header: {amount, range, series, stats}. The API adds strategy/benchmark/period and serves it.
"""
from __future__ import annotations

import json
import logging
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from mich_composer.spec import SpecError

from .jobs import Jobs, QueueFull

log = logging.getLogger("mich.worker")
MAX_BODY = 32 * 1024
JOB_RE = re.compile(r"^/jobs/([0-9a-f]{16})$")
RES_RE = re.compile(r"^/results/([0-9a-f]{64})$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def make_server(host: str, port: int, jobs: Jobs, health) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = "mich-options-worker"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):   # quiet: one line per request goes to the logger, not stderr
            log.debug("%s %s", self.address_string(), fmt % args)

        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _err(self, status: int, code: str, message: str, **extra) -> None:
            self._send(status, {"error": {"code": code, "message": message, **extra}})

        def do_GET(self) -> None:   # noqa: N802
            u = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(u.query).items()}
            if u.path == "/healthz":
                return self._send(200, health())
            m = JOB_RE.match(u.path)
            if m:
                job = jobs.get(m.group(1))
                if job is None:
                    return self._err(404, "unknown_job", "no such job (the worker may have restarted)")
                out = {"job": jobs.view(job)}
                if q.get("result") == "1" and job.status == "done":
                    hit = jobs.cache.get(job.hash, job.d_from, job.d_to)
                    if hit is None:
                        return self._err(404, "result_gone", "the result is no longer cached")
                    out["result"] = hit["core"]
                return self._send(200, out)
            m = RES_RE.match(u.path)
            if m:
                if not (DATE_RE.match(q.get("from", "")) and DATE_RE.match(q.get("to", ""))):
                    return self._err(422, "invalid_request", "from and to must be dates")
                hit = jobs.cache.get(m.group(1), q["from"], q["to"])
                if hit is None:
                    return self._err(404, "not_cached", "that run is not in the cache")
                return self._send(200, {"result": hit["core"], "run_seconds": hit.get("run_seconds")})
            self._err(404, "not_found", "not found")

        def do_POST(self) -> None:   # noqa: N802
            if urlparse(self.path).path != "/jobs":
                return self._err(404, "not_found", "not found")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 < n <= MAX_BODY:
                return self._err(413 if n > MAX_BODY else 411, "invalid_body", "a JSON body of up to 32 KB is required")
            try:
                body = json.loads(self.rfile.read(n))
                if not isinstance(body, dict) or set(body) - {"spec", "from", "to", "ref", "priority"}:
                    raise ValueError
            except ValueError:
                return self._err(422, "invalid_body", "the body must be {spec, from, to, ref?}")
            ref = body.get("ref")
            if ref is not None and not (isinstance(ref, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", ref)):
                return self._err(422, "invalid_body", "ref must be a short plain string")
            try:
                job = jobs.submit(body.get("spec"), body.get("from"), body.get("to"), ref, body.get("priority", "user"))
            except SpecError as e:
                return self._err(422, "invalid_spec", str(e), errors=e.errors)
            except ValueError as e:   # a bad priority (SpecError is a ValueError too, caught above)
                return self._err(422, "invalid_body", str(e))
            except QueueFull:
                return self._err(429, "queue_full", "the worker queue is full; try again in a few minutes")
            self._send(200 if job.cached else 202, {"job": jobs.view(job)})

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv
