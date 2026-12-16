# Scope and build

For an existing PR, skip creation. First confirm its branch, base, issue links and authorized phase.
For review only, assign no writer and allow no reviewer edits.

## Open the draft

1. Read `issue-brief.sh <n>` including comments for each reserved issue. Include folded
   claims from `FOLDED|` lines. Have an independent investigator verify the claims
   against code and history, with a positive control for a negative search (pr-reviewer,
   "Sweep rule"). Request an estimate against {{AOS_DOC_PR_ISSUES}}, "Batching and PR cuts".
   If the premise is wrong, report it. Return splits, new claims and unreserved work
   to the scheduler before dispatch. Name the actual dependencies and collision risks.
2. Write the intended files, scope per issue, swept-tree evidence for test names and
   [the PR plan](../../pr-protocol/SKILL.md#the-pr-plan) to a body file. A batch says
   "batched PR: one scope per issue". Keep closing keywords only on link lines.
   Follow {{AOS_DOC_PR_ISSUES}}, "Parent issues" for a final parent close.
   A parent close needs a reserved link, never a separate scope line.
3. Run `aos-claim-issue.py <n>... --branch pr/<slug> --body-file <file>`. Add
   `--lane <x>` for the assigned lane. Use `--refs` for partial delivery. Follow
   [Issue claims](../../pr-protocol/references/tags.md#issue-claims) for mixed links or a refusal.
   After an uncertain result check branch, linked issues and open PRs before retry.
   For a stack open lowest first. Use `--base <lower branch>` on each higher draft.
4. Bind each draft with `aos_seats.py bind-pr --pr N --branch NAME` and repeat
   `--issue N` for every linked issue. Check the complete scope before assigning a
   writer. A tracked PR alone grants nothing. Add the authorized lane label on adoption.
   A merged or closed PR of yours leaves the reservation then (`released=` on the `BOUND|` line).
   Use `OP|link-pr` for the returned URL (UNSUPPORTED: skip it).
   A delegated owner links its own child thread if linkable. Use the supervising
   work thread only if automatic settlement is disabled for the whole assignment.
   Otherwise use the script watch. Never link the director.

## Build

1. Assign one pr-implementer per draft in a separate worktree with the PR and all issue
   links. Use `aos-models.py pick implementer --pr N` and the prompt in
   [PR implementer prompt](../pr-implementer-prompt.md). Follow [Launch](../../pr-protocol/references/scheduling.md#launch).
   Post `action=assign` with the implementer and your seat. Use the approved test budget.
   Never name an extra suite beyond {{AOS_DOC_TESTING}}, "Test economy".
2. On a stuck start verify the actual task, tree, unpushed work and tests.
   A timeout or quiet turn alone proves nothing.
   On a plan-only result with no push, blocker or running job verify the receiver and
   current brief, then wake that implementer once to execute the step. Stop a failed receiver with `OP|stop-seat`.
   After confirmed shutdown preserve
   local commits and reconcile the branch before replacing a worker. Use a fresh
   receiver for a dead task. Never force-push or discard unpublished work.
3. Check the forge head, scope and ready state. On each stack change run
   `stack-check.sh <bottom> ... <top>`. For `NEXT|<pr>|merge=<branch>`, send
   that implementer the base merge then repeat. Retry `ERROR|moved`. Stop on other errors.
   A build-only assignment ends at the requested handoff. No independent review or
   landing beyond the user's boundary.
