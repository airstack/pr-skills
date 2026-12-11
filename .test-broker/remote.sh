#!/usr/bin/env bash
# pr-skills' remote script: it runs ONE shard of this repo's tests on a remote box (an ssh host such as devops2).
# .test-broker.json names it ("remote.remoteScript"). It follows test-broker's example remote.sh and its contract
# ("The remote script contract" in test-broker's DEVELOPMENT.md; docs/getting-started.md, "A remote.sh that works"):
#
#   remote.sh <sha> <mode> [args...]
#   mode: pytest <path>...   the CI pytest command (.github/workflows/ci.yml) on these test dirs or files, with
#                            -n CIB_CPUS workers (else -n auto)
#         setup              the checkout only
#   env:  CIB_REPO CIB_SHA CIB_SLOT CIB_BUNDLE CIB_BASE CIB_DIRTY CIB_CPUS CIB_MEM_MB (test-broker sets them)
#
# The box brings git and uv (with Python 3.13, or uv may fetch it). uv's cache stays in the login's home, warm
# across runs; only TMPDIR goes to RAM.
#
# Exit codes: pytest's own (0: passed). These mean "the box failed, not the code", and .test-broker.json lists them
# in remote.infraExitCodes, so test-broker runs the shard on another box:
#   89 no uv or no git    90 no clone or worktree    91 the bundle does not fetch
#   92 the checkout fails 96 not enough free disk
# A test exit of 97, 98 or 255 (test-broker's own codes) or of an infra code above exits 1 instead.
# Exit 2: a bad mode or a path that is not in the checkout (a config fault in the branch, not the box's).
# Lines `=== [<n>s] <step>` give the time of each step (test-broker reads them for its run report).
set -uo pipefail
SHA=${1:?usage: remote.sh <sha> <mode> [args...]}
MODE=${2:-pytest}
shift 2 || shift $#
: "${CIB_REPO:?CIB_REPO (owner/name) must be set}"
SLOT=${CIB_SLOT:-0}
NAME=${CIB_REPO/\//__}
CIB=$HOME/cib
CLONE=$CIB/repos/$NAME
WT=$CIB/$SLOT/$NAME
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
MIN_FREE_GB=${CIB_MIN_FREE_GB:-5}
INFRA_CODES=" 89 90 91 92 96 "
T0=$(date +%s)
phase() { echo "=== [$(($(date +%s) - T0))s] $*"; }

mkdir -p "$CIB/repos" "$CIB/$SLOT"
echo "$NAME" > "$CIB/$SLOT/current"

# --- disk: the checkout is small, but uv's cache and the tests' temp repos need room. The box is shared with other
# repos: below MIN_FREE_GB, remove the least recently used OTHER repos (not one a slot runs now), then prune uv's cache
# (test-broker's contract and its example remote.sh)
free_gb() { df -Pk "$HOME" | awk 'NR == 2 { print int($4 / 1048576) }'; }
repo_busy() {
  local d pg
  for d in "$CIB"/[0-9]*; do
    [ "$d" = "$CIB/$SLOT" ] && continue
    [ "$(cat "$d/current" 2>/dev/null)" = "$1" ] || continue
    pg=$(cat "$d/run.pid" 2>/dev/null)
    [ -n "$pg" ] && kill -0 -- -"$pg" 2>/dev/null && return 0
  done
  return 1
}
if [ "$(free_gb)" -lt "$MIN_FREE_GB" ]; then
  phase "disk: $(free_gb) GB free, below $MIN_FREE_GB GB: removing other repos"
  for r in $(for d in "$CIB/repos"/*/; do [ -d "$d" ] || continue; r=$(basename "$d"); echo "$(stat -c %Y "$CIB/repos/$r.used" 2>/dev/null || echo 0) $r"; done | sort -n | awk '{ print $2 }'); do
    [ "$r" = "$NAME" ] && continue
    repo_busy "$r" && continue
    echo "remove $r"
    rm -rf "$CIB"/[0-9]*/"$r" "${CIB:?}/repos/$r" "$CIB/repos/$r.used"
    [ "$(free_gb)" -ge "$MIN_FREE_GB" ] && break
  done
  [ "$(free_gb)" -ge "$MIN_FREE_GB" ] || uv cache prune >/dev/null 2>&1
  [ "$(free_gb)" -ge "$MIN_FREE_GB" ] || { echo "not enough disk: $(free_gb) GB free, $MIN_FREE_GB GB needed"; exit 96; }
fi

# --- tools: git and uv; the box brings them (on the login shell's PATH)
command -v git >/dev/null || { echo "git must be on the PATH"; exit 89; }
command -v uv >/dev/null || { echo "uv must be on the PATH (PATH: $PATH)"; exit 89; }

# --- the code: one clone per repo, one git worktree per slot; the run's bundle into a ref of this slot
phase "checkout ${SHA:0:12}$([ "${CIB_DIRTY:-0}" = 1 ] && echo ' (uncommitted changes)')"
exec 8>"$CIB/repos/$NAME.lock"
flock 8 # the clone and its worktree list are shared by the slots: change them one slot at a time
[ -d "$CLONE/.git" ] || { echo "no clone at $CLONE (the seed did not arrive)"; exit 90; }
touch "$CIB/repos/$NAME.used"
if [ ! -e "$WT/.git" ]; then
  rm -rf "$WT"
  git -C "$CLONE" worktree prune
  git -C "$CLONE" worktree add --quiet --detach --no-checkout "$WT" || { echo "cannot add a worktree at $WT"; exit 90; }
fi
if [ -n "${CIB_BUNDLE:-}" ]; then
  git -C "$CLONE" fetch --quiet "$CIB_BUNDLE" "+refs/cib/snap:refs/cib/slot-$SLOT" || { echo "cannot fetch the bundle"; exit 91; }
fi
git -C "$CLONE" cat-file -e "$SHA^{commit}" 2>/dev/null || { echo "$SHA is not in the clone"; exit 91; }
flock -u 8
exec 8>&-
cd "$WT" || exit 90
git checkout --quiet --force --detach "$SHA" || exit 92
# drop what an earlier run left: tracked edits and untracked files (nothing here is ignored that a run needs)
git reset --quiet --hard
git clean -fdxq
echo "HEAD: $(git log --oneline -1)"
# every tracked file must be the commit's: git trusts its cached file times and can keep an earlier run's file
bash "$HERE/cib-wrap.sh" --verify-tree "$WT" "$SHA" || exit 98

# --- scratch per slot: temp files in RAM (the wrapper clears this dir when it kills the slot)
export TMPDIR="${CIB_SHM_DIR:-/dev/shm}/cib-$NAME-$SLOT"
rm -rf "$TMPDIR" && mkdir -p "$TMPDIR"
# the CPUs this shard may use (TEST_BROKER_CPUS is not set on a box)
CPUS=${CIB_CPUS:-auto}
[[ "$CPUS" =~ ^[1-9][0-9]*$ ]] || CPUS=auto
# none of the broker's variables for THIS run may reach the tests; CIB_RUN stays: the wrapper kills every process
# that carries it when the shard is killed
cib_run=${CIB_RUN:-}
unset "${!CIB_@}" GITHUB_TOKEN TEST_BROKER_CPUS TEST_BROKER_LEASE TEST_BROKER_RESULT_FILE
[ -n "$cib_run" ] && export CIB_RUN="$cib_run"
export CI=1 FORCE_COLOR=0 NO_COLOR=1

# --- the tests
case "$MODE" in
  setup) RC=0 ;;
  pytest)
    [ $# -ge 1 ] || { echo "pytest: no test path given"; exit 2; }
    for p in "$@"; do [ -e "$p" ] || { echo "pytest: $p is not in the checkout"; exit 2; }; done
    phase "pytest -n $CPUS ($*)"
    uv run --no-project --python 3.13 --with pytest --with pytest-xdist \
      python -m pytest -q -n "$CPUS" -p no:cacheprovider -m "not consumer" "$@"
    RC=$?
    ;;
  *) echo "unknown mode: $MODE"; exit 2 ;;
esac
# 97, 98 and 255 are test-broker's own, and the infra codes say "the box failed": a test exit must not pass for one
case "$RC" in
  97 | 98 | 255) echo "the tests exited $RC, a code test-broker keeps for itself: exit 1 instead"; RC=1 ;;
  *) [[ "$INFRA_CODES" == *" $RC "* ]] && { echo "the tests exited $RC, an infra code of this script: exit 1 instead"; RC=1; } ;;
esac
phase "done: mode $MODE, exit $RC"
exit "$RC"
