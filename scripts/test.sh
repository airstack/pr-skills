#!/bin/sh
# Run the offline tests with Python 3.15. On a shared host, test-broker admits the run.
#   scripts/test.sh                       the full suite
#   scripts/test.sh tests.test_read …     the named unittest modules, classes or tests
set -eu
cd "$(dirname "$0")/.."
direct=
[ "${1:-}" != --direct ] || { direct=1; shift; }
suite=test-file
case "${1:-test}" in
test)
    [ $# -le 1 ] || { echo "usage: scripts/test.sh [test | test-file] [NAME...]" >&2; exit 2; }
    suite=test
    set --
    ;;
test-file)
    shift
    [ $# -gt 0 ] || { echo "scripts/test.sh: name at least one test module" >&2; exit 2; }
    ;;
esac
if [ -z "$direct${CI:-}${TEST_BROKER_OFF:-}" ] && command -v test-broker >/dev/null 2>&1; then
    exec test-broker run "$suite" "$@" -- ./scripts/test.sh --direct "$suite" "$@"
fi
unset TEST_BROKER_CPUS TEST_BROKER_LEASE TEST_BROKER_RESULT_FILE
. ./scripts/space.sh
require_space "$HOME" "${TMPDIR:-/tmp}"
python=$(./scripts/python.sh)
exec "$python" -m unittest "${@:-discover}"
