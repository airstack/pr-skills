# Review and landing

> Historical managed workflow. The scoped CLI replaces the old `pr` routes, including `pr landing`, `pr known-red` and `pr sweep`. For current work use `aos pr status N`, `aos report` and `aos pr merge --help`. See [review policy](scoped-policy.md) and [migration](../migrations/v0.9.0/README.md).

Run `aos pr review --help` and `aos pr landing --help` in the [enrolled
checkout](managed.md). Each role uses its own seat and execution. The
[scheduler](scheduler.md) must have dispatched the assignment, reserved
its PR and linked issues, and observed the current open head. Only a
`land` assignment can enter the queue.

For changes after a read, see [same-head corrections and policy edits](review-cutover.md).

## One review round

1. The root runs `pr review classify` with the owner, exact head, class,
   reader counts and every assigned issue. The GitHub reader checks the
   head and base before and after gathering files, renames, priorities,
   policy and review depth. The resulting classification can raise the
   requested minimums. Use the returned counts and classification ID.
2. The owner runs `pr review plan` with that classification, the implementer,
   one `--reader` per regular reader and one `--cold` per cold reader.
   Supply `--package` for regular readers and `--cold-package` for the
   independent full read. A review-only assignment may omit the implementer.
   Replacements name the prior plan with
   `--previous`. The plan binds reviewer identities, executions and
   package digests. A retired contributor remains ineligible to review.
3. Each reader runs `pr review attest` with its own copy of the package.
   A blocking verdict requires at least one finding. A clean regular
   round wakes the cold readers. A reader who edited code needs a new head. For a body-only fix the same reader can re-read and explicitly resolve the earlier findings.
4. The owner runs `pr review verify` against fresh evidence. For signoff use
   `pr publish signoff` on the same plan. Only `--publish` posts the comment.
   A changed head, destination repository or branch, landing eligibility,
   policy, file list, priority, issue set or meaningful review depth
   invalidates the evidence. Classify again and replace
   the plan before proceeding.

The package reader expects the first line to start with
`# Review package: PR #7 BASE..HEAD` using forty-character commit IDs
and a `## Diff` section. It verifies the header and hashes the bytes.
The provider relies on the trusted package producer for diff completeness.
It does not reconstruct the Git diff from the package.

## Supervise the landing queue

The owner queues a verified head and may repeat `--after PR` to require
other PRs to merge first. Cycles are refused. Withdrawing a prerequisite
does not satisfy it. An unchanged enqueue keeps its place. A new head,
plan or dependency set goes to the tail.

Any root can run `aos pr landing ready --limit 4` to inspect availability.
The queue considers PRs in arrival order and skips work that is held,
stale, missing owner signoff, waiting on a ruling or dependency, or
blocked by the current scheduler snapshot. Refresh the scheduler when
its evidence expires. Ready lists are hints. The claim reads fresh GitHub
inputs and the publication checks still apply.

Run `aos pr landing select --limit 4` to persist an offer and notify the
selected root. Other roots see `other`. An offer names one root execution
and expires in five minutes. This window only covers offer delivery.
The granted merger lease still lasts sixty seconds. The worker reminds the queued roots once
on expiry. Any root can then select again, moving the silent root behind
others. A live grant never rotates this way. Pass the offer's `--ticket`
to claim. A direct claim with no outstanding offer must still take the
first eligible PR.

When the integration branch breaks, the director or operator runs
`aos pr landing incident 42 --active --after-revision 0` with the repair
issue and the revision from `pr landing ready`. Only a PR with that primary
issue and a verified link remains eligible. Clear it with the same issue,
`--clear` and the new revision. The merger checks again before publication.

## One landing

| Actor | Command | Required evidence |
| --- | --- | --- |
| Owner | `pr landing enqueue` | Current verification, plan and primary issue |
| Operator | `pr landing gates` | Explicit approval for configured checks and resolved public history, when present |
| Root | `pr landing guard` | Merger and root execution with current thread clearance |
| Root | `pr landing claim` | Fresh evidence, named merger execution and last generation, initially zero |
| Merger | `pr landing merge` | Plan, head, generation, issues, public owner signoff and live clearance |
| Supervisor | `seat.retire` through the verified shutdown path | Stopped merger execution |
| Root or operator | `pr landing reconcile` | Exact destination head, outcome and lease generation |

