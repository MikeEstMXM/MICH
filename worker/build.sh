#!/usr/bin/env bash
# Vendors citronix at the pinned commit into worker/vendor/citronix (what the image copies), then builds the image.
#   worker/build.sh            vendor + docker build  (tag mich-options-worker:local)
#   worker/build.sh --vendor   vendor only (tests and local runs use worker/vendor/citronix)
# The pin is worker/CITRONIX_COMMIT. citronix is read, never written; `git archive` takes exactly that commit, so the image does not
# depend on what the citronix checkout currently has checked out. The options data (fixtures/) is NOT in the image: it is mounted
# read-only at run time (1.1 GB, and it must be the very files the pre-run used).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CITRONIX="${CITRONIX_REPO:-$HOME/code/MikeEstMXM/citronix-f1}"
PIN="$(tr -d '[:space:]' < "$HERE/CITRONIX_COMMIT")"
git -C "$CITRONIX" cat-file -e "$PIN^{commit}" || { echo "citronix has no commit $PIN" >&2; exit 1; }
rm -rf "$HERE/vendor/citronix"; mkdir -p "$HERE/vendor/citronix"
git -C "$CITRONIX" archive "$PIN" options_backtester pyproject.toml | tar -x -C "$HERE/vendor/citronix"
rm -rf "$HERE/vendor/citronix/options_backtester/tests" "$HERE/vendor/citronix/options_backtester/fixtures"
echo "$PIN" > "$HERE/vendor/citronix/COMMIT"
echo "vendored citronix $PIN"
[ "${1:-}" = "--vendor" ] && exit 0
docker build -f "$HERE/Dockerfile" -t mich-options-worker:local "$HERE/.."
