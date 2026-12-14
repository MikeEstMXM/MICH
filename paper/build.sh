#!/usr/bin/env bash
# Vendors citronix at the pinned commit into paper/vendor/citronix (what the image copies), then builds the image.
#   paper/build.sh            vendor + docker build  (tag mich-paper-trader:local)
#   paper/build.sh --vendor   vendor only (tests and local runs use paper/vendor/citronix)
# The pin is paper/CITRONIX_COMMIT. citronix is read, never written; `git archive` takes exactly that commit, so the
# image does not depend on what the citronix checkout currently has checked out.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CITRONIX="${CITRONIX_REPO:-$HOME/code/MikeEstMXM/citronix-f1}"
PIN="$(tr -d '[:space:]' < "$HERE/CITRONIX_COMMIT")"
git -C "$CITRONIX" cat-file -e "$PIN^{commit}" || { echo "citronix has no commit $PIN" >&2; exit 1; }
rm -rf "$HERE/vendor/citronix"; mkdir -p "$HERE/vendor/citronix"
git -C "$CITRONIX" archive "$PIN" options_backtester pyproject.toml | tar -x -C "$HERE/vendor/citronix"
# the strategies never read these; keeping them out keeps the image small
rm -rf "$HERE/vendor/citronix/options_backtester/tests" "$HERE/vendor/citronix/options_backtester/fixtures"
echo "$PIN" > "$HERE/vendor/citronix/COMMIT"
echo "vendored citronix $PIN"
[ "${1:-}" = "--vendor" ] && exit 0
docker build -t mich-paper-trader:local "$HERE"
