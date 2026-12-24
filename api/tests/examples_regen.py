"""Rewrites `api-examples/` from the real API answers: `just examples` (from the repo root) or `cd api && uv run python -m tests.examples_regen`.

    --check    write nothing; list the examples that differ from what the API answers now, exit 1 if any

Without the worker (a tree with no `worker/`) the composer's run and saved-strategy examples are not rebuilt and are left as they are.
"""
from __future__ import annotations

import json
import logging
import sys

from . import examples_kit as kit


def main(argv: list[str]) -> int:
    check = "--check" in argv
    logging.disable(logging.WARNING)   # the worker logs the failures the examples make on purpose
    built = kit.build_all()
    changed, wrote = [], 0
    for name, ex in built.items():
        path = kit.EXAMPLES / f"{name}.json"
        text = kit.dumps(ex)
        if path.is_file() and json.loads(path.read_text()) == json.loads(text):
            if path.read_text() != text and not check:   # same content, other layout: rewrite quietly
                path.write_text(text)
            continue
        changed.append(name)
        if not check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            wrote += 1
    stale = sorted(kit.on_disk() - set(built) - (set(kit.WORKER_EXAMPLES) if not kit.worker_kit.AVAILABLE else set()))
    for name in stale:   # an example nobody builds any more
        changed.append(f"{name} (no longer built)")
        if not check:
            (kit.EXAMPLES / f"{name}.json").unlink()
    print(f"{len(built)} examples built; {'would change' if check else 'changed'}: {', '.join(changed) if changed else 'none'}")
    return 1 if (check and changed) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
