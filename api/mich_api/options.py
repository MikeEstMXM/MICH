"""Read-only access to the pre-run options results (written by api/scripts/run_options.py).

The manifest is the only authority on what exists. A request names a strategy and a period; both are checked against
the manifest's own lists, and the file served is the one the manifest lists for that pair, whose name was itself
checked against a strict pattern when the manifest was loaded. No part of a request ever reaches a path.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

from .errors import ApiError, bad

SCHEMA = 1
STRATEGY_RE = re.compile(r"^[A-Z0-9_]{1,48}$")
PERIOD_RE = re.compile(r"^[0-9]{4}(-[0-9]{4})?$")
FILE_RE = re.compile(r"^[A-Z0-9_]{1,48}__[0-9]{4}(-[0-9]{4})?\.json$")
MAX_MANIFEST = 1_000_000
MAX_RESULT = 20_000_000


def _unavailable() -> ApiError:
    return ApiError(503, "options_unavailable", "The options data is not available right now.", headers={"Retry-After": "30"})


class OptionsStore:
    def __init__(self, directory: Path | None):
        self.dir = Path(directory) if directory else None
        self._lock = threading.Lock()
        self._sig: tuple[int, int, int, int] | None = None
        self._meta: dict | None = None
        self._man: dict | None = None
        self._files: dict[tuple[str, str], dict] = {}

    # -- manifest ---------------------------------------------------------------------------------------------------
    def _load(self) -> dict:
        """The validated manifest, re-read when the file changes (the script reruns without an API restart)."""
        if self.dir is None:
            raise _unavailable()
        path = self.dir / "manifest.json"
        try:
            st = path.stat()
        except OSError:
            raise _unavailable() from None
        sig = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
        with self._lock:
            if sig == self._sig and self._man is not None:
                return self._man
            try:
                if st.st_size > MAX_MANIFEST:
                    raise ValueError("manifest too large")
                man = json.loads(path.read_bytes())
                files = self._index(man)
                meta = self._meta_of(man)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                raise _unavailable() from None
            self._sig, self._man, self._files, self._meta = sig, man, files, meta
            return man

    @staticmethod
    def _index(man: dict) -> dict[tuple[str, str], dict]:
        if man.get("schema") != SCHEMA:
            raise ValueError("schema")
        strategies = {s["key"] for s in man["strategies"]}
        periods = {p["id"] for p in man["periods"]}
        if not all(STRATEGY_RE.fullmatch(k) for k in strategies) or not all(PERIOD_RE.fullmatch(p) for p in periods):
            raise ValueError("bad key")
        files: dict[tuple[str, str], dict] = {}
        for r in man["results"]:
            key = (r["strategy"], r["period"])
            if key[0] not in strategies or key[1] not in periods or key in files:
                raise ValueError("result not in the lists")
            if not FILE_RE.fullmatch(r["file"]) or r["file"] != f"{key[0]}__{key[1]}.json":
                raise ValueError("bad file name")
            if not isinstance(r["bytes"], int) or not 0 < r["bytes"] <= MAX_RESULT or not re.fullmatch(r"[0-9a-f]{64}", r["sha256"]):
                raise ValueError("bad size or hash")
            files[key] = r
        if not files:
            raise ValueError("no results")
        summary = man["summary"]
        if not isinstance(summary, dict) or set(summary) != periods:
            raise ValueError("summary does not match the periods")
        return files

    # -- what the API serves ----------------------------------------------------------------------------------------
    @staticmethod
    def _meta_of(man: dict) -> dict:
        """What /meta serves. Built (and so validated) when the manifest is loaded: a malformed one is 503, never a 500."""
        if not all(isinstance(s["label"], str) and isinstance(s["params"], list) for s in man["strategies"]):
            raise ValueError("strategy entries")
        if not isinstance(man["generated_at"], str) or not isinstance(man["citronix"]["commit"], str) or not isinstance(man["amount"], int):
            raise ValueError("header fields")
        return {
            "generated_at": man["generated_at"], "source_commit": man["citronix"]["commit"], "amount": man["amount"],
            "benchmark": man["benchmark"], "strategies": man["strategies"], "periods": man["periods"],
            "summary": man["summary"],  # {period: {strategy | benchmark key: {cagr, max_dd}}}, for the picker
            "results": [{"strategy": r["strategy"], "period": r["period"]} for r in man["results"]],
        }

    def meta(self) -> dict:
        self._load()
        return self._meta  # type: ignore[return-value]  (set by _load)

    def result(self, strategy: str | None, period: str | None) -> bytes:
        """The stored JSON of one result, byte for byte. 422 for a malformed or unknown name, 503 if the file is not
        the one the manifest describes (a run is rewriting the directory)."""
        if strategy is None or not STRATEGY_RE.fullmatch(strategy):
            raise bad("invalid_strategy", "strategy must be one of the listed strategies", "strategy")
        if period is None or not PERIOD_RE.fullmatch(period):
            raise bad("invalid_period", "period must be one of the listed periods", "period")
        self._load()
        entry = self._files.get((strategy, period))
        if entry is None:
            if strategy not in {k[0] for k in self._files}:
                raise bad("invalid_strategy", "strategy must be one of the listed strategies", "strategy")
            raise bad("invalid_period", "period must be one of the listed periods", "period")
        path = self.dir / entry["file"]  # type: ignore[operator]  (self.dir is set: _load succeeded)
        try:
            if path.is_symlink() or path.parent.resolve() != self.dir.resolve():  # type: ignore[union-attr]
                raise OSError("not a plain file in the results directory")
            data = path.read_bytes()
        except OSError:
            raise _unavailable() from None
        if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise _unavailable()
        return data
