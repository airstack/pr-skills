#!/usr/bin/env bash
# Land ONE signed-off PR: the pr-merger skill's per-PR loop as a script.
#
#   usage: pr-merge-land.sh <pr> [--notes-read] [--bring-forward] [--resume] [--settle-ok] [--gate <cmd>]... [--lane <x>]
#   env:   AOS_AGENT, AOS_SKILL   — the signature aos-tag.sh signs with
#
#   By default a signed-off PR that GitHub reports conflict-free merges AS IT
#   IS: no update-branch, no verify, no ci-signoff run (docs/agents/pr-merge.md,
#   "Merge economy"). --bring-forward takes the old path for a semantic
#   dependency the review owner named: merge the base in, verify, one CI run.
#   With AOS_MERGE_ASIS_CI=yes, as is also needs the review owner's CI run
#   green on the signoff head, and no file the base changed since that head's
#   merge base among the PR's files or AOS_MERGE_RISK_PATHS (step 1b). Either
#   one missing takes the bring-forward path on its own, and says why. A PR
#   whose every file matches AOS_MERGE_NOCI_PATHS needs no run at all.
#
#   exit 0  LANDED — the PR merged and the merge is confirmed on the forge
#   exit 1  STOP — a refusal, a red, a conflict, a collision: the batch stops
#           here and the merger reports; nothing after this PR lands
#   exit 2  INSTRUMENT — a read or a write failed, so there is NO answer;
#           the same distinction aos-status.sh draws, kept on purpose
#
# The last line is always `RESULT: LANDED|STOP|INSTRUMENT — <why>`, and every
# outcome is appended to the batch handoff before it is printed — every
# outcome, not every exit: a refusal of the INVOCATION is none, see
# `misinvoked` below.
#
# WHAT IS A SCRIPT AND WHAT IS NOT. Every step below is a read of the forge or
# a write to it whose answer decides the next step, and none of them takes
# judgment — so they were prose in the skill only because nobody had written
# the script. ONE thing here is judgment and stays with the merger: the
# `NOTES:` row of aos-status.sh names untagged comments posted since the
# signoff, prose no predicate reads. The script STOPs on a non-empty row and
# says so; the merger reads them and re-runs with `--notes-read` if none is
# an objection, or posts `action=reopen` if one is. The flag is the merger
# saying "I read them".
#
# RE-ENTRY, AND WHY IT NEEDS A FLAG. Every INSTRUMENT exit after step 2 leaves
# a PR whose head is the bring-forward merge this script made, and aos-status
# refuses that head as `pushed since signoff` — so a plain re-run stops at
# step 1 forever and the PR can never be landed by this script again. `--resume`
# is the re-entry: it does NOT skip the predicate, it EARNS it. The shape is
# proven on the forge first (step 3, walked back to the signoff head), and only
# then is aos-status asked again with `--exempt-head <signoff head>`, which
# moves the head test and nothing else — open findings, a standing hold, any
# tagged act since the signoff all still refuse, and they are arms the original
# refusal short-circuited past. A `--resume` on a PR that took a REAL push
# fails the shape proof and STOPs; the flag cannot launder one.
#
# EVERY PARSE OF AN AOS-STATUS ROW FAILS CLOSED. This script's whole job is
# routing another instrument's answers, so the answers it cannot place are the
# hazard, and they fail in two opposite directions that are both real:
#
#   - an answer read as PERMISSION. A `READY:` value nobody enumerated fell out
#     of a `case` with no default and the PR MERGED. So exactly ONE function
#     places the READY row (`classify_ready`), it INSTRUMENTs on anything it
#     cannot place, and no caller enumerates the row's values again.
#   - a REFUSAL read as a broken instrument. `SIGNOFF: ... head=-` (no signoff
#     tag) and `head=none` (a tag with no `head=`) are what aos-status prints
#     for a PR nobody signed off; demanding that sha before the READY row was
#     read turned each into exit 2, and exit 2 says THERE IS NO ANSWER — which
#     forbids the reopen and reads an unreviewed PR as a broken bench. So a row
#     is demanded by the step that CONSUMES it (`need_signoff_head`), never by
#     the read.
#
# The same two directions govern every other row: an ABSENT row is a broken
# read (`NOTES:`, `HEAD:`, `ci=` — all INSTRUMENT), a PRESENT row that says no
# is the refusal it says (STOP), and nothing falls through to the next step.
#
# TWO PATHS. The default is AS IS: steps 0 and 1, then 2a (GitHub's own
# conflict read), then 4b and 6-7 on the signoff head. Main is gated after a
# wave of merges, not per PR, so steps 2-5 below are skipped. `--bring-forward`
# runs every step below; it is for a PR the review owner names as needing a
# just-merged change (a semantic dependency), and `--resume` implies it,
# since only a bring-forward leaves a head to resume from.
#
#  2a. AS IS only. `gh pr view --json mergeable` must read MERGEABLE.
#      UNKNOWN is GitHub still computing: polled for PR_MERGE_MERGEABLE_WAIT
#      seconds, then INSTRUMENT. CONFLICTING takes the same conflict route as
#      a refused update-branch in step 2: the scope replay names the paths,
#      then a reopen and STOP. Anything else is INSTRUMENT. The merge in step
#      6 is pinned to the signoff head, so a base that moves after this read
#      and conflicts makes GitHub refuse the merge, and step 7 STOPs on it.
#      THE GENERATED-FILE EXCEPTION (pr-merge.md, its generated-file rule): a PR that changes
#      a path `is_generated_path` names (AOS_GENERATED_PATHS in .aos-pr-skills.env;
#      a rename's old path counts) merges only when its head
#      already contains the tip of its base (compare base...head reads
#      `ahead` or `identical`, i.e. the base is an ancestor of the head).
#      Otherwise STOP with no reopen: the implementer merges the base,
#      regenerates and runs the checks that rule names, the review owner signs
#      the new head, and the next run merges it. THE BRING-FORWARD ROUTE RUNS
#      THE SAME GUARD before step 2 (#34): update-branch is a text merge, and
#      a clean text merge leaves a generated file stale. A head that holds the
#      base tip makes update-branch a no-op; a base that moves between the
#      guard and update-branch makes a push, and that STOPs after step 2.
#      A file list cut at 3000 may hide a generated path: the guard then
#      passes only a head that holds the base tip, else INSTRUMENT.
#
# THE STEPS, and the reason each is shaped the way it is:
#
#   T. With `--lane <x>` only: `board.py merge-turn take --lane <x> --renew
#      --prs <pr>`, before every other step, so before any write. Decided by
#      its exit code, never its text: 0 goes on; 1 (`lost`, `busy`, `queued`)
#      STOPs with nothing merged; anything else is INSTRUMENT. The RESULT line
#      names the turn line. No `--lane`: `board.py merge-turn show`, a read
#      with no take. A turn line that reads `free` or `free=yes` (turn_free:
#      stale, the grace after its last land, a pass never taken) goes on; a
#      held turn with `free=no` STOPs with nothing merged, and so does any
#      `MERGE-QUEUE|<n>` line (`show` never passes a free turn to the queue's
#      head, so a lane that waits comes first); anything else is
#      INSTRUMENT. A by-hand `gh pr merge` skips this check (pr-merger).
#   0. Under T3, `t3-thread.py guard`, unless --settle-ok says this merge may
#      settle the thread that runs the batch. A stop prints the T3| lines to
#      run before the next try. It comes first, so a stop costs no
#      bring-forward and no CI run.
#   1. aos-status.sh must answer `READY: yes`. `READY: no <why>` is a refusal,
#      not a match on the label; exit 2 is a broken read. Runs BEFORE the
#      bring-forward on purpose: on the pre-update head the signoff head IS
#      the head, so the predicate can answer; after the update it refuses the
#      merged shape by design and step 3 checks that shape instead.
#   2. Bring-forward on the forge: `gh pr update-branch`. gh never prints the
#      new sha — it prints `updated` or `already up-to-date` and nothing else
#      — so the head is read before and after and REQUIRED to have moved on
#      `updated` and to have stayed on `already up-to-date`. A head that has
#      not moved yet after `updated` is an early read, polled, not the no-op
#      arm; taking the no-op arm on it is how step 4 later stops a healthy
#      batch as a collision. Non-zero exits are two things: text NAMING a
#      merge conflict, in either of the two spellings gh can emit and in any
#      case, is a refusal, and the author's to resolve. gh names no files,
#      so `resolution-verify.sh --scope` replays the merge and names them for
#      the reopen (STOP). A scope read that fails or answers something else
#      is INSTRUMENT: a reopen nulls a standing signoff, and an answer nobody
#      can place is never the reason to. ANYTHING else from gh (5xx,
#      auth, a proxy hold, a push that raced the update) is retried once and
#      then INSTRUMENT, never a reopen.
#   3. The signoff exemption's shape, checked here because aos-status.sh
#      refuses it: the new head IS the signoff head (no-op), or a chain of
#      merges whose FIRST parents walk back to the signoff head and whose
#      second parents are each on BASE (below). One hop is the ordinary run;
#      a second is a `--resume` whose BASE moved again under it. Any other
#      shape is a push since signoff and STOPs.
#   4. The verify (`$AOS_VERIFY_CMD <pr> <head>`): `RESULT: FAILED` STOPs. After step 2 the
#      ancestry row must read `<the PR's own base> is an ancestor of head`
#      (the verify reads that base off the forge itself, not BASE below);
#      EITHER `moved under head` row — the FAIL overlap row or the OK
#      disjoint row that rides inside `RESULT: OK` at exit 0 — means it
#      moved again after the update, outside this batch: a collision, STOP.
#      The exit alone cannot see the second, which is why the rows are read.
#   4b. Each `--gate <cmd>` runs through pre-merge-gates.sh on that same head,
#      in a worktree of its own, before the label: an owner's gate
#      (docs/agents/testing.md, "Full suite and merge gates"). A red STOPs with no reopen — the
#      merger reads the gate's output and decides — and a head that cannot
#      be checked out is INSTRUMENT.
#   5. The `ci-signoff` label starts the PR's ONE CI run on the head that
#      merges. Every check must conclude SUCCESS with jobs on that exact head
#      (aos-status.sh reads all three; a zero-job success is not a run). Red:
#      label off, reopen, STOP — UNLESS NO SUITE RAN. A job whose failed step
#      is a setup step (a runtime download that 500'd) returned no verdict
#      on the code, so there is nothing to reopen against; the failed job is
#      re-run once (`gh run rerun --failed`) and the wait goes on. The
#      failed step names come from the run's jobs. A step whose name starts
#      with `Run ` ran a suite and its red is a verdict — EXCEPT the shape
#      `Run <owner>/<action>@<ref>`, which is how the forge displays a
#      `uses:` step given no `name:` (the checkout, the uv install): a
#      download, not a suite. Any red whose step cannot be read, and a
#      second red after the re-run, are verdicts. NEVER APPEARING is a
#      third case: no run PR_MERGE_LABEL_EVENT_WAIT seconds (default 900)
#      after labeling means the `labeled` event was dropped; the label is
#      re-fired once, and a still-empty read that long after is INSTRUMENT.
#      THE WAIT IS LONG AND THE LABEL STAYS ON (#28). When the forge's
#      Actions queue runs minutes behind, a re-fire removes the label, the
#      delayed run's jobs check it and skip, and the re-fired run is the one
#      that arrives late. A run on the head created since the label went on
#      and not yet completed is the event arriving: the wait goes on with no
#      re-fire, and CI_TIMEOUT counts from there.
#      THE LABEL WAITS FOR THE PUSH'S OWN RUN, when step 2 moved the head. The
#      bring-forward fires a `pull_request` event whose payload is snapshotted
#      BEFORE the label exists, so its jobs skip; label first and that run
#      arrives second, and being the newer member of the workflow's
#      `test-<ref>` concurrency group it cancels the labeled run that would
#      have tested the head. Net: two runs on the head, no job executed, and
#      the checks report a cancellation. Waiting until a run EXISTS on the new
#      head puts the labeled run second, where canceling its predecessor is
#      what is wanted. The wait is bounded and every failure of it proceeds —
#      it buys the ordering, it does not decide anything, and the cancellation
#      arm below is the backstop when it loses.
#      A CANCELLATION IS NOT A RED. A canceled run was stopped; it never
#      returned a verdict on the code, and the arm that read it as one removed
#      the label and posted a reopen against a standing signoff on a PR
#      nothing had tested. It takes the careful toggle instead — remove, watch
#      the forge agree, add again — once. A cancellation still standing after
#      that is INSTRUMENT, not a red: there is no verdict to reopen against,
#      and the tag is what nulls a standing signoff, not the sentence in it.
#      A LOST JOB IS NOT A RED EITHER. `ci=<check> ABSENT` beside checks that
#      are all green is a run that never published one job: no verdict on the
#      code, so it takes the same once-only toggle and then INSTRUMENT. The
#      `ci=` value names only the FIRST check that is not green, so the
#      per-check row is read first: a red or a running check beside the
#      absent one is what `ci=` then reports, and it routes as that.
#   6. `lib/closing-links.sh` first, on both paths: when the base is
#      AOS_BASE_BRANCH, every issue the body closes must be in the forge's
#      `closingIssuesReferences`. A retarget (a stack's lower PR merged) can
#      drop one; one re-save of the body restores it. Still missing is a STOP
#      with nothing merged; a broken read is INSTRUMENT. Then
#      `gh pr merge --merge --match-head-commit <head>`. Never squash, never
#      rebase, and never an unpinned head: everything above is an assertion
#      about ONE sha, and a merge that does not name it can land a push that
#      arrived between the green read and the merge.
#   7. The forge says MERGED with a merge sha, and every closing issue is
#      CLOSED. An issue still open is reported on the RESULT line, not hidden.
#
# SEAMS FOR THE TESTS. The instruments are siblings by default and overridable
# by env so the gate can stand in fakes: PR_MERGE_STATUS (aos-status.sh),
# PR_MERGE_TAG (aos-tag.sh), PR_MERGE_VERIFY (`$AOS_VERIFY_CMD`),
# PR_MERGE_SCOPE (resolution-verify.sh, called with --scope),
# PR_MERGE_GATES (pre-merge-gates.sh), PR_MERGE_T3 (t3-thread.py),
# PR_MERGE_BOARD (board.py: a take with --lane, a show without),
# PR_MERGE_CLOSING (lib/closing-links.sh, the closing-link read before step 6),
# PR_MERGE_REAP (`$AOS_MERGE_REAP`: run with the PR number after LANDED, to remove
#   the worktrees tied to the PR; its failure is one WARN note, never the verdict;
#   PR_MERGE_REAP_TIMEOUT, default 180 s, ends a hung reap so RESULT still prints),
# PR_MERGE_SUITE_STEP_PREFIX (the step-name prefix that means a suite ran),
# PR_MERGE_HANDOFF (the batch handoff file, default from aos-workspace.sh),
# and the waits — PR_MERGE_POLL, PR_MERGE_HEAD_WAIT, PR_MERGE_MERGEABLE_WAIT,
# PR_MERGE_ISSUE_WAIT, PR_MERGE_ABSENT_WAIT, PR_MERGE_LABEL_EVENT_WAIT, PR_MERGE_CI_TIMEOUT,
# PR_MERGE_PUSH_RUN_WAIT, PR_MERGE_LABEL_OFF_WAIT, all seconds — plus the two
# real sleeps behind them, PR_MERGE_POLL_SLEEP (default POLL) and
# PR_MERGE_SETTLE, which a test sets near zero while the accounting above
# still counts whole seconds. PR_MERGE_MAX_HOPS is the one seam that is also
# an operator's escape hatch, so both stops that enforce it name it.
#
# BASE, unprefixed like the branch names it stands beside: the branch
# `check_shape`'s bring-forward ancestry compares the second parent
# against. ALWAYS this PR's own `baseRefName` — read once, near the other
# early reads — because `gh pr update-branch` merges the PR's own base, so
# the second parent is by construction on it. NO ENVIRONMENT VARIABLE
# SELECTS IT: a round-1 draft let `BASE` override this read, and the
# override was the same silent-wrong-base bug with a new name — a stale or
# batch-wide `BASE` export in the shell wins over the fact this read exists
# to establish (a PR based on `main` compared against a batch-wide
# `feat/one-cli` reads "ahead" vacuously, since every `main` commit is an
# ancestor of it; the override made that a documented hazard instead of a
# removed one). A test that needs to drive the base stubs what `gh pr view`
# returns, the same way every other seam here stubs its instrument — never
# a variable that picks the fact itself. The verify makes the
# identical `baseRefName` read on its own — same fact, same source, two
# independent reads rather than one passed between them.
set -uo pipefail

