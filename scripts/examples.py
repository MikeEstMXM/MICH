#!/usr/bin/env python3
"""Rewrite the shared API examples (api-examples/) from what the API answers now, and show what changed. Use it through `just examples`.

The API's own test (`api/tests/api/test_examples.py`) builds every answer from fixed synthetic inputs and fails when one differs from its file.
This is the other half: when the difference is meant, this brings the files up to date, and the diff below is what the page has to follow.
Review it, then commit the examples with the change. Standard library only.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOW = 160   # lines of diff to print; the rest is one `git diff api-examples` away


def main() -> int:
    run = subprocess.run(["uv", "run", "--frozen", "--offline", "python", "-W", "ignore", "-m", "tests.examples_regen", *sys.argv[1:]], cwd=ROOT / "api")
    if run.returncode:
        return run.returncode
    status = subprocess.run(["git", "status", "--short", "--", "api-examples"], cwd=ROOT, capture_output=True, text=True).stdout
    if not status.strip():
        print("api-examples/ is already what the API answers: nothing to review.")
        return 0
    print("\nChanged in api-examples/ (git status):\n" + status)
    diff = subprocess.run(["git", "--no-pager", "diff", "--no-color", "-U1", "--", "api-examples"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    print("\n".join(diff[:SHOW]))
    if len(diff) > SHOW:
        print(f"... {len(diff) - SHOW} more lines: git diff api-examples")
    print("\nIf this is what you meant, the web types and pages must follow (web/CLAUDE.md, 'Adding a private feature'), then commit the examples with the change.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
