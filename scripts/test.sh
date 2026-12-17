#!/usr/bin/env bash
# The shared broker admits local focused runs and schedules the full suite.
# CI and remote workers run the same unittest suites from the locked environment.
set -uo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SELF=$ROOT/scripts/test.sh
usage() {
  echo "usage: scripts/test.sh test | test-file <path>... [unittest args]" >&2
  exit 2
}

direct() {
  local suite=${1:-}
  shift || true
  unset TEST_BROKER_CPUS TEST_BROKER_LEASE TEST_BROKER_RESULT_FILE
  cd "$ROOT" || exit 2
  if [[ ! -x .venv/bin/python ]]; then
    uv sync --locked --python 3.14 || exit 2
  fi
  case "$suite" in
    test) exec .venv/bin/python -W error -m unittest discover -s tests -t . -q ;;
    test-file) exec .venv/bin/python -W error -m unittest -q "$@" ;;
    *) usage ;;
  esac
}

[ "${1:-}" = --direct ] && { shift; direct "$@"; }
SUITE=${1:-}
case "$SUITE" in
  test) [ $# -eq 1 ] || { echo "scripts/test.sh: test takes no args (some files: scripts/test.sh test-file <path>...)" >&2; exit 2; } ;;
  test-file)
    # at least one path: a bare unittest invocation would run the entire suite
    paths=0; for a in "${@:2}"; do [ -e "$ROOT/${a%%::*}" ] && paths=$((paths + 1)); done
    [ "$paths" -ge 1 ] || { echo "scripts/test.sh: test-file needs at least one test file or dir (from the repo root)" >&2; exit 2; } ;;
  *) usage ;;
esac
if [ -z "${CI:-}" ] && [ -z "${TEST_BROKER_OFF:-}" ] && command -v test-broker >/dev/null 2>&1; then
  cd "$ROOT" || exit 2
  exec test-broker run "$@" -- "$SELF" --direct "$@"
fi
direct "$@"