ME="pr-merge-land.sh"
HERE="$(cd "$(dirname "$0")" && pwd)"
STATUS="${PR_MERGE_STATUS:-$HERE/aos-status.sh}"
TAG="${PR_MERGE_TAG:-$HERE/aos-tag.sh}"
. "$(dirname "${BASH_SOURCE[0]}")/lib/aos-env.sh"
. "$(aos_env_file "$HERE")" || { echo "$ME: cannot read .aos-pr-skills.env" >&2; exit 2; }
VERIFY="${PR_MERGE_VERIFY:-$AOS_VERIFY_CMD}"
SCOPE="${PR_MERGE_SCOPE:-$HERE/resolution-verify.sh}"
T3_THREAD="${PR_MERGE_T3:-$HERE/t3-thread.py}"
BOARD="${PR_MERGE_BOARD:-$HERE/board.py}"
CLOSING="${PR_MERGE_CLOSING:-$HERE/lib/closing-links.sh}"
REAP="${PR_MERGE_REAP-${AOS_MERGE_REAP:-}}"
REAP_TIMEOUT="${PR_MERGE_REAP_TIMEOUT:-180}"
# Empty when the repo names no runner: only a run with `--gate` needs one.
GATE_RUNNER="${PR_MERGE_GATES:-${AOS_GATE_RUNNER:+$(git -C "$HERE" rev-parse --show-toplevel)/$AOS_GATE_RUNNER}}"
SUITE_STEP="${PR_MERGE_SUITE_STEP_PREFIX:-$AOS_SUITE_STEP_PREFIX}"
POLL="${PR_MERGE_POLL:-20}"
POLL_SLEEP="${PR_MERGE_POLL_SLEEP:-$POLL}"
SETTLE="${PR_MERGE_SETTLE:-2}"
HEAD_WAIT="${PR_MERGE_HEAD_WAIT:-30}"
# How long GitHub may report mergeable=UNKNOWN (still computing) on the as-is path.
MERGEABLE_WAIT="${PR_MERGE_MERGEABLE_WAIT:-30}"
ISSUE_WAIT="${PR_MERGE_ISSUE_WAIT:-3}"
ABSENT_WAIT="${PR_MERGE_ABSENT_WAIT:-60}"
# How long the label may sit with no run on the head before the re-fire, and
# again after it before INSTRUMENT. Long on purpose: when the forge's Actions
# queue runs minutes behind, a re-fire removes the label the delayed run's
# jobs then check, and they skip (#28).
LABEL_EVENT_WAIT="${PR_MERGE_LABEL_EVENT_WAIT:-900}"
CI_TIMEOUT="${PR_MERGE_CI_TIMEOUT:-1800}"
# How long to wait for the bring-forward's own CI run to exist before
# labeling, and for the forge to agree the label came off during the careful
# toggle. Both are orderings, not verdicts: each proceeds when it expires.
PUSH_RUN_WAIT="${PR_MERGE_PUSH_RUN_WAIT:-120}"
LABEL_OFF_WAIT="${PR_MERGE_LABEL_OFF_WAIT:-10}"
# How many bring-forward merges may sit between the signoff head and the
# head being landed. One is the ordinary run; two is a --resume whose BASE
# moved again under it. A third has never been a shape this batch makes, so
# it is a branch to read rather than a number to raise.
MAX_HOPS="${PR_MERGE_MAX_HOPS:-2}"
LABEL="ci-signoff"
LABEL_ON=""
# Predeclared so a pre-flight `instrument()` (below, before either is known
# for real) can build its RESULT line under `set -u` without tripping
# nounset — PR is filled in by arg parsing, HANDOFF a few lines down.
PR=""
HANDOFF=""

