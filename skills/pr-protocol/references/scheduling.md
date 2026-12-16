# Scheduling and launch

Run `.aos-pr-skills/aos` from the checkout. Apply these rules to direct work, lanes and standalone queues.

## Admit a request

Run `aos scheduler admit <kind>` with all known `--pr N` and `--issue N` selectors.
Include partial claims and current links. Admission is read-only.

| Request | Kind |
| --- | --- |
| Inspect | `status` |
| Manage a fleet | `director` |
| Run a standalone queue | `queue` |
| Assign work | `item` |
| Explicitly merge an existing PR | `merge` |

On exit 2, report the broken source. On exit 1, explain the required decision. Do not dispatch on either.
On success, follow `ADMIT|`. For `status`, return the overview only.

- `merge` allows the requested standalone workflow. Follow repo policy, check current head,
  approvals, holds and required checks and recheck admission immediately before landing.
  Start no fleet or merger seat for it. A failed check stops the merge.
- `start` lets the addressed skill register with its own loader. Registration rechecks
  exclusivity and reservations under lock. Never retry a refusal as a different root.
- `back` routes to the recorded supervisor. `refer` routes to the director. Give the user
  a paste-ready handoff. On an explicit delivery request use pr-assistant's referral rules.
  An active launch, grant or assignment is never a reason to create a second merger.
- `stop`, conflicting links, ambiguous receivers or an unknown result stop dispatch.
  Ask only about the unresolved choice. A silent seat still reserves its work.

## Allocate work

1. Check the current mandate, inbox and controls. Use {{AOS_DOC_PR_ISSUES}}, "Batching and PR cuts".
   Group compatible issues. Check dependencies and intended files against active work.
   Serialize overlap or name a bottom-first stack. Use `aos pr collisions <pr>...` once
   commits exist. Offload investigations, estimates and nontrivial splits. Never start
   another writer to resolve an overlap. Respect {{AOS_DOC_PR_SEATS}}, "Seats at once".
2. Run `aos models pick review-owner` (add `--pr N` if known). The policy key still
   selects pr-owner. Use [Models](models.md) for a model gap.
3. Run `aos seats assign pr-owner --parent ID --request KEY --model MODEL --effort EFFORT
   --terminal land` with the complete issue set (repeat `--issue N`) and any known `--pr N`.
   For an existing stack give the bottom PR and repeat `--stack-pr N` for each upper PR.
   For narrower authority use `--terminal build` or `--terminal review`. Keep scope, branch,
   stack and permitted terminal action in the brief. Track alone never reserves work.
4. Use Launch below. Brief once with the seat, scope, current phase, terminal action, holds,
   dependencies, policy exceptions, resource limits and handoff references. Explicitly allow
   delegated implementers and independent readers. The PR owner runs the fix loop.
   Resume from the current assignment when the next step changes. No per-round routing.

## Launch

Use `aos scheduler placement ROLE` after assignment. Supply `--nested`, `--parallel`
and `--direct` only for verified capabilities of this launcher and destination.
Use the returned mechanism and route. Unknown capabilities are unavailable. Keep the
logical parent on the assignment even if another seat transports a launch.

- On T3 the director gives coordinators, direct PR owners and designers separate top-level threads.
  Delegate bounded reads, investigations and rulings. Coordinators and work-on-issue delegate owners.
  Each root delegates its merger as a child.
- The PR owner delegates implementation and independent review. Without nesting, send
  one launch request with assignment ID, complete brief, role and route to the nearest
  capable launcher. It starts exactly that child and returns its route or result. Never
  reinterpret the request. If slots run out serialize independent reads. If needed, the
  owner checkpoints and yields its slot before the launcher runs the worker.
- Use the verified private route. For unreachable children or siblings the logical parent
  forwards the same message ID and destination unchanged. Recheck the recipient execution.
  Only the recipient can ack. A relay grants no authority. If delivery fails, holds still apply.
  Stop with the missing capability when no safe route or independent identity exists.
- Use the assignment request ID for retries. Journal external operations as below.
  Keep task IDs and thread routes private. Never duplicate automatic completion.

## Effects

For managed work, `aos events commit`, `aos tag`, draft creation through
`aos claim-issue` and managed updates and merges through `aos merge land`
journal their own effects. Never wrap them twice. Standalone `ADMIT|merge` needs
no journal or seat. Never bypass a managed landing grant with a raw merge.

For raw commit, push, ready, launch, cancel, monitor and wake operations, include
`aos effects prepare KIND TARGET --revision REV --round N --payload HASH`
before the action in the same tool call. Use a stable destination, expected head
or order revision and a digest of the complete request. Add `--pr N` where known.
Only exit 0 with `EFFECT|ID` permits the attempt after authority and control checks.
Record the actual result with `aos effects reconcile ID --outcome done --receipt REF`
in the same call or on receipt of the harness result. Never spend a turn only logging.

