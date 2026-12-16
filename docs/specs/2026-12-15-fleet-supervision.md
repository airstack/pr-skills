# Stable fleet supervision and seat recovery

**Status:** Accepted

**Issues:** #105 (watch and escalation), #167 (handoff), #177 (next actions), #265 (classification), #179 (release).

**Tag:** v0.9.0

## Summary

Keep the v0.8 roles, parent relationships, assignments, one landing queue and final write gates.
Share expensive reads. Give each seat one way to wait and one way to recover pending work.
Keep judgement with the authorized seat. No new role, model call on a timer or mandatory telemetry service.

Airship missed four directives because a PR sweep saw no PR change. A review also finished
without changing PR state. A sender can forget the wake and a receiver can lose it.
A monitor must reconcile outstanding work on startup, including work that predates its first snapshot.
The initial mixed-version replay cannot establish steady-state cost. Measure efficiency separately in #174.

## Runtime contract

Add `aos watch` under the shared launcher. Keep the existing board watch, PR sweep and switch
usable independently. A director or standalone scheduler supervises one collector per fleet in
the primary checkout. A single-item root can keep using its existing PR monitor without a collector.
No assistant starts a collector. The collector has no provider credentials or authority to post,
classify, dispatch seats, lift a pause or merge. Use the existing read-only forge queries.

- `watch start --shadow` runs in the foreground under the supervisor's background operation.
  Bind to the exact current scheduler execution and hold a nonblocking process lock for the run.
  A second start reports the live generation. Never kill an unverified PID.
- `watch status` is read-only and seatless. Report mode, generation, heartbeat age, last successful
  source reads, oldest outstanding reason, coverage gaps and quiet settings. Never print briefs or routes.
- `watch wait` binds to the exact seat and execution. It checks the local pending set before sleeping
  and after each change. One background exit wakes that harness. A delegated child without background
  support registers its parent as transport. The parent forwards a single pointer unchanged through
  the recorded private route. Only the intended execution can acknowledge. If neither route works,
  report degraded delivery and keep the existing supervisor monitor and manual hint.
- `watch ack TOKEN` accepts the exact delivered batch after reconciliation. A newer version survives an
  old ack. Acknowledging a hint does not acknowledge an inbox message, close a decision or consume an offer.
- `watch stop` fences the generation before shutdown. Only the bound supervisor or a confirmed primary
  operator can change modes. A replacement starts only after lock release and recovery of pending work.
  An expired heartbeat alone never proves termination.

Only a primary operator can run `watch enable --seat ID --execution ID` or
`watch disable --seat ID --execution ID`. Check current binding and supervisor fallback before
enabling. Enable only during an approved pilot or after parity. Disable fences old tokens, restores
the legacy wait, and reconciles pending work before removing the subscription. A successor starts
on fallback. Preserve pending reasons independently of subscription and process generation.

Every supervisor wait includes unacknowledged child batches with no verified waiter or with no
acknowledgment after 120 seconds, even with a healthy collector. Forward the same child token
unchanged. Only the child can consume it. If the supervisor wait is also gone, propagate to
the next supervisor after 120 seconds. The independent switch checks overdue root work even
when the heartbeat is fresh. Use one pending reminder per level and revision with bounded
backoff until verified receipt or explicit reconciliation. Keep the existing manual path for
standalone roots without an independent wake mechanism. They cannot enable managed delivery.

Use a private SQLite database in the fleet state directory for observations, pending batches and
receipts. Bind it to repository, fleet, epoch and generation. Keep the enabled mode and generation in
locked fleet state. No per-checkout override. On missing, mismatched or unreadable enabled storage
report degraded status and restore the existing waits. Never initialize over unexplained state.
The order is board lock, fleet lock, watch database. No network call or sleep under these locks.
Read source snapshots outside the transaction. Recheck generation, assignments, execution and controls
before publishing or consuming a batch. Existing commands remain the only writers of their own state.

## Reconciliation

Read the local control, inbox, classification, decision, effect and landing state every five seconds.
Share one repository sweep across all lanes each minute. Fetch changed board pages and outstanding
PR evidence in bounded batches. Default to 100 records per page, four pages per pass and one active
request per source. Resume from a durable cursor. Rotate sources fairly. Finish a complete snapshot
before inferring absence. Use existing rate limits and honor retry-after. On failure retain pending
work and last good evidence. Retry with exponential backoff from 5 to 300 seconds. Report a source
gap once per outage. No empty or partial response clears work. Treat activity as optional history.

