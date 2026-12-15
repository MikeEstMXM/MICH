"""Results cache on disk, keyed by (citronix commit, code version, spec hash, from, to).

`code_version` is a hash of the files that decide what a result looks like (the compiler, the runner, the symbol plumbing and dividends,
the spec rules, the built-in strategy list, the result shape and MICH's metrics): editing any of them makes old results unreachable instead of serving stale ones. Entries are written whole
(temp file + rename) and read back checked; a damaged entry is a miss.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

HASH_RE = re.compile(r"^[0-9a-f]{64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def code_version() -> str:
    here = Path(__file__).resolve().parent
    import mich_composer
    import mich_engine
    comp = Path(mich_composer.__file__).resolve().parent
    eng = Path(mich_engine.__file__).resolve().parent
    h = hashlib.sha256()
    for p in (here / "compiler.py", here / "runner.py", here / "underlying.py", here / "symbols.py", comp / "spec.py", comp / "shape.py", comp / "builtins.py", eng / "metrics.py",
              *sorted((here / "data" / "dividends").glob("*.csv"))):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


class Cache:
    def __init__(self, root: Path, commit: str, version: str) -> None:
        self.root = Path(root)
        self.commit, self.version = commit, version
        self.dir = self.root / f"{commit[:12]}-{version}"

    def _path(self, spec_hash: str, d_from: str, d_to: str) -> Path:
        if not (HASH_RE.match(spec_hash) and DATE_RE.match(d_from) and DATE_RE.match(d_to)):
            raise ValueError("bad cache key")
        return self.dir / f"{spec_hash[:32]}__{d_from}__{d_to}.json"

    def get(self, spec_hash: str, d_from: str, d_to: str) -> dict | None:
        try:
            p = self._path(spec_hash, d_from, d_to)
            data = json.loads(p.read_bytes())
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("spec_hash") != spec_hash or data.get("from") != d_from or data.get("to") != d_to \
                or data.get("citronix") != self.commit or data.get("code_version") != self.version or "core" not in data:
            return None
        return data

    def put(self, spec_hash: str, d_from: str, d_to: str, core: dict, seconds: float) -> dict:
        p = self._path(spec_hash, d_from, d_to)
        self.dir.mkdir(parents=True, exist_ok=True)
        payload = {"spec_hash": spec_hash, "from": d_from, "to": d_to, "citronix": self.commit, "code_version": self.version,
                   "run_seconds": round(seconds, 2), "created_at": int(time.time()), "core": core}
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".tmp-", suffix=".part")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(payload, f, separators=(",", ":"), allow_nan=False)
            os.chmod(tmp, 0o644)
            os.replace(tmp, p)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return payload