# `step`/`note`/`finish`/`stop`/`instrument` and the handoff path are set up
# BEFORE arg parsing and the PATH/env checks below, so every pre-flight exit
# routes through `finish()` too: the header's "the last line is always
# RESULT:" and "every outcome is appended" hold from the first line of the
# script, not only once step 1 starts.
step() { printf 'STEP %s  %s\n' "$1" "$2"; }
note() { printf '        %s\n' "$*"; }
finish() {  # finish <LANDED|STOP|INSTRUMENT> <why>
  local verdict="$1" why="$2" line
  # THE LABEL COMES OFF ON THE WAY OUT, not only on the red path. `ci-signoff`
  # is what makes a push bill a full two-job run (test.yml says so in as many
  # words), so a label left on a PR the batch abandoned turns every later push
  # by its implementer into a run nobody asked for. LANDED keeps it: the PR is
  # closed and it is the record of the run that merged.
  if [ -n "${LABEL_ON:-}" ] && [ "$verdict" != "LANDED" ]; then label_off; fi
  if [ "$verdict" = "LANDED" ] && [ -n "$REAP" ]; then reap; fi
  line="RESULT: $verdict — PR #$PR: $why"
  if [ -n "${MISINVOKED:-}" ]; then
    note "not appended to any batch handoff: no batch attempted"
  elif [ -n "$HANDOFF" ]; then
    mkdir -p "$(dirname "$HANDOFF")" 2>/dev/null
    printf -- '- %s %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${AOS_AGENT:-}" "$line" >> "$HANDOFF" 2>/dev/null \
      || note "WARN: could not append to the handoff at $HANDOFF"
  else
    note "WARN: no fleet workspace — this outcome is in NO batch handoff"
  fi
  printf '%s\n' "$line"
  case "$verdict" in LANDED) exit 0 ;; STOP) exit 1 ;; *) exit 2 ;; esac
}
reap() {  # remove the worktrees tied to the landed PR: one note line; a failure never changes the verdict
  local out rc log pid dog
  # A TIME LIMIT, so a hung `gh` or `git fetch` in the reap cannot keep the
  # RESULT line from printing (#3640). No `timeout(1)`: macOS has none. The
  # reap runs in its own process group (`set -m`), so the limit ends its
  # children too. It writes to a file, not a pipe, and the watchdog's output
  # goes to /dev/null: nothing left behind holds this script's stdout open.
  # KILL follows TERM after a 5 s grace: a reap that ignores TERM would block `wait`.
  log="$(mktemp "${TMPDIR:-/tmp}/pr-merge-reap.XXXXXX")" || { note "WARN reap: no temp file; not run"; return; }
  set -m
  # shellcheck disable=SC2086 # REAP is a command line: split it into words.
  $REAP "$PR" >"$log" 2>&1 &
  pid=$!
  set +m
  ( sleep "$REAP_TIMEOUT"; touch "$log.timeout"; kill -TERM -- "-$pid" || kill -TERM "$pid"
    sleep 5; kill -KILL -- "-$pid" || kill -KILL "$pid" ) >/dev/null 2>&1 &
  dog=$!
  wait "$pid"; rc=$?
  kill "$dog" 2>/dev/null; wait "$dog" 2>/dev/null
  out="$(cat "$log")"
  if [ -e "$log.timeout" ]; then
    # The lead may have died on TERM while a child that ignores it lives on.
    kill -KILL -- "-$pid" 2>/dev/null
    note "WARN reap: no answer in ${REAP_TIMEOUT}s; ended it: $(printf '%s\n' "$out" | tail -n 1)"
    rm -f "$log" "$log.timeout"
    return
  fi
  rm -f "$log"
  if [ "$rc" -eq 0 ]; then
    note "reap: $(printf '%s\n' "$out" | grep '^prune-worktrees' | tail -n 1)"
  else
    note "WARN reap: exit $rc: $(printf '%s\n' "$out" | tail -n 1)"
  fi
}
stop()       { finish STOP "$*"; }
instrument() { finish INSTRUMENT "$*"; }
# A REFUSAL OF THE INVOCATION IS NOT A BATCH OUTCOME. A `<pr>` that is not a
# number, an argument this script does not take and a missing AOS_AGENT each
# mean nothing was attempted, and the line can name neither the PR nor who ran
# it — an unparsed argv is not an argv whose `<pr>` this script ever read. The
# handoff an unset
# PR_MERGE_HANDOFF resolves is the LIVE fleet one — any run from inside a
# checkout reaches it, a test harness included — so appending there hands the
# next merger an anonymous outcome that never happened (#1973).
misinvoked() { MISINVOKED=1; instrument "$@"; }

# The handoff: appended on EVERY outcome, before the RESULT line, so a
# replacement merger sees exactly where the batch stopped (pr-protocol).
# Resolved BEFORE the mktemp below — it has no TD dependency — so even a
# failed mktemp still gets a real handoff append when the fleet workspace
# exists, not just the RESULT line.
if [ -n "${PR_MERGE_HANDOFF:-}" ]; then
  HANDOFF="$PR_MERGE_HANDOFF"
else
  FLEET="$("$HERE/aos-workspace.sh" fleet 2>/dev/null)" || FLEET=""
  HANDOFF="${FLEET:+$FLEET/merge-batch-$(date -u +%Y-%m-%d).md}"
fi

# TD is used by steps well past pre-flight (read_head, post, ...); a failed
# mktemp here is itself a pre-flight INSTRUMENT, routed the same way.
TD="$(mktemp -d "${TMPDIR:-/tmp}/pr-merge-land.XXXXXX")" || instrument "mktemp failed"
NOTED=""
trap 'rm -rf "$TD"' EXIT

NOTES_READ=""; RESUME=""; SETTLE_OK=""; LANE=""; BRING_FORWARD=""; GATES=(); NOCI=""; PR_FILES_CUT=""; GEN=""
unset PR_FILES
while [ $# -gt 0 ]; do
  case "$1" in
    --notes-read) NOTES_READ=1; shift ;;
    --bring-forward) BRING_FORWARD=1; shift ;;
    # Only a bring-forward leaves a head to resume from, so --resume takes that path.
    --resume) RESUME=1; BRING_FORWARD=1; shift ;;
    --settle-ok) SETTLE_OK=1; shift ;;
    --lane) [ $# -ge 2 ] && [ -n "$2" ] && [ "${2#-}" = "$2" ] || misinvoked "--lane takes a lane name"; LANE="$2"; shift 2 ;;
    # A value that starts with `-` is the next flag, never a value: taking it drops that flag.
    --gate) [ $# -ge 2 ] && [ -n "$2" ] && [ "${2#-}" = "$2" ] || misinvoked "--gate takes a command"; GATES+=("$2"); shift 2 ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    -*) misinvoked "unknown flag: $1" ;;
    *) [ -z "$PR" ] || misinvoked "unexpected argument: $1"; PR="$1"; shift ;;
  esac
done
case "$PR" in ''|*[!0-9]*) misinvoked "usage: $ME <pr> [--notes-read] [--bring-forward] [--resume] [--settle-ok] [--gate <cmd>]... [--lane <x>]" ;; esac
[ -n "${AOS_AGENT:-}" ] || misinvoked "AOS_AGENT is not set"
[ -n "${AOS_SKILL:-}" ] || instrument "AOS_SKILL is not set"
command -v gh >/dev/null || instrument "gh not on PATH"
command -v jq >/dev/null || instrument "jq not on PATH"
# The verify command is read from the environment, so a missing `just` is a
# broken instrument, not a PR that failed verification — the difference is
# invisible once it is an exit code inside step 4.
command -v "${VERIFY%% *}" >/dev/null || instrument "${VERIFY%% *} not on PATH"
# A runner that cannot run shows at step 4b only as `exit 127`, after the
# bring-forward. Check it here, and only when a gate will run.
if [ "${#GATES[@]}" -gt 0 ]; then
  [ -n "$GATE_RUNNER" ] || instrument "--gate needs a gate runner, and AOS_GATE_RUNNER is not set in .aos-pr-skills.env"
  [ -f "$GATE_RUNNER" ] && [ -x "$GATE_RUNNER" ] \
    || instrument "the gate runner $GATE_RUNNER is missing or not executable; set AOS_GATE_RUNNER in .aos-pr-skills.env (repo-relative)"
fi

read_head() {  # sets HEAD_NOW to the forge's current head oid, or INSTRUMENT.
  # A global, not a command substitution: `finish` exits, and an exit inside
  # `$(...)` ends the subshell only — the RESULT line would be captured as the
  # head and the script would carry on.
  HEAD_NOW="$(gh pr view "$PR" --json headRefOid --jq .headRefOid 2>"$TD/err")" \
    || instrument "cannot read the head of PR #$PR: $(head -n 1 "$TD/err")"
  case "$HEAD_NOW" in ''|*[!0-9a-f]*) instrument "PR #$PR head read came back as '$HEAD_NOW'" ;; esac
}