| Source | Pending work and destination |
| --- | --- |
| Private inbox and controls | Current visible message ID or control revision to each authorized receiver. Never expose another seat's text. |
| Board | Verified board ID, comment ID and directive revision to each affected coordinator. Apply global orders to every active lane. Reconcile the predecessor on rotation. |
| Review | Current head and verified signoff or release ID to the assigned owner for eligibility review, even with unchanged PR state. |
| Classification and decisions | Material classification revision or current decision transition to the waiting participant. Ignore identical retries and superseded requests. |
| Landing | Missing enqueue goes to the owner. Unclaimed offer goes to its root. A running merger gets a queue hint only for its grant. Never launch from observation. |
| PR changes | Head, CI, findings, conflicts and disposition to the assigned owner or current merger within its grant. No per-lane duplicate forge fetch. |

Key a pending reason by logical seat, source, subject and source revision. Collapse repeated observations
and replace superseded state. Preserve distinct directives in order. Keep a batch outstanding across
a lost exit, restart or compaction. Include only opaque IDs, bounded reason codes and a token in the
wake. Limit each page to 32 reasons and 4 KiB. Preserve overflow. Atomically claim one waiter per
execution. Redeliver the same unacknowledged token on rearm. Delivery is at least once. Check the
effect journal and source state before acting, including on duplicate native and manual notices.
Never infer a missed board report from silence. Require a verified send and complete board evidence.

On first start seed from the verified lane acknowledgment or handoff watermark per board.
When a watermark is missing, request one bounded reconciliation of unresolved directives from
the scheduler. Do not mark the current tip as read or replay historical writes. Store the
confirmed cursor with the board ID before advancing. Carry unresolved items across rotation.

On pause retain work. Permit control, safety and reconciliation notices while suppressing normal
dispatch. A scoped hold blocks only its action. On resume rescan before waking. Retire obsolete routes,
preserve unresolved obligations for the current supervisor and revalidate recipients before rebinding.
Do not restart a settled seat for completed work. Hooks can hint at pending work. They never own a cursor.

## Stalls and quiet periods

Separate collector health from fleet progress. Write a heartbeat every 15 seconds independently of source reads and backoff. After 60 seconds
without one, waiters exit once to restore fallback supervision. Keep an independent director switch
for loss of the collector itself. It reads seatless status, respects both pause sources and alerts the
supervisor once per outage. A failed check is an error, never proof that no watch exists.

Use `watch quiet on --minutes N`, `quiet off` and `status` with operator or supervisor authority for
changes. Default off. Accept 5–1440 minutes. Count only changed heads, verified findings or verdicts,
completed effects, decision transitions, delivered orders and completed assignments as progress.
Track each seat independently. Activity in another lane never resets its timer.
Use 30 minutes for a stalled seat when fleet quiet alerts are off. Disabling quiet alerts
does not disable delivery recovery or individual stall detection.
Exclude polls, heartbeat, repeated posts, status reads and self-generated alerts. With runnable work
and no recorded wait, escalate one stalled child to its owner, then its scheduler, then the director
or standalone operator. Advance one level after another interval without progress. A quiet fleet
produces one director alert. Coalesce that alert with a stall. Double the interval up to 24 hours
until progress. Exclude paused, terminal and explicitly blocked work. Reconcile on resume.

## Next actions and review authority

Extend the existing read-only `aos next` helper. Keep owner output compatible. A merger may inspect
only the current grant and lease. Return a head, reason and action for the selected item. Use existing
assignment, claim, hold, policy, review, CI and journal evidence. Read the current head twice around
forge queries. Reject stale bindings or scope with exit 1. Return 2 for incomplete or conflicting
evidence. A valid WAIT exits 0. Never issue a write or mutate a queue on a read.

1. Pause, frozen assignment, outstanding effect or uncertain delivery takes precedence over new work.
2. Reconcile a changed head before reusing any proof. Check unresolved findings, editor identity,
   policy revision and required cold reads. A conflict returns the specific item to its owner.
