#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. ./scripts/space.sh
require_space "$HOME" "${TMPDIR:-/tmp}"
python=$(./scripts/python.sh)
exec "$python" -m benchmarks.contention "$@"