post() {  # post <action> <one line> [--head <sha>] — via aos-tag.sh; non-zero if it did NOT land
  # A FAILED POST DOES NOT ERASE THE REFUSAL IT WAS RECORDING. Routing it to
  # INSTRUMENT loses both halves: the RESULT line stops naming why the batch
  # stopped, and the skill forbids a reopen on an INSTRUMENT exit — so a red
  # PR keeps a standing signoff and nothing on the thread says otherwise. The
  # caller keeps its verdict and says the reopen is owed by hand.
  local action="$1" body="$2"; shift 2
  printf '%s\n' "$body" > "$TD/body"
  if "$TAG" "$PR" "$action" --body-file "$TD/body" "$@" >"$TD/tag.out" 2>"$TD/tag.err"; then
    note "posted action=$action (comment $(head -n 1 "$TD/tag.out"))"
    return 0
  fi
  note "WARN: action=$action did NOT post: $(head -n 1 "$TD/tag.err")"
  return 1
}
reopened() {  # reopened <action posted?> — the clause the RESULT line carries
  if [ "$1" -eq 0 ]; then printf 'action=reopen posted'
  else printf 'THE action=reopen DID NOT POST — post it by hand'; fi
}

REPO="$(gh repo view --json nameWithOwner --jq .nameWithOwner 2>/dev/null)" || REPO=""
[ -n "$REPO" ] || instrument "cannot resolve the repo — run in a checkout gh can see"

if [ -n "$LANE" ]; then
  step T "board.py merge-turn take --lane $LANE --renew --prs $PR"
  "$BOARD" merge-turn take --lane "$LANE" --renew --prs "$PR" >"$TD/turn.out" 2>"$TD/turn.err"; tn=$?
  sed 's/^/        /' "$TD/turn.out"
  # The line is for the RESULT text only; the exit code decides. A wrapper can
  # print a carriage return, so it is trimmed.
  TURN="$(tr -d '\r' <"$TD/turn.out" | sed '/^[[:space:]]*$/d' | tail -n 1)"
  case "$tn" in
    0) ;;
    1) stop "the merge turn is not this lane's (${TURN:-no turn line}); this run made no write" ;;
    *) instrument "board.py merge-turn exited $tn: ${TURN:-$(head -n 1 "$TD/turn.err")}" ;;
  esac
else
  # No --lane: a read only, never a take. A merger in another lane must not
  # land while a lane holds the turn (#4072).
  step T "board.py merge-turn show (no --lane)"
  "$BOARD" merge-turn show >"$TD/turn.out" 2>"$TD/turn.err"; tn=$?
  sed 's/^/        /' "$TD/turn.out"
  TURN="$(tr -d '\r' <"$TD/turn.out" | grep '^MERGE-TURN|' | head -n 1)"
  [ "$tn" -eq 0 ] || instrument "board.py merge-turn show exited $tn: ${TURN:-$(cat "$TD/turn.out" "$TD/turn.err" | head -n 1)}"
  case "$TURN" in
    'MERGE-TURN|free'|'MERGE-TURN|held|'*'|free=yes') ;;
    'MERGE-TURN|held|'*'|free=no') stop "another lane holds the merge turn (${TURN}); this run made no write; in board mode the coordinator takes the turn and dispatches with --lane <x>" ;;
    *) instrument "board.py merge-turn show printed no turn line: ${TURN:-$(head -n 1 "$TD/turn.out")}" ;;
  esac
  # `show` never settles: a free turn passes to the queue's head only on the
  # next take. So a queued lane comes first, even on a free turn (#4107).
  QUEUED="$(tr -d '\r' <"$TD/turn.out" | grep '^MERGE-QUEUE|[0-9]' | head -n 1)"
  [ -z "$QUEUED" ] || stop "another lane waits in the merge-turn queue (${QUEUED}); this run made no write; in board mode the coordinator takes the turn and dispatches with --lane <x>"
fi

if [ -n "${T3CODE_THREAD_ID:-}" ] && [ -z "$SETTLE_OK" ]; then
  step 0 "t3-thread.py guard"
  "$T3_THREAD" guard >"$TD/guard.out" 2>"$TD/guard.err"; gd=$?
  cat "$TD/guard.out"
  case "$gd" in
    0) ;;
    1) stop "T3 would settle this thread on merge; run the T3| lines above, or see the GUARD line" ;;
    *) instrument "t3-thread.py guard could not read T3: $(head -n 1 "$TD/guard.err"); pass --settle-ok if a settle is fine" ;;
  esac
fi

# BASE: ALWAYS the PR's own declared base — `gh pr update-branch` merges
# it, so `check_shape`'s second parent is on it by construction. No
# environment variable selects it: an override here is the same silent
# wrong-base bug with a new name (round-1 finding 2 renamed, round-2
# finding 6) — a stale or batch-wide `BASE` export would win over the
# fact this read exists to establish. Read once — the base of an open PR
# does not change mid-run the way its head does. `PR_MERGE_STATUS`-style
# seams (below) are how a test drives this, by stubbing what `gh pr view`
# returns — never a variable that picks the base itself.
BASE="$(gh pr view "$PR" --json baseRefName --jq .baseRefName 2>"$TD/err")" \
  || instrument "cannot read the base of PR #$PR: $(head -n 1 "$TD/err")"
[ -n "$BASE" ] || instrument "PR #$PR's baseRefName read came back empty"

read_status() {  # read_status [extra args] — sets READY, NOTES, SIGNOFF_HEAD
  "$STATUS" "$PR" "$@" >"$TD/status" 2>"$TD/status.err"; local st=$?
  sed 's/^/        /' "$TD/status"
  case "$st" in
    0) : ;;
    2) instrument "aos-status.sh could not read PR #$PR: $(head -n 1 "$TD/status.err")" ;;
    *) instrument "aos-status.sh exited $st" ;;
  esac
  READY="$(sed -n 's/^READY: //p' "$TD/status" | head -n 1)"
  [ -n "$READY" ] || instrument "aos-status printed no READY row"
  # A row that is ABSENT is a broken read, never a quiet answer — the whole
  # point of the split. An empty NOTES read once meant "there are notes", which
  # is the one direction this row must never fail in.
  NOTES="$(sed -n 's/^NOTES: //p' "$TD/status" | head -n 1)"
  [ -n "$NOTES" ] || instrument "aos-status printed no NOTES row"
  # NOT DEMANDED HERE. `head=-` and `head=none` are what this row says for a
  # PR with no signoff tag, and both leave this empty — a refusal the READY row
  # states in words, which a guard here would have turned into INSTRUMENT.
  # `need_signoff_head` demands it on the paths that consume it.
  SIGNOFF_HEAD="$(sed -n 's/^SIGNOFF: .* head=\([0-9a-f]*\) .*/\1/p' "$TD/status" | head -n 1)"
}

need_signoff_head() {  # the steps that COMPARE against the signoff head demand it
  [ -n "$SIGNOFF_HEAD" ] || instrument "aos-status printed no signoff head to compare against"
}

classify_ready() {  # sets READY_KIND — the ONLY place the READY row's value is placed
  # A global, not a command substitution: `instrument` exits, and an exit
  # inside `$(...)` ends the subshell only.
  case "$READY" in
    yes)                          READY_KIND=yes ;;
    "no "*"pushed since signoff"*) READY_KIND=resumable ;;
    "no "*)                       READY_KIND=no ;;
    *) instrument "aos-status printed a READY row this script cannot place: 'READY: $READY' — unreadable, so no land" ;;
  esac
}

check_shape() {  # check_shape <head> — <head> IS the signoff head, or bring-forward merges above it
  # The exemption pr-protocol names, walked: each hop must be a merge whose
  # first parent is the branch as signed off (or a hop nearer it) and whose
  # second parent is on BASE. One hop is the ordinary bring-forward; a second
  # is a --resume whose BASE moved again. Anything else — a plain commit, a
  # merge of something that is not BASE — is a push since signoff.
  # HOPS and BASE_CMP are published for step 1's pre-write bound: how many
  # merges the head already carries, and whether BASE has moved since the
  # newest of them (the first hop walked, so the assignment is once).
  local h="$1" hop=0 parents p1 p2 cmp
  HOPS=0; BASE_CMP=""
  need_signoff_head
  while [ "$h" != "$SIGNOFF_HEAD" ]; do
    [ "$hop" -lt "$MAX_HOPS" ] \
      || stop "head $1 is more than $MAX_HOPS merges above the signoff head $SIGNOFF_HEAD without reaching it — read the branch; bound PR_MERGE_MAX_HOPS=$MAX_HOPS"
    hop=$((hop + 1))
    parents="$(gh api "repos/$REPO/commits/$h" --jq '[.parents[].sha] | join(" ")' 2>"$TD/err")" \
      || instrument "cannot read the parents of $h: $(head -n 1 "$TD/err")"
    p1="${parents%% *}"; p2="${parents#* }"
    [ -n "$p1" ] && [ "$p2" != "$parents" ] \
      || stop "$h is not a merge commit and not the signoff head $SIGNOFF_HEAD — a push since signoff"
    case "$p2" in *" "*) stop "$h has more than two parents — not the bring-forward shape" ;; esac
    cmp="$(gh api "repos/$REPO/compare/$p2...$BASE" --jq .status 2>"$TD/err")" \
      || instrument "cannot compare $p2 with $BASE: $(head -n 1 "$TD/err")"
    case "$cmp" in
      identical|ahead) note "$h merges $BASE ($p2, $cmp) onto $p1"; [ -n "$BASE_CMP" ] || BASE_CMP="$cmp" ;;
      *) stop "the second parent $p2 of $h is not on $BASE (compare: $cmp) — not the bring-forward shape" ;;
    esac
    h="$p1"
  done
  HOPS="$hop"
  if [ "$hop" -eq 0 ]; then note "head IS the signoff head"
  else note "$hop bring-forward merge(s) between the signoff head and $1, and no other commit"; fi
}