Use `--issue` for every assigned issue on each GitHub read. Select the
same primary issue at enqueue. Pass `--after-generation` to claim after
the first grant. Read `pr landing status PR` to inspect the grant. A grant
lasts sixty seconds. A merge needs over twenty seconds of remaining
clearance, lease and observation freshness.

If verification is taking longer, the bound merger can renew a live
grant **before the first merge attempt**. Allow time for a fresh GitHub
read and the local commit before the existing deadline.

```sh
aos pr landing renew 7 --repo org/repo --head HEAD --issue 42 --plan ID \
    --generation 1 --after-renewal 0
```

Use the `renewals` counter from `pr landing status PR`. It starts at zero for
each generation. An intentional renewal resets the window to sixty seconds
and leaves the generation, batch and receiver unchanged. Retry a lost reply
with the **same** counter. That retry returns the time still left. An older
counter, changed queue priority, hold, expired grant or uncertain outcome
stops renewal. Thread clearance and local gate evidence expire separately.
Renewal never changes a head or grants an exception for failing CI.

Without `--publish`, `pr landing merge` checks readiness and performs no
write. With it, the authority records one outstanding effect and moves
the lease to uncertain before one SHA-pinned GitHub merge request. The
merger reads the PR again to verify the repository ID, branch, head and
returned commit. The grant records the receipt and any issues still open.
GitHub can change the base during the request despite the head check.
An unexpected destination or commit leaves the grant unresolved and
blocks advancement. The supervisor must confirm the actual destination
during reconciliation. A transport failure leaves the effect outstanding. Never resubmit it.
Stop the merger, confirm shutdown, then reconcile. An open PR cannot
clear that effect before lease expiry. A mismatched head or ambiguous
destination leaves the grant blocked for investigation. Expiry alone
never frees the grant. The separate `pr landing begin` command is a
simulation step and is unnecessary for publication.

If the merger stops before any attempt, verify its retirement and run
`pr landing release PR --head HEAD --generation N`. This leaves the PR queued
and permits cleanup even if the branch moved. Use `pr landing withdraw` for
the original queued head and plan before replacing or abandoning it.
Once an attempt starts only verified reconciliation can release the grant.

## One delegated merger for several PRs

Pass `--limit N` to **claim** to bound the batch from 1 to 32 (default 1).
Read `pr landing ready` for the claimed batch. It ends at the first eligible
PR of another root. Only the first PR holds a grant.

After a successful merge, the same supervisor may run the following
before expiry, using the previous PR and the **next** PR's assigned issues.

```sh
aos pr landing advance 7 --head HEAD --generation 1 --repo org/repo \
    --next-pr 8 --next-head SHA --next-plan PLAN --issue 42
```

This verifies the previous destination commit and checks the next head,
review and queue order. One transaction confirms the previous effect and
grants a new generation to the same running merger. The batch may shrink.
Each PR requires its own thread clearance and publication checks. A hold,
changed plan, expiry or failed verification leaves the previous grant
in place. If a reply is lost, inspect `pr landing ready` and `pr landing status`
before acting. On a blocked advance or at the end of the batch, stop the
child and use the normal reconciliation procedure.

## Selecting and verifying the landing branch

By default the fleet lands on the repository’s GitHub default branch.
To select another integration branch, set `AOS_BASE_BRANCH="development"`
under `managed.environment` in the default branch’s committed `.aos/config/config.jsonc`.
Only the selected branch can land. Other PRs can still be reviewed using
the default branch policy. A branch cannot select itself through a change
to its own policy file. Changing a PR’s base requires fresh review even
when both branches point to the same commit.

For an approved destination, use that branch’s review and gate policy.
The review package covers the diff from the merge base. The REST and
GraphQL views of the base must both agree with the current target ref.
Recheck the default branch ref too when it selects another branch.
A non-default merge can leave assigned issues open. Keep explicit closing
intent for every assigned issue even if GitHub omits its closing reference.
The merger reports actual issue states after publication.

A mismatch stops landing. A clean PR
can land after an unrelated PR advances the branch. GitHub must still
report `MERGEABLE` and `CLEAN`, with the expected closing intent, signoff,
local gates and no unresolved reviews.

Use string values for these keys under `managed.environment` in the committed `config.jsonc`.
The process environment cannot override this policy.

- With `AOS_MERGE_ASIS_CI="no"` or no setting, a missing head run is
  allowed. With `"yes"`, require successful checks unless every changed
  path matches `AOS_MERGE_NOCI_PATHS`. Include both sides of renames.
  A pattern without a slash matches only a root file. Existing checks
  always have to pass, even for exempt files.