3. A verified release or signoff prompts inspection. Recheck CI, review depth, acknowledgments,
   dependencies and terminal authority at the actual write. Keep standalone explicit merges available.
4. Keep classification of ambiguous prose with the assignment root. Use the existing computed
   minimum for unambiguous inputs. Check classification status before asking again. Owners can add
   independent reads without changing class, findings-only restrictions or cold requirements.
   Recompute on new head, policy, assignment or inputs. Never copy a prior decision across revisions.
   A per-revision grant would consume the same root round trip as classification. Increasing a
   class can also remove a findings-only restriction configured for just the original class.
   Do not add a grant. Reconsider #265 only if a comparable day shows at least ten distinct
   necessary requests and the median delay from request to decision exceeds two minutes.
   Exclude duplicate requests and missed delivery. Insufficient coverage leaves authority unchanged.

## Single-seat handoff

Use the existing supervisor and continuation path. A separate skill would duplicate assignment and
recovery rules. Freeze only the affected assignment and dependent writes under the fleet lock using
expected seat and execution. Preserve controls, readers, journal, obligations and queued work.

Store the phase in locked fleet state keyed by seat and expected execution. The current
logical supervisor initiates and advances the handoff. Only the primary operator may do this
for a root or an unavailable supervisor. The phases are frozen, disabled, bound, reconciled
and complete. Compare the expected phase and current identities under lock at each change.
Retry only the same transition with the same evidence. A failed step keeps the freeze.
All dispatch and write gates for that subtree must check this state, including direct root
actions. Ordinary `continue`, `recover`, `retire` and release refuse while a handoff is open.
Reuse the internal continuation primitive only inside the disabled-to-bound transition.
Allow only the read, cancellation and evidence operations necessary for recovery.

1. Inventory children, outstanding effects, grants, landing lease, review state, pending decisions,
   inbox receipts, waits, schedules and private route. Reconcile external writes against the forge.
   Leave an uncertain effect frozen. A live merger must close or reconcile its lease first.
2. Disable old dispatch, monitors and queued wakes. Require exact receiver shutdown proof or operator
   confirmation. Never treat age, thread settlement or elapsed lease time as proof. Do not resume a
   dead delegated task. Reattach verified survivors and reconcile lost children.
3. Fence the old execution and bind one successor on the same logical seat. Revalidate the model,
   harness capabilities, supervisor and route. Preserve the logical parent ID and authority.
   A supervisor can rotate executions. Changing the logical parent requires a drained cutover.
4. Only the verified successor can attest reconciliation of the bound execution. Only its
   verified supervisor or the primary operator can complete and unfreeze after checking this
   attestation and the obligations again. Keep requester answers. A decision targeting a retired execution
   needs a new revision or escalation. Preserve pending hints but invalidate old delivery tokens.
   A crash resumes at the last durable step. Never reactivate a fenced execution as rollback.

## Rollout and acceptance

Ship shadow evaluation first. Compare with existing waits, without sending or acknowledging hints.
Enable delivery only by explicit operator opt-in after offline parity and an approved pilot. Switch one
receiver at a time. Retain fallback until one comparable week shows no missed work or duplicate writes.
Disable new delivery before resuming legacy waits. Keep receipts through rollback. No live fleet,
provider, control change or consumer upgrade is part of the offline tests.

- Use fake time, forge, delivery and process adapters. Replay four directives across two lanes, a global
  directive, board rotation, unchanged-head review release and signoff, classification retries, same-head
  policy change, expired offers, dropped hints and duplicate completion. Cover idle, busy and restarted
  receivers. Verify one effective action per revision and zero stale writes.
- Exercise partial pages, rate limits, outage recovery, heartbeat-only loops, pause and resume,
  multiple roots, supervisor loss, stale generations, queued child work, missing proof and a crash at
  each handoff step. Attempt legacy recover during freeze, lose a wait exit without rearm,
  and present an old token after rollback. Reject unsolicited merger launches, unsafe takeover and weakened review depth.
- Measure calls, bytes, eligible-to-wake latency, duplicate and missed wakes, escalation and rework by
  role. Publish unknowns separately. Keep timed measurements in #174. A synthetic replay proves ordering
  and safety only. Retain the v0.8 fallback for any unverified runtime.