# ── 1. READY ─────────────────────────────────────────────────────────────────
step 1 "aos-status.sh $PR"
read_status
RESUMED=""
# No default below, and none is wanted: `classify_ready` is the one gate over
# this row and it has already INSTRUMENTed on anything outside these three.
classify_ready
case "$READY_KIND" in
  yes) : ;;
  resumable)
    [ -n "$RESUME" ] || stop "aos-status refuses: ${READY#no } — if this batch's bring-forward already landed, re-run with --resume"
    note "--resume: proving the head is this script's bring-forward"
    need_signoff_head
    read_head; H0="$HEAD_NOW"
    check_shape "$H0"
    # THE BOUND IS CHECKED BEFORE THE WRITE THAT WOULD BREACH IT. Step 2 could
    # otherwise CREATE the shape step 3 then refuses: a resume-of-a-resume with
    # BASE moving each time ran `gh pr update-branch`, reached hop 3, and
    # STOPped — after which every later --resume STOPped at step 1 too, because
    # the shape proof walks the same bound. The PR was wedged by the instrument
    # that then refused to clean it. It bites only on a bring-forward that
    # would ADD a hop: at the bound with BASE already merged, update-branch is
    # a no-op, the head does not grow, and the PR lands.
    if [ "$HOPS" -ge "$MAX_HOPS" ] && [ "$BASE_CMP" != "identical" ]; then
      stop "head has $HOPS bring-forward merge(s) above signoff head $SIGNOFF_HEAD and $BASE moved again ($BASE_CMP); another would pass PR_MERGE_MAX_HOPS ($MAX_HOPS) — NOT running it. Re-signoff the current head, or raise PR_MERGE_MAX_HOPS if the whole chain is this script's"
    fi
    read_status --exempt-head "$SIGNOFF_HEAD"
    classify_ready
    case "$READY_KIND" in
      yes) note "READY under the signoff-head exemption" ;;
      *)   stop "aos-status refuses past the head: ${READY#no }" ;;
    esac
    RESUMED=1 ;;
  no) stop "aos-status refuses: ${READY#no }" ;;
esac
if [ "$NOTES" != "none" ] && [ -z "$NOTES_READ" ]; then
  stop "untagged comments since signoff — read the NOTES row; re-run with --notes-read if none objects, else post action=reopen"
fi
if [ -z "$RESUMED" ]; then
  need_signoff_head
  read_head; H0="$HEAD_NOW"
  [ "$H0" = "$SIGNOFF_HEAD" ] || stop "READY, but head $H0 is not the signoff head $SIGNOFF_HEAD — re-read"
fi

# THE GENERATED-PATH SET is the repo's: `AOS_GENERATED_PATHS` in .aos-pr-skills.env
# (docs/agents/pr-merge.md, "Merge economy", the generated-file rule), less `AOS_GENERATED_EXCEPT`.
# Both are space-separated shell globs over repo-relative paths, matched by
# `case`, where `*` also matches `/`. Empty or absent means the repo has none,
# and the guard never stops. It decides stop-or-merge only; what to regenerate
# is the doc's to say.
is_generated_path() {  # is_generated_path <repo-relative path>
  local -a pats skip
  local p
  # `read -a`, not an unquoted expansion: a glob in the list must never expand
  # against the files in the working directory.
  read -ra skip <<<"${AOS_GENERATED_EXCEPT:-}"
  for p in ${skip[@]+"${skip[@]}"}; do
    # shellcheck disable=SC2254 # $p is a pattern on purpose
    case "$1" in $p) return 1 ;; esac
  done
  read -ra pats <<<"${AOS_GENERATED_PATHS:-}"
  for p in ${pats[@]+"${pats[@]}"}; do
    # shellcheck disable=SC2254
    case "$1" in $p) return 0 ;; esac
  done
  return 1
}

pr_files() {  # sets PR_FILES once: each path the PR changes, one per line, a rename's old path too
  [ -z "${PR_FILES+x}" ] || return 0
  local rows
  # REST, paginated: `gh pr view --json files` stops at the first 100. A
  # rename lists its old path as `previous_filename`: a file moved OUT of a
  # path changes that path too.
  rows="$(gh api "repos/$REPO/pulls/$PR/files" --paginate --jq '.[] | [.filename, (.previous_filename // empty)] | join("\t")' 2>"$TD/err")" \
    || instrument "cannot list the files PR #$PR changes: $(head -n 1 "$TD/err")"
  # GitHub lists at most 3000 files for a PR: a list that long may be cut
  # short, and a check that reads it would pass a file it never saw.
  [ "$(grep -c . <<<"$rows")" -lt 3000 ] || PR_FILES_CUT=1
  PR_FILES="$(tr '\t' '\n' <<<"$rows")"
}

generated_guard() {  # STOP unless the PR changes no generated path, or its head already holds the base tip; sets GEN
  # BOTH ROUTES RUN THIS, before any write (#34). On the bring-forward route,
  # `gh pr update-branch` merges the base as TEXT: a clean text merge leaves a
  # generated file stale against the merged code, and CI goes red after the
  # merge turn is spent. A head that already holds the base tip needs no
  # merge, so update-branch is then a no-op and the guard passes.
  local f cmp
  GEN=""
  pr_files
  while IFS= read -r f; do
    [ -n "$f" ] && is_generated_path "$f" && GEN="${GEN:+$GEN }$f"
  done <<<"$PR_FILES"
  # A cut list may hide a generated path. Only a head that holds the base
  # tip is safe then, so the compare below still decides; a blind guard
  # never stops as if it had seen one.
  [ -z "$PR_FILES_CUT" ] || [ -z "${AOS_GENERATED_PATHS:-}" ] || [ -n "$GEN" ] || GEN="(unknown: 3000+ files, more than GitHub lists)"
  [ -n "$GEN" ] || return 0
  cmp="$(gh api "repos/$REPO/compare/$BASE...$H0" --jq .status 2>"$TD/err")" \
    || instrument "cannot compare $BASE with $H0: $(head -n 1 "$TD/err")"
  case "$cmp" in
    ahead|identical) note "generated path(s) $GEN, and $H0 already contains $BASE ($cmp): no merge of $BASE needed" ;;
    behind|diverged)
      [ -z "$PR_FILES_CUT" ] || [ "${GEN#(unknown}" = "$GEN" ] \
        || instrument "PR #$PR changes 3000+ files (GitHub's list limit) and its head $H0 does not contain the tip of $BASE ($cmp); the generated-file guard is blind. Merge $BASE into the head, regenerate, re-signoff, then run again"
      stop "PR #$PR changes generated path(s) $GEN and its head $H0 does not contain the tip of $BASE ($cmp) — docs/agents/pr-merge.md, \"Merge economy\", generated-file rule: implementer merges $BASE, regenerates, runs that rule's checks; re-signoff, then re-run. No merge, no reopen" ;;
    *) instrument "the compare of $BASE with $H0 answered '$cmp' — unplaceable, so no merge" ;;
  esac
}

conflict_route() {  # conflict_route <reopen lead> <where> — a conflict GitHub named: scope, reopen, STOP
  # Both paths reach here: the bring-forward's refused update-branch (step 2)
  # and GitHub's own conflict read on the as-is path (step 2a). The conflicted
  # paths are read off a replay of the merge, never assumed.
  # `--fetch` brings the PR head and its base into this checkout first.
  local lead="$1" where="$2" cpaths sc posted
  # shellcheck disable=SC2086
  $SCOPE --scope "$H0" --base "origin/$BASE" --fetch "$PR" >"$TD/scope" 2>&1; sc=$?
  sed 's/^/        /' "$TD/scope"
  SRESULT="$(grep '^RESULT:' "$TD/scope" | tail -n 1)"
  [ "$sc" -ne 2 ] || instrument "conflict scope read failed — never a reopen: ${SRESULT:-no RESULT line}"
  case "$SRESULT" in
    "RESULT: AUTHOR "*)
      cpaths="${SRESULT#RESULT: AUTHOR }"
      # THE ANCHOR PHRASE IS A WIRE TOKEN, NOT PROSE: the emitter (this
      # script, run from whichever base's worktree the batch lands from)
      # and the matcher (pr-sweep.sh, run from a coordinator's checkout,
      # which today is always `main`) run from independent trees by
      # construction, and a posted comment body is immutable — so the
      # literal `conflicts with main` is posted for EVERY base, exactly
      # as `main`'s own script would, and the reopen row in pr-protocol/SKILL.md is what both
      # sides promise to keep matching. The real base goes in its own
      # sentence, never inside the matched phrase (round-2 finding 7;
      # test_conflict_phrase_pin.py pins the unchanged literal on all
      # three sides — script, sweep, protocol doc).
      post reopen "$lead: this branch conflicts with main in the PR's own files — $cpaths — the implementer resolves it, then the resolution verify (pr-protocol) routes through the sweep. base: $BASE"; posted=$?
      stop "textual conflict with $BASE $where in $cpaths; $(reopened $posted)" ;;
    "RESULT: NONE")
      # GitHub named a conflict (rename/modify, or a criss-cross merge
      # base) that a real git merge does not see — the local replay found
      # none. Not an instrument failure: the route is known.
      stop "GitHub's merge is not git's: implementer merges origin/$BASE on signoff head $SIGNOFF_HEAD, re-runs resolution-verify" ;;
    *) instrument "the conflict scope read answered '${SRESULT:-nothing}' for a conflict GitHub named — unplaceable, never a reopen" ;;
  esac
}