- When a run is required and the base moved, a changed base path that
  overlaps the PR or matches `AOS_MERGE_RISK_PATHS` requires a fresh
  review against the updated base.
- When the base moved and a PR touches `AOS_GENERATED_PATHS` outside
  `AOS_GENERATED_EXCEPT`, refresh the PR if it also changes a generator
  input or if the base gained generated files or inputs. Set
  `AOS_GENERATED_INPUTS` for those input paths. With
  `AOS_GENERATED_MATCH="file"`, only the same generated outputs count.
  Input changes always count. This check is independent of CI exemptions.

Path lists use space-separated case-sensitive globs. A star can match a
slash. A path-dependent check stops at the forge limits of 3,000 PR
files or 300 base changes. The adapter never starts CI, rebases or
updates a branch, even with `AOS_GENERATED_CI="yes"`. With
`AOS_MERGE_CI_START="manual"`, only a human starts a required run.

## Local checks before the grant

Run `pr landing gates` after enqueue and before claim when local checks
or resolved public holds or findings are present. The preview includes
the PR head, trusted base, signoff digest, concrete argument lists and
resolution IDs. Inspect the named commands, PR code and resolution
comments. Only a local operator can accept the preview. This approval
allows the runner to execute PR code. Never approve an untrusted head.

```sh
aos --repo-root . --operator pr landing gates 7 --repo org/repo --head HEAD --issue 42 --plan ID
```

Repeat with `--approve KEY` using that preview's `gate_key`. The adapter
reads the destination again and refuses any change to the plan. The
check result expires in one hour or when the target branch tip changes.
A new attempt immediately invalidates any previous success. Long runs
may require refreshing the scheduler before recording a result.
No watcher runs local commands.

The trusted base's `managed.environment` can set `AOS_VERIFY_CMD` to a
repository-relative executable taking the PR number and head SHA.
It also accepts `just verify-pr` or another single named Just recipe.
It pins the tracked root `justfile` and passes the number and SHA as
separate arguments. The adapter never evaluates shell command strings.
When the configuration sets `AOS_GATE_RUNNER`, commit an allowlist at
`.aos/config/gates.json` in that same base.

```json
{"aos":1,"commands":{"unit":"just test","docs":"just docs"},"required":["unit"]}
```

The runner receives PR number, SHA and each approved command as a
separate argument. The owner can require extra IDs with
`aos pr publish signoff --gate docs`. Raw PR text never supplies commands.
The working tree must be clean, the primary checkout must be at
the trusted base and each executable must match its committed bytes.
Only exit zero with a final `RESULT: OK` or `RESULT: PASS` counts.
An explanation may follow an em dash, as in `RESULT: OK — verified`.
A configured runner with no approved gates stops the landing.

A hold requires a strictly later clear by the same seat and login.
A finding requires a later acknowledgment by the signing owner
naming its numeric ID. Cross-seat clears, ambiguous ordering and
missing evidence stop the merge. An operator must approve even
a fully resolved history because seats may share a GitHub account.
The approval covers the IDs, logins, times and content digests.
An edit requires a new approval.

## Conservative limits

- The reader refuses partial GitHub responses. Classification supports
  up to 3,000 files. Landing reads comments, reviews, review threads,
  commits, closing issues and check contexts in parallel pages of 100.
  Each list may contain up to 1,000 entries. Assignment limits still apply
  to the exact set of linked issues.
- A one-page PR takes one GraphQL query. For longer reads the adapter
  repeats every page in reverse order and compares its full contents,
  including IDs, timestamps, check results and comment bodies. A changed
  head, base, page, duplicate node, short read or inconsistent cursor
  stops publication. Both passes share 30 seconds and each may read up
  to 16 MiB of encoded repository data. Pagination never renews the
  sixty-second grant. A slow or changing PR requires fresh verification.
- The PR body and GitHub closing links must agree with the assigned
  issues. A commit cannot close extra issues. Unresolved threads,
  ambiguous tags, unverified holds or findings, and later discussion
  other than a review release require investigation.
- Only the PR head is a GitHub merge precondition. Policy, base, CI,
  discussion and controls can change between the final read and the
  request. Keep forge protections enabled. The offline fixture covers
  a completed merge and a lost response. Live publication is untested.
