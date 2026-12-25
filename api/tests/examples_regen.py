"""Rewrites `api-examples/` from the real API answers: `just examples` (from the repo root) or `cd api && uv run python -m tests.examples_regen`.

    --check    write nothing; list the examples that differ from what the API answers now, exit 1 if any
    --prune    also delete example files nobody builds any more (not those in pending.txt); without it they are only listed

Without the worker (a tree with no `worker/`) the composer's run and saved-strategy examples are not rebuilt and are left as they are.
"""
from __future__ import annotations

import json
import logging
import sys

from . import examples_kit as kit


def main(argv: list[str]) -> int:
    check, prune = "--check" in argv, "--prune" in argv
    logging.disable(logging.WARNING)   # the worker logs the failures the examples make on purpose
    built = kit.build_all()
    changed, wrote = [], 0
    for name, ex in built.items():
        path = kit.EXAMPLES / f"{name}.json"
        text = kit.dumps(ex)
        if path.is_file() and kit.dumps(json.loads(path.read_text())) == text:   # the same comparison as the test (1 and 1.0 differ)
            if path.read_text() != text and not check:   # same content, other layout: rewrite quietly
                path.write_text(text)
            continue
        changed.append(name)
        if not check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            wrote += 1
    stale = sorted(kit.on_disk() - set(built) - kit.pending() - (set(kit.WORKER_EXAMPLES) if not kit.worker_kit.AVAILABLE else set()))
    for name in stale:   # an example nobody builds (a new one agreed first goes in pending.txt; an old one is deleted with --prune)
        if prune and not check:
            (kit.EXAMPLES / f"{name}.json").unlink()
            changed.append(f"{name} (deleted: no longer built)")
        else:
            changed.append(f"{name} (not built by the kit: add it to examples_kit.py or pending.txt, or delete it with --prune)")
    print(f"{len(built)} examples built; {'would change' if check else 'changed'}: {', '.join(changed) if changed else 'none'}")
    return 1 if (check and changed) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
