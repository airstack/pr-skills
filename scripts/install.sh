#!/bin/sh
# Bootstrap from a release checkout. The payload comes from the tag.
set -eu
source_dir=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
consumer=$(git -C "${1:?usage: install.sh CONSUMER vTAG [--exact|--series]}" rev-parse --show-toplevel)
[ "$#" -le 3 ] || exit 2
tag=${2:?specify a release tag}
case "$tag" in v[0-9]*) ;; *) echo "Expected v* release tag" >&2; exit 1 ;; esac
git -C "$source_dir" check-ref-format "refs/tags/$tag"
git -C "$source_dir" rev-parse --verify "refs/tags/$tag^{commit}" >/dev/null
. "$source_dir/scripts/space.sh"
require_space "$consumer"
python=$("$source_dir/scripts/python.sh")
export PYTHONPATH="$source_dir"
exec "$python" -BP -m aos.host.setup "$consumer" "$tag" "$source_dir" "$python" "${3:-}"
