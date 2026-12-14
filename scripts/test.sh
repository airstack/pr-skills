#!/usr/bin/env bash
# Run this repo's tests through test-broker (.test-broker.json): it admits a run by the dev box's load.
#   scripts/test.sh test                       the full suite, as CI runs it
#   scripts/test.sh test-file <path>... [-k …]  one or more test files or dirs (pytest args may come too)
# It runs `test-broker run <suite> [args] -- scripts/test.sh --direct <suite> [args]` when test-broker is on the PATH
# and neither CI nor TEST_BROKER_OFF is set; else the direct command. The direct command is pytest with
# `-n $TEST_BROKER_CPUS` workers (test-broker sets it for a run here; else `-n auto`).
# Exit codes through test-broker: pytest's own; 75 busy (nothing ran: try again later); 76 advised against (nothing
# ran: read the advice). Never pass --here or set TEST_BROKER_OFF to get past a busy answer. docs/DEVELOPMENT.md, Tests.
set -uo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SELF=$ROOT/scripts/test.sh
usage() {
  echo "usage: scripts/test.sh test | test-file <path>... [pytest args]" >&2
  exit 2
}

direct() {
  local suite=${1:-}
  shift || true
  local n=${TEST_BROKER_CPUS:-auto}
  [[ "$n" =~ ^[1-9][0-9]*$ ]] || n=auto
  # the lease's variables are for this script only: they must not reach the tests or the scripts they drive
  unset TEST_BROKER_CPUS TEST_BROKER_LEASE TEST_BROKER_RESULT_FILE
  cd "$ROOT" || exit 2
  local pytest=(uv run --no-project --python 3.13 --with pytest --with pytest-xdist
    python -m pytest -q -n "$n" -p no:cacheprovider -m "not consumer")
  case "$suite" in
    test)
      skills=$(python3 scripts/layout.py skills) || exit 2
      migrations=$(python3 scripts/layout.py migrations) || exit 2
      exec "${pytest[@]}" "$skills"/pr-*/tests "$migrations"/*/tests benchmarks/tests ;;
    test-file) exec "${pytest[@]}" "$@" ;;
    *) usage ;;
  esac
}

[ "${1:-}" = --direct ] && { shift; direct "$@"; }
SUITE=${1:-}
case "$SUITE" in
  test) [ $# -eq 1 ] || { echo "scripts/test.sh: test takes no args (some files: scripts/test.sh test-file <path>...)" >&2; exit 2; } ;;
  test-file)
    # at least one path: pytest with no path collects from the repo root, the full suite as a light suite
    paths=0; for a in "${@:2}"; do [ -e "$ROOT/${a%%::*}" ] && paths=$((paths + 1)); done
    [ "$paths" -ge 1 ] || { echo "scripts/test.sh: test-file needs at least one test file or dir (from the repo root)" >&2; exit 2; } ;;
  *) usage ;;
esac
if [ -z "${CI:-}" ] && [ -z "${TEST_BROKER_OFF:-}" ] && command -v test-broker >/dev/null 2>&1; then
  cd "$ROOT" || exit 2
  exec test-broker run "$@" -- "$SELF" --direct "$@"
fi
direct "$@"
