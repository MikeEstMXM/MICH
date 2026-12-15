"""python -m mich_worker serve"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path

from .cache import Cache, code_version
from .jobs import Jobs
from .runner import RunnerHandle
from .server import make_server

log = logging.getLogger("mich.worker")


def citronix_commit() -> str:
    """Which citronix this is: $MICH_CITRONIX_COMMIT, else the COMMIT file build.sh writes next to the package, else git."""
    if os.environ.get("MICH_CITRONIX_COMMIT"):
        return os.environ["MICH_CITRONIX_COMMIT"].strip()
    spec = find_spec("options_backtester")
    if spec is None or not spec.submodule_search_locations:
        return "unknown"
    root = Path(list(spec.submodule_search_locations)[0]).parent
    f = root / "COMMIT"
    if f.is_file():
        return f.read_text().strip()
    try:
        return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(argv: list[str]) -> int:
    logging.basicConfig(level=os.environ.get("MICH_WORKER_LOG", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if argv[:1] != ["serve"]:
        print("usage: python -m mich_worker serve", file=sys.stderr)
        return 2
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(var, "1")
    commit, version = citronix_commit(), code_version()
    cache = Cache(Path(os.environ.get("MICH_WORKER_CACHE", "/cache")), commit, version)
    runner = RunnerHandle(env={k: v for k, v in os.environ.items() if k.startswith(("OMP_", "OPENBLAS_", "MKL_", "CITRONIX_", "MICH_OPTIONS_"))})
    timeout = float(os.environ.get("MICH_WORKER_JOB_TIMEOUT_S", "240"))
    jobs = Jobs(cache, runner.run, timeout_s=timeout, max_queue=int(os.environ.get("MICH_WORKER_MAX_QUEUE", "30")),
                bounds=runner.bounds)
    started = time.time()
    log.info("citronix %s, code %s, cache %s, timeout %ss: starting the runner", commit[:12], version, cache.dir, int(timeout))
    runner.start()
    if runner.error:
        log.error("runner: %s (it is retried with the next job)", runner.error)

    def health() -> dict:
        return {"status": "ok" if runner.alive() else "degraded", "citronix": commit, "code_version": version,
                "runner": {"alive": runner.alive(), "error": runner.error, **runner.info, "symbols": runner.symbols}, "uptime_s": round(time.time() - started),
                "timeout_s": timeout, **jobs.stats()}

    jobs.start()
    srv = make_server(os.environ.get("MICH_WORKER_HOST", "0.0.0.0"), int(os.environ.get("MICH_WORKER_PORT", "8080")), jobs, health)
    log.info("listening on %s:%s", *srv.server_address[:2])
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        jobs.close()
        runner.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
