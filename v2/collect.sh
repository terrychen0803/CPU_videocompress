#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
old=$(cat /proc/sys/kernel/perf_event_paranoid)
sudo -v
# Keep sudo credential alive in this shell only for per-cell transient service launch.
(while sleep 45; do sudo -n -v || exit; done) &
keeper=$!
cleanup() {
  kill "$keeper" 2>/dev/null || true
  sudo sysctl -w "kernel.perf_event_paranoid=$old" || echo "WARNING: manually restore perf_event_paranoid=$old" >&2
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
sudo sysctl -w kernel.perf_event_paranoid=0
export DEBUGINFOD_URLS=""
export NSYS_BIN="${NSYS_BIN:-$(command -v nsys)}"
python3 pilot.py run "$@"