After loss inspect `aos effects pending` (add `--seat ID` for a child). Verify
the exact receiver, task, queue, Git ancestry or remote forge state. Use
`--outcome absent` only with evidence that the action never happened. Retry the same
key only while still authorized. On uncertainty stop that action and escalate once.

## Resume supervision

After compaction, replacement or loss, freeze dispatch for affected assignments.
Verify each owner and dependent task against its recorded route and current execution.
Check the journal, controls, forge and pending cleanup. Reattach verified survivors.
For lost workers verify shutdown including monitors and queued wakes, fence the old
execution, then continue the same seat using the install guide's Restart procedure.
After fencing or verifying a survivor, run
`aos scheduler recover --owner ID --execution ID --reconciled` for the current owner
execution under the new supervisor. Never certify a partial reconciliation.
Every owner starts with `aos scheduler next` on durable state. A handoff can add context
but can be missing. Never resume a dead task or silently promote a child to a thread.
After early settlement finish outstanding cleanup and the final report exactly once.

## Review classification

When a plan needs a policy decision, the PR owner, its supervising coordinator or the assignment root can run
`aos review status --pr N --head SHA`. Check before repeating a request or after a missed wake.

- `current` gives the effective class and reader counts. Retry the plan. This is no signoff.
- On `missing` or `stale`, ask the root once for the current inputs. On refusal, verify the assignment and head.
- Only the root runs `aos review classify --pr N --head SHA --class CLASS --reads N --cold N`.
  On `NEXT|wake-owner` on stderr, wake the named PR owner once with the PR and head.
  If the owner has no direct route, forward through its supervisor. An identical retry needs no wake.

## Landing supervisor

Only the assignment's root performs this step. A lane coordinator never claims a merger.
Use `aos board landing show` for inspection. Check current eligibility with
`aos board landing select` on a queue wake, existing monitor or resume. A skipped root
uses `aos board landing ready` when available again. If an earlier sweep skipped your offer,
`select` alone will leave your work queued. Use `ready` once and inspect the returned lease. Never poll per PR.

On T3 a child merge can settle the root. Only pr-work-on-issue may authorize `--settle-ok`
in the dispatch for its final PR when the merge ends the root’s entire arc.
Directors and queues always run `aos thread guard` before claiming on T3.
Work-on-issue runs it too unless it grants that exception.
On `T3|pin`, pin the named root and recheck. Keep the pin until the root runs `done`.
On `GUARD|stop` without a pin, show the owner the line once. Claim nothing until the guard clears.
If the child reports this stop, still confirm shutdown. On a broken guard, stop and alert the owner.

1. Consume only an offer to this root. Verify the ordered grant, affected lanes, linked
   issues, collisions, dependencies and {{AOS_DOC_PR_MERGE}}, "Merge economy". Claim once
   with `aos board landing claim --generation ID --limit N` (one by default). Prefer one batch
   for consecutive eligible PRs under the same grant. Stop at the first other root. Use
   `--drain` only with standing authority. An unanswered offer expires in 60 seconds.
   A refused or late claim launches nothing. Run `aos board landing select` once. If this root
   has the expired offer and no other root is eligible, it gets a fresh generation. Handle your
   own hint here. Forward another root’s hint once. Recheck before claiming the fresh offer.
2. Use only the seat in `LAUNCH|seat|generation|pr|head` with `aos models pick merger` and [Launch](#launch).
   On T3 delegate one child per generation (`OP|start-seat`). Never open a top-level thread as a fallback.
   Record the task ID and child thread ID with the generation. After rotation or a lost reply,
   verify the task (`OP|message-seat`, "Read a seat") and reconcile the lease before another claim.
   For a batch, take the ordered PRs and heads from the claim’s `BATCH|pr|head` lines.
   Include the generation, PRs and heads, issue links, lane and bring-forward
   requirements. Preserve main-red priority. With a live merger use only its current
   queue hint. Never start a replacement because a claimed launch is slow.
3. On completion verify the forge and actual termination. Check the exact task or thread,
   descendants, monitors, outstanding wakes and writes. Without T3 check the harness job
   and returned child ID. No proof means stop and alert the operator. For a lost supervisor
   another queued root may submit that same proof only for shutdown and only
   when the outgoing root receiver is unavailable. Run
   `aos board landing confirm --generation ID --merger ID --execution ID --receiver-disabled --reconciled`.
   Use `--execution none` only for a verified unstarted launch. Forward a returned `WAKE|`
   once. On `RETURN|owner|pr|head` notify that owner. A closed, unmerged PR leaves
   its dependents blocked until their owners reconcile them. Never clear an uncertain launch or write by timeout.
4. Only for an older independent T3 merger, settle its verified thread after successful confirmation
   ([Settle](../runtime/t3.md#opsettle)). Never settle the supervisor or a delegated task.