# ── 1b. as is only when the signoff head's CI run still describes the merge ─
noci_only() {  # 0: every file in $1 (one per line) matches AOS_MERGE_NOCI_PATHS
  local f p ok
  local -a pats
  read -ra pats <<<"${AOS_MERGE_NOCI_PATHS:-}"
  [ "${#pats[@]}" -gt 0 ] && [ -n "$1" ] || return 1
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    ok=""
    for p in "${pats[@]}"; do
      # A pattern with no `/` names a root-level file only.
      case "$p" in */*) ;; *) [[ "$f" != */* ]] || continue ;; esac
      # shellcheck disable=SC2254 # $p is a pattern on purpose
      case "$f" in $p) ok=1; break ;; esac
    done
    [ -n "$ok" ] || return 1
  done <<<"$1"
}
asis_gate() {  # 0: merge as is; 1: bring forward, ASIS_WHY says why; INSTRUMENT on a broken read
  # Off merges as is on aos-status's READY alone (a CI run may be absent).
  # A value that is neither on nor off is a typo: never read one as off.
  case "${AOS_MERGE_ASIS_CI:-}" in yes) ;; ""|no) return 0 ;; *) instrument "AOS_MERGE_ASIS_CI is '$AOS_MERGE_ASIS_CI': yes, no or empty" ;; esac
  local ci jobs rows delta f hit="" p
  local -a risk
  ci="$(sed -n 's/^SIGNOFF: .* ci=\([^ ]*\) checks=.*/\1/p' "$TD/status" | head -n 1)"
  jobs="$(sed -n 's/^SIGNOFF: .* jobs=\([^ ]*\).*/\1/p' "$TD/status" | head -n 1)"
  [ -n "$ci" ] || instrument "aos-status printed no ci= to read the signoff head's CI run from"
  pr_files
  [ -z "$PR_FILES_CUT" ] || { ASIS_WHY="PR #$PR changes 3000 or more files, more than GitHub lists"; return 1; }
  # A PR of files no CI run checks (prose) needs no run: aos-status already
  # refused a red or running one, and the batch checkpoint runs the suites.
  if noci_only "$PR_FILES"; then
    NOCI=1; note "PR #$PR changes only AOS_MERGE_NOCI_PATHS files: no CI run needed"; return 0
  fi
  # A head with no run prints jobs=n/a: that is a bring-forward, never a broken read.
  if [ "$ci" = SUCCESS ]; then
    case "$jobs" in ''|*[!0-9]*) instrument "aos-status printed ci=SUCCESS with a jobs= that is not a count ('$jobs')" ;; esac
  fi
  if [ "$ci" != SUCCESS ] || [ "$jobs" -le 0 ]; then
    ASIS_WHY="no green CI run on the signoff head $H0 (ci=$ci jobs=$jobs)"; return 1
  fi
  # Three dots: what the base gained since the signoff head's merge base.
  # One line per file, a rename's old path after a tab: the PR may edit the
  # file under its old name, and the 300 limit below counts files, not names.
  rows="$(gh api "repos/$REPO/compare/$H0...$BASE" --paginate --jq '.files[]? | [.filename, (.previous_filename // empty)] | join("\t")' 2>"$TD/err")" \
    || instrument "cannot list what $BASE changed since $H0's merge base: $(head -n 1 "$TD/err")"
  [ -n "$rows" ] || { note "$BASE gained no file since $H0's merge base"; return 0; }
  # The compare API lists at most 300 files: a list that long may be cut short.
  [ "$(wc -l <<<"$rows")" -lt 300 ] || { ASIS_WHY="$BASE gained 300 or more files since $H0's merge base"; return 1; }
  delta="$(tr '\t' '\n' <<<"$rows")"
  read -ra risk <<<"${AOS_MERGE_RISK_PATHS:-}"
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    if grep -qxF -- "$f" <<<"$PR_FILES"; then hit="${hit:+$hit; }a file the PR changes: $f"; continue; fi
    for p in ${risk[@]+"${risk[@]}"}; do
      # shellcheck disable=SC2254 # $p is a pattern on purpose
      case "$f" in $p) hit="${hit:+$hit; }a risk path ($p): $f"; break ;; esac
    done
  done <<<"$delta"
  [ -z "$hit" ] || { ASIS_WHY="$BASE changed, since $H0's merge base, $hit"; return 1; }
  note "CI is green on $H0, and none of the $(wc -l <<<"$rows" | tr -d ' ') file(s) $BASE gained since is the PR's or a risk path"
}
if [ -z "$BRING_FORWARD" ]; then
  step 1b "as is, or bring forward  (AOS_MERGE_ASIS_CI=${AOS_MERGE_ASIS_CI:-no})"
  if ! asis_gate; then note "bringing forward: $ASIS_WHY"; BRING_FORWARD=1; fi
fi

# ── 2a. as is: GitHub's conflict read ───────────────────────────────────────
if [ -z "$BRING_FORWARD" ]; then
  step 2a "gh pr view $PR --json mergeable  (merge as is on $H0)"
  waited=0
  while :; do
    MERGEABLE="$(gh pr view "$PR" --json mergeable --jq .mergeable 2>"$TD/err")" \
      || instrument "cannot read whether PR #$PR conflicts: $(head -n 1 "$TD/err")"
    case "$MERGEABLE" in
      MERGEABLE) note "GitHub reports no conflict on $H0"; break ;;
      CONFLICTING) conflict_route "GitHub reports a conflict" "on GitHub" ;;
      UNKNOWN)
        [ "$waited" -lt "$MERGEABLE_WAIT" ] \
          || instrument "GitHub still reports mergeable=UNKNOWN for PR #$PR after ${MERGEABLE_WAIT}s — no merge; re-run"
        sleep "$SETTLE"; waited=$((waited + 2)) ;;
      *) instrument "GitHub's mergeable read came back as '$MERGEABLE' — unplaceable, so no merge" ;;
    esac
  done
  generated_guard
  note "merging $H0 as it is, with no bring-forward and no CI run"
  H1="$H0"
else
# ── 2. bring-forward ─────────────────────────────────────────────────────────
# The generated-file guard first (#34): update-branch is a text merge.
generated_guard
step 2 "gh pr update-branch $PR  (head before: $H0)"
attempt=0
while :; do
  attempt=$((attempt + 1))
  gh pr update-branch "$PR" >"$TD/ub.out" 2>"$TD/ub.err"; ub=$?
  UB="$(cat "$TD/ub.out" "$TD/ub.err" | tr -d '\r')"
  if [ "$ub" -eq 0 ]; then break; fi
  # Either spelling of the refusal, WHOLE, case-folded. gh prints `Cannot
  # update PR branch due to conflicts` only after an EXACT match on GitHub's
  # `merge conflict between base and head` — a reworded upstream error fails
  # that match, arrives raw, and is the same refusal; a rewording is free to
  # recapitalize too, which is what the fold buys and all it buys.
  #
  # THE PHRASES ARE MATCHED WHOLE, NOT AS KEYWORDS, because THIS arm is the
  # one that posts a reopen and a reopen nulls a standing signoff. A shorter
  # match makes the destructive act the fall-through for every message that
  # merely contains the words — a bare `conflict` catches an HTTP 409 about a
  # conflicting update (a raced write), and even `merge conflict` catches the
  # phrase NEGATED: `No merge conflicts`, `Merge conflict status unknown` and
  # `Run the following to resolve the merge conflicts locally:` are all real
  # strings in the gh binary (2.98.0, one occurrence each). Excluding those by
  # name is unbounded; admitting only the two literals is not. Everything this
  # script cannot place falls through to the retry and then INSTRUMENT, which
  # is the arm with no destructive act in it.
  UBL="$(printf '%s' "$UB" | tr '[:upper:]' '[:lower:]')"
  case "$UBL" in
    *"cannot update pr branch due to conflicts"*|*"merge conflict between base and head"*)
      conflict_route "update-branch refused" "on update-branch" ;;
  esac
  if [ "$attempt" -ge 2 ]; then
    instrument "gh pr update-branch failed twice, not a conflict — never a reopen: $(printf '%s' "$UB" | head -n 1)"
  fi
  note "update-branch exited $ub (no conflict named) — retrying once: $(printf '%s' "$UB" | head -n 1)"
  sleep "$SETTLE"
done
PUSHED=""
case "$UB" in
  *"already up-to-date"*)
    read_head; H1="$HEAD_NOW"
    [ "$H1" = "$H0" ] || stop "gh said already up-to-date but the head moved $H0 -> $H1 — someone pushed; re-read"
    note "no-op: head unchanged at $H1" ;;
  *"updated"*)
    PUSHED=1
    waited=0; H1="$H0"
    while [ "$H1" = "$H0" ]; do
      if [ "$waited" -ge "$HEAD_WAIT" ]; then
        instrument "gh said updated but the head still reads $H0 after ${HEAD_WAIT}s — re-run"
      fi
      sleep "$SETTLE"; waited=$((waited + 2))
      read_head; H1="$HEAD_NOW"
    done
    note "merged $BASE into the branch: head now $H1" ;;
  *) instrument "update-branch exited 0 with an unrecognized message: $(printf '%s' "$UB" | head -n 1)" ;;
esac
# The guard passed on a head that held the base tip, so update-branch had
# nothing to merge. A push here means the base moved in between: the forge
# made a text merge over generated path(s). No CI run can bless that.
if [ -n "$PUSHED" ] && [ -n "$GEN" ]; then
  stop "PR #$PR changes generated path(s) $GEN and $BASE moved after the guard, so update-branch merged it as text (head now $H1) — docs/agents/pr-merge.md, \"Merge economy\", generated-file rule: implementer regenerates on $H1, runs that rule's checks; re-signoff, then re-run. No reopen"
fi

# ── 3. the signoff shape ─────────────────────────────────────────────────────
step 3 "signoff head $SIGNOFF_HEAD vs head $H1"
check_shape "$H1"

# ── 4. the verify (AOS_VERIFY_CMD) ─────────────────────────────────────────────
step 4 "$VERIFY $PR $H1"
# shellcheck disable=SC2086
$VERIFY "$PR" "$H1" >"$TD/verify" 2>&1; vp=$?
sed 's/^/        /' "$TD/verify"
VRESULT="$(grep '^RESULT:' "$TD/verify" | tail -n 1)"
[ "$vp" -eq 0 ] || stop "the verify ($VERIFY) exited $vp: ${VRESULT:-no RESULT line}"
case "$VRESULT" in "RESULT: OK"*) : ;; *) stop "the verify: ${VRESULT:-no RESULT line}" ;; esac
if grep -q 'moved under head' "$TD/verify"; then
  stop "the verify says the base moved under the head AFTER the bring-forward — two branches colliding; fix landing order, not another base merge"
