#!/usr/bin/env bash
# Resolve and ensure the working-tree directory the fleet uses for one PR's
# short-lived artifacts: briefs, review packages, handoff files. Print its
# absolute path. Adapted from superpowers sdd-workspace.
#
# One directory per PR (<AOS_DIR>/pr-<N>/), plus <AOS_DIR>/fleet/ for the coordinator,
# so no PR's artifacts can shadow another's. Lives in the working tree, not
# .git/ (agent writes to .git/ are denied) — a self-ignoring .gitignore keeps
# it out of status and commits without touching any tracked file.
#
# Single source of truth for the workspace location: pr-brief and
# review-package resolve through this, so they cannot drift apart.
#
# Usage: aos-workspace.sh <pr-number|fleet>
set -euo pipefail

[ $# -eq 1 ] || { echo "usage: aos-workspace.sh <pr-number|fleet>" >&2; exit 2; }

case "$1" in
  fleet) slug="fleet" ;;
  ''|*[!0-9]*) echo "not a PR number: $1" >&2; exit 2 ;;
  *) slug="pr-$1" ;;
esac

# Keep handoffs under the primary checkout so removing a linked worktree
# preserves them (#1207). aos_dir also resolves separate Git directories.
. "$(dirname "${BASH_SOURCE[0]}")/lib/aos-env.sh"
base=$(aos_dir .)
dir="$base/$slug"
mkdir -p "$dir"
printf '*\n' > "$base/.gitignore"
cd "$dir" && pwd