fi
fi  # the bring-forward path, steps 2-4

if [ "${#GATES[@]}" -gt 0 ]; then
  step 4b "${#GATES[@]} pre-merge gate(s) on $H1"
  "$GATE_RUNNER" "$PR" "$H1" "${GATES[@]}" >"$TD/gates" 2>&1; gr=$?
  sed 's/^/        /' "$TD/gates"
  GRESULT="$(grep '^RESULT:' "$TD/gates" | tail -n 1)"
  case "$gr" in
    0) : ;;
    1) stop "pre-merge gate red on $H1, no reopen — see output above: ${GRESULT:-no RESULT line}" ;;
    *) instrument "pre-merge gates did not run on $H1: ${GRESULT:-exit $gr, no RESULT line}" ;;
  esac
fi

# ── 5. the ONE CI run ────────────────────────────────────────────────────────
# THE NEXT CHUNK ADDED HERE EXTRACTS THIS BLOCK FIRST. The file is near
# the 1000-line bar for one source file and this is its largest concern — the label, the
# two waits and the check loop. The helpers below read a dozen of the caller's
# globals, so the extraction is real work, not a `source` line.
label_on()  {
  gh pr edit "$PR" --add-label "$LABEL" >/dev/null 2>"$TD/err" || instrument "cannot add the label: $(head -n 1 "$TD/err")"
  # A minute early: the local clock and the forge's need not agree, and a run
  # counted as new by mistake only waits longer, never decides anything.
  LABEL_ON=1; LABEL_AT="$(date -u -d "@$(( $(date +%s) - 60 ))" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null \
    || date -u -r "$(( $(date +%s) - 60 ))" +%Y-%m-%dT%H:%M:%SZ)"
}
label_off() { LABEL_ON=""; gh pr edit "$PR" --remove-label "$LABEL" >/dev/null 2>"$TD/err" || note "WARN: could not remove the label: $(head -n 1 "$TD/err")"; }
label_gone() {  # the forge agrees the label is off; non-zero on a broken read too
  local ls
  ls="$(gh pr view "$PR" --json labels --jq '[.labels[].name] | join(" ")' 2>"$TD/err")" || return 1
  case " $ls " in *" $LABEL "*) return 1 ;; esac
}
label_retoggle() {  # remove, WATCH IT GO, add again — the repair for a run that never ran
  # The watch is the point. `labeled` fires on a transition, so a re-add the
  # forge processes while the removal is still settling is not a transition
  # and fires nothing — which is the same PR sitting on a head with no run,
  # arrived at by the repair for it.
  local waited=0
  label_off
  until label_gone; do
    if [ "$waited" -ge "$LABEL_OFF_WAIT" ]; then
      note "WARN: the forge still shows $LABEL after ${waited}s — adding it again"
      break
    fi
    sleep "$SETTLE"; waited=$((waited + 2))
  done
  label_on
}
wait_for_push_run() {  # wait_for_push_run <head> — the push's own run must EXIST first
  # NOTHING HERE DECIDES ANYTHING, so nothing here refuses. A broken count and
  # an expired bound both proceed to the label: the wait buys the ordering
  # that keeps the concurrency group from canceling the run that matters, and
  # when it loses, the cancellation arm below repairs it.
  local waited=0 n
  while :; do
    n="$(gh api "repos/$REPO/actions/runs?head_sha=$1&per_page=1" --jq '.total_count' 2>"$TD/err")" || n=""
    case "$n" in
      ''|*[!0-9]*) note "WARN: cannot count the runs on $1 ($(head -n 1 "$TD/err")) — labeling now"; return 0 ;;
    esac
    [ "$n" -eq 0 ] || { note "the push's own run exists on $1 after ${waited}s"; return 0; }
    if [ "$waited" -ge "$PUSH_RUN_WAIT" ]; then
      note "WARN: no run on $1 after ${waited}s — labeling anyway"
      return 0
    fi
    sleep "$POLL_SLEEP"; waited=$((waited + POLL))
  done
}
setup_red() {  # setup_red <head> — 0 when every failed step of every failed job is a setup step; sets RED_RUN, SETUP_STEPS
  # A RED THAT RAN NO SUITE IS NOT A VERDICT. `lib/failed-steps.sh` names
  # the failed steps of the newest run a required job failed in; every arm
  # that cannot answer returns 1 — an unreadable run, no failed step named,
  # or any step whose name says a suite ran — and the caller reopens on 1
  # exactly as it would
  # have without this read.
  local s
  "$HERE/lib/failed-steps.sh" "$REPO" "$1" >"$TD/steps" 2>"$TD/err" \
    || { note "no failed step to read on $1 ($(head -n 1 "$TD/err" 2>/dev/null)) — red is a verdict"; return 1; }
  RED_RUN="$(sed -n 's/^RUN: //p' "$TD/steps" | head -n 1)"
  case "$RED_RUN" in ''|*[!0-9]*) note "failed-steps read named no run — red is a verdict"; return 1 ;; esac
  SETUP_STEPS=""
  while IFS= read -r s; do
    [ -n "$s" ] || continue
    case "$s" in
      "$SUITE_STEP"*)
        # `Run owner/action@ref` is an unnamed `uses:` step, a download.
        if ! printf '%s' "${s#"$SUITE_STEP"}" | grep -Eq '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@'; then
          note "failed step '$s' ran a suite — the red is a verdict"; return 1
        fi ;;
    esac
    SETUP_STEPS="${SETUP_STEPS:+$SETUP_STEPS; }$s"
  done < <(sed -n 's/^STEP: //p' "$TD/steps")
  [ -n "$SETUP_STEPS" ] || return 1
  return 0
}
run_arrived() {  # run_arrived <head> — 0 when a run created since the label went on has not completed
  # THE EVENT ARRIVED, ITS CHECKS HAVE NOT. Under an Actions delay the run sits
  # queued with no check entries, so the checks read ABSENT. Re-firing then
  # removes the label that run's jobs check, and they skip. A broken read says
  # no: the label wait is bounded either way.
  local n
  n="$(gh api "repos/$REPO/actions/runs?head_sha=$1&per_page=100" \
        --jq "[.workflow_runs[] | select(.status != \"completed\" and .created_at >= \"$LABEL_AT\")] | length" \
        2>/dev/null)" || return 1
  case "$n" in ''|*[!0-9]*|0) return 1 ;; esac
}
run_unfinished() {  # run_unfinished <head> — 0 when a run on the head has not completed or cannot be read
  # A job can conclude `failure` while a sibling job keeps the run open, and
  # failed-steps.sh and --log-failed both answer only for a completed run: read
  # then, the red has no step to name and reads as a verdict with no reason.
  # A broken read says yes: the wait is bounded and ends in INSTRUMENT, where a
  # reopen on a red nobody could read would post a verdict with no reason.
  local n
  n="$(gh api "repos/$REPO/actions/runs?head_sha=$1&per_page=100" \
        --jq '[.workflow_runs[] | select(.status != "completed")] | length' 2>/dev/null)" || return 0
  case "$n" in ''|*[!0-9]*) return 0 ;; 0) return 1 ;; esac
}
failing_line() {  # failing_line <run> — the first failed test line of the run's log, timestamp stripped
  local l
  l="$(gh run view "$1" --log-failed 2>/dev/null | sed -n -E 's/^.*[0-9]Z ((FAILED|ERROR) .*)$/\1/p' | head -n 1)"
  # No `|| return` on the pipeline: `head` exits on the first match, `sed` then
  # takes SIGPIPE, and pipefail reports 141 for a read that did answer.
  [ -n "$l" ] && printf '%s' "${l:0:300}"
}
red_steps() {  # red_steps <head> — every failed step of the red, "; "-joined
  # The check names only the job: a suite verdict there hides a second red
  # step in the same job, and a merger quoting the check alone reports one.
  # Read again here, never from setup_red's file, which predates any re-run.
  "$HERE/lib/failed-steps.sh" "$REPO" "$1" >"$TD/redsteps" 2>/dev/null || return 0
  sed -n 's/^STEP: //p' "$TD/redsteps" | paste -sd ';' - | sed 's/;/; /g'
}
ci_read() {  # sets CI, JOBS, CHEAD from aos-status's SIGNOFF row; INSTRUMENT on a broken read
  "$STATUS" "$PR" >"$TD/ci" 2>"$TD/ci.err"; local s=$?
  # aos-status's notes (a check name with spaces) say why a check stays
  # ABSENT; print each one once, since this read repeats.
  local note
  while IFS= read -r note; do
    case "$NOTED" in *"$note"*) : ;; *) NOTED="$NOTED$note"$'\n'; printf '        %s\n' "$note" ;; esac
  done < <(grep ': note: ' "$TD/ci.err" || true)
  [ "$s" -ne 2 ] || instrument "aos-status.sh could not read the checks: $(head -n 1 "$TD/ci.err")"
  # THE THIRD SITE OF THE SAME SHAPE. An absent or reshaped HEAD row leaves
  # this empty, and the comparison below then reported a broken read as "the
  # head moved ... a push since the bring-forward" — a refusal ABOUT THE PR
  # that never happened. Same for a missing jobs= : `jobs=` unread is not
  # `jobs=0`. Both are broken reads and say so.
  CHEAD="$(sed -n 's/^HEAD: \([0-9a-f]*\) .*/\1/p' "$TD/ci" | head -n 1)"
  CI="$(sed -n 's/^SIGNOFF: .* ci=\(.*\) checks=\[.*/\1/p' "$TD/ci" | head -n 1)"
  JOBS="$(sed -n 's/^SIGNOFF: .* jobs=\([^ ]*\).*/\1/p' "$TD/ci" | head -n 1)"
  CHECKS_ROW="$(sed -n 's/^SIGNOFF: .* checks=\[\([^]]*\)\].*/\1/p' "$TD/ci" | head -n 1)"
  [ -n "$CHEAD" ] || instrument "aos-status printed no HEAD row to check the CI head against"
  [ -n "$CI" ] || instrument "aos-status printed no ci= verdict"
  [ -n "$JOBS" ] || instrument "aos-status printed no jobs= count"
  # A partial ABSENT masks whatever stands beside it; the first check that is
  # neither green nor absent is the verdict to route on instead.
  case "$CI" in
    *" ABSENT")
      local c
      for c in $CHECKS_ROW; do
        case "${c#*=}" in SUCCESS|ABSENT|"$c") ;; *) CI="${c%%=*} ${c#*=}"; break ;; esac
      done ;;
  esac
}
# The as-is path runs no CI here: main is gated after the wave.
if [ -n "$BRING_FORWARD" ]; then
step 5 "label $LABEL on $H1 and wait for every check"
# Only when step 2 pushed: `already up-to-date` fired no event, so no run will
# ever appear on this head and the wait would spend its whole bound proving it.
[ -z "$PUSHED" ] || wait_for_push_run "$H1"
label_on
refired=""; retoggled=""; reran=""; arrived=""; elapsed=0; absent_for=0; canceled_for=0
while :; do
  sleep "$POLL_SLEEP"; elapsed=$((elapsed + POLL))
  ci_read
  [ "$CHEAD" = "$H1" ] || stop "the head moved to $CHEAD while waiting on CI for $H1 — a push since the bring-forward"
  case "$CI" in
    SUCCESS)
      case "$JOBS" in n/a|0|*[!0-9]*) stop "every check SUCCESS but the run reports jobs=$JOBS — a zero-job success is not a run" ;; esac
      note "every check SUCCESS on $H1 with jobs=$JOBS after ${elapsed}s"; break ;;
    ABSENT)
      canceled_for=0
      if run_arrived "$H1"; then
        # The label's run exists and waits in the forge's queue: keep the
        # label on and wait for its checks. CI_TIMEOUT bounds this.
        [ -n "$arrived" ] || note "a run on $H1 newer than the label has not started its checks — the event arrived; waiting"
        arrived=1; absent_for=0
      else
        # No run yet. The label wait bounds this, not CI_TIMEOUT, which counts
        # from the run's arrival.
        elapsed=$((elapsed - POLL))
        absent_for=$((absent_for + POLL))
        if [ "$absent_for" -ge "$LABEL_EVENT_WAIT" ]; then
          if [ -z "$refired" ]; then
            note "no run on $H1 ${absent_for}s after labeling — labeled event dropped; re-firing the label once"
            label_retoggle; refired=1; absent_for=0
          else
            instrument "no CI run on $H1 ${absent_for}s after re-firing the label. The cause can be an Actions delay. To recover: add $LABEL by hand and leave it on, wait for a non-skipped run on $H1 to finish green, then run again with --resume"
          fi
        fi
      fi ;;
    *" IN_PROGRESS"|*" QUEUED"|*" PENDING"|*" WAITING"|*" REQUESTED")
      absent_for=0; canceled_for=0 ;;
    *" ABSENT")
      # Every other check is green: the run lost a job. Same once-only repair
      # as a cancellation, and the same exit when it does not take.
      canceled_for=$((canceled_for + POLL))
      if [ "$canceled_for" -ge "$ABSENT_WAIT" ]; then
        if [ -z "$retoggled" ]; then
          note "the checks on $H1 read $CI beside green ones — a lost job is no verdict; re-firing the label once"
          label_retoggle; retoggled=1; absent_for=0; canceled_for=0
        else
          instrument "the checks on $H1 still report $CI after re-firing the label — no verdict; report that head and stop"
        fi
      fi ;;
    *UNORDERED*)
      instrument "which run on $H1 is newest is not decidable ($CI)" ;;
    *CANCELLED*)
      # The forge spells this conclusion with two `l`s.
      #
      # A canceled run is a run that was STOPPED — it never returned a verdict
      # on the code, and there is no sibling that did: the check reads the
      # started-last non-skipped entry, so a run that produced one would have
      # won the sort and this arm would not be here. The repair is the toggle,
      # once. The grace after it is not optional — the re-fired run's own
      # check entries take seconds to appear, and until they do the head still
      # reads the cancellation the toggle was firing at.
      canceled_for=$((canceled_for + POLL))
      if [ -z "$retoggled" ]; then
        note "the checks on $H1 read $CI — a stopped run is no verdict; re-firing the label once"
        label_retoggle; retoggled=1; absent_for=0; canceled_for=0
      elif [ "$canceled_for" -ge "$ABSENT_WAIT" ]; then
        # NOT A REOPEN, for the reason this whole arm exists: a stopped run
        # returned no verdict, so there is nothing to reopen AGAINST — and the
        # tag is what nulls a standing signoff, whatever sentence it carries.
        # The twin case, a run still absent after the re-fire, exits the same
        # way and posts nothing.
        instrument "the checks on $H1 still report $CI after re-firing the label — no verdict; report that head and stop"
      fi ;;
    *)
      if run_unfinished "$H1"; then
        note "a required check is red on $H1 ($CI) but its run is in progress — waiting"
        absent_for=0; canceled_for=0
        [ "$elapsed" -lt "$CI_TIMEOUT" ] || instrument "CI on $H1 still $CI after ${CI_TIMEOUT}s"
        continue
      fi
      if [ -z "$reran" ] && setup_red "$H1"; then
        note "the red on $H1 is a setup step, no suite ran ($SETUP_STEPS) — re-running failed job(s) of run $RED_RUN once"
        gh run rerun "$RED_RUN" --failed >/dev/null 2>"$TD/err" \
          || instrument "cannot re-run the failed job(s) of run $RED_RUN: $(head -n 1 "$TD/err")"
        reran=1; absent_for=0; canceled_for=0
        continue
      fi
      label_off
      STEPS="$(red_steps "$H1")"
      FAILING=""; [ -z "${RED_RUN:-}" ] || FAILING="$(failing_line "$RED_RUN")"
      post reopen "CI red at landing: $CI on $H1${STEPS:+, failed steps: $STEPS}${FAILING:+ ($FAILING)} — label removed; the fix round and re-signoff route through the sweep" --head "$H1"; posted=$?
      stop "CI red on $H1: $CI${STEPS:+, failed steps: $STEPS}; label removed, $(reopened $posted)" ;;
  esac
  [ "$elapsed" -lt "$CI_TIMEOUT" ] || instrument "CI on $H1 still $CI after ${CI_TIMEOUT}s"
done
fi  # the bring-forward path, step 5

# ── 6. merge ─────────────────────────────────────────────────────────────────
# The closing links first: a retarget can drop one, and the merge is the last
# moment a dropped link can be restored rather than found as an open issue.
"$CLOSING" "$PR" "${AOS_BASE_BRANCH:-main}" >"$TD/links" 2>"$TD/links.err"; cl=$?
sed 's/^/        /' "$TD/links"
case "$cl" in
  0) : ;;
  1) stop "closing link(s) missing before the merge: $(sed -n 's/^MISSING //p' "$TD/links") — nothing merged; re-save the PR body, confirm its closing issues, then run again" ;;
  *) instrument "cannot read the closing links before the merge: $(head -n 1 "$TD/links.err")" ;;
esac
step 6 "gh pr merge $PR --merge --match-head-commit $H1"
gh pr merge "$PR" --merge --match-head-commit "$H1" >"$TD/merge.out" 2>"$TD/merge.err"; mg=$?
[ "$mg" -eq 0 ] || note "merge exited $mg: $(head -n 1 "$TD/merge.err") — reading the forge (a 503 can still land it)"

# ── 7. confirm ───────────────────────────────────────────────────────────────
step 7 "confirm on the forge"
gh pr view "$PR" --json state,mergeCommit,closingIssuesReferences > "$TD/after" 2>"$TD/err" \
  || instrument "merged? cannot read PR #$PR afterwards: $(head -n 1 "$TD/err")"
MSTATE="$(jq -r '.state // ""' "$TD/after")"
MSHA="$(jq -r '.mergeCommit.oid // ""' "$TD/after")"
if [ "$MSTATE" != "MERGED" ] || [ -z "$MSHA" ]; then
  [ "$mg" -eq 0 ] && instrument "gh pr merge exited 0 but the forge says state=$MSTATE merge=${MSHA:-none}"
  stop "merge failed (exit $mg) and the forge agrees: state=$MSTATE — $(head -n 1 "$TD/merge.err")"
fi
OPEN=""
for issue in $(jq -r '.closingIssuesReferences[]?.number' "$TD/after"); do
  # GitHub closes a linked issue a few seconds after the merge: read up to 3 times.
  for try in 1 2 3; do
    ist="$(gh issue view "$issue" --json state --jq .state 2>/dev/null)" || ist="unreadable"
    [ "$ist" = "CLOSED" ] || [ "$try" -eq 3 ] && break
    sleep "$ISSUE_WAIT"
  done
  [ "$ist" = "CLOSED" ] || OPEN="${OPEN:+$OPEN }#$issue=$ist"
done
note "MERGED as $MSHA"
# The checkpoint's P0 names a PR that merged with no CI run first (the repo's merge policy).
[ -z "$NOCI" ] || MSHA="$MSHA with no CI run (AOS_MERGE_NOCI_PATHS)"
if [ -n "$OPEN" ]; then
  finish LANDED "merged as $MSHA — WARN closing issue(s) not closed: $OPEN"
fi
finish LANDED "merged as $MSHA; closing issues closed"
