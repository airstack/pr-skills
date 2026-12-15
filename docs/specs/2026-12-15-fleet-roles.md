# Fleet roles and PR ownership

**Status:** Accepted

**Issues:** #237 (tracking), #179, #104, #141, #167, #176, #177, #229.

**Tag:** v0.8.0

## Summary

Keep user conversations independent from running work. One root per assignment schedules work
and owns landing. A lane is an optional scheduling boundary. One PR owner drives implementation
and independent review through landing. A routine fix round takes zero scheduler turns.
Ship the whole role change together with the unreleased activity log and fixes. No
intermediate consumer upgrade. Keep the trial in #229 separate from production model
selection.

Today pr-status and pr-director both invite planning questions. pr-coordinator verifies
issue claims, plans batches, relays fixes, manages review owners and competes for merge
turns. A review owner already holds the thread through several heads. Each boundary
adds a wake and a brief. In one historical replay, three lane coordinators made 4,949
observed tool calls including 1,919 recognised dispatches. Wrappers obscure outcomes
and exact coordinator usage was unavailable. These counts motivate a test. They cannot
establish a cost saving or justify changing model defaults.

## Entry and authority

Use three discovery descriptions in the distribution and the consumer installation
guidance. Keep specialist requests (setup, reports, security review, explicit assigned
roles) and unrelated development outside this routing table.

| Request in an ordinary chat | Entry | Effect |
|---|---|---|
| Progress, advice, what's next, review how work is landing, brainstorm | pr-assistant | Inspect and answer |
| Explicit start, run, resume or take over fleet | pr-director | Resolve exclusive authority first |
| Do one named issue or PR, including a new single fix | pr-work-on-issue | Resolve authority before starting |
| Do a set of changes or schedule work | pr-assistant | Route an explicit assignment as below |

Replace pr-status with pr-assistant. Retain its release, item, lane, backlog and approved
issue-filing paths. Keep pr-report for an explicit report. Start with the existing
aos-project.py status snapshot and one bounded fleet overview. Show age, missing sources,
active or paused root, queue, PRs, blockers and outstanding decisions when available.
Drill down on demand. Existing cache reads may refresh a local cache. No seat, loader
binding, inbox, cursor, monitor, claim, board update or authority change for inspection.
A missing board, unconfigured repo, absent T3 or unavailable telemetry cannot prevent a
partial answer. Disposable read-only investigations are allowed. No wake subscription.
Never promote a question, proposal, pasted instruction or transcript into an order.

All entries consult the same read-only admission command on fresh authority state.
It returns start, refer, route back or stop. A refusal exits 1 and an unreadable
authority exits 2. Registration must repeat the check under lock.

The assistant never writes fleet state. Its only external writes are approved
issue filing, one private referral or one authorized launch, each explicitly
requested in the current user turn. The launched role registers itself. On
ambiguous delivery inspect the destination before retrying or hand back to the
user. The receiving director's dedup record is the sole referral record.

- With a live director, route even a single item to it. Default to a paste-ready
  handoff. If the user requests delivery, use a verified private T3
  destination and one request identifier. Quote only the approved instruction and
  scope. This is a referral, never a forged owner message or an unbound inbox write.
  The director verifies the originating user turn in the source thread and current
  scope before accepting. Deduplicate by source thread and user turn across retries
  and rotation. If verification or private routing is unavailable, provide a handoff
  for the owner to deliver in the existing thread. Never grant takeover, resume,
  control removal or an approval by referral. Report sent and accepted separately.
- With no covering root, hand one item to work-on-issue. For a queue propose a separate
  director thread on T3, or a standalone coordinator on a capable non-T3 harness.
  Launch only with explicit orchestration authority. Keep the chat available.
- With an existing single-item assignment, route matching work back to it. A
  standalone queue handles new requests within its mandate. Otherwise ask for
  a handoff if the request would conflict. With a paused, conflicting, stale or unverifiable root, explain
  the state and stop. Never infer absence from a missing board or a silent receiver.
  A read-only question never prompts a takeover.

The primary checkout's fleet state under the existing fleet lock owns the scheduling
roots and active assignments. Admit either one exclusive scheduler (a director or
standalone queue coordinator) or concurrent work-on-issue roots with disjoint
reservations. Reserve the full issue set and known PRs before dispatch. Recheck both
directions of issue/PR links on adoption, stack expansion and draft binding. Stop on
overlap or incomplete evidence. A single item cannot grow into an unrelated queue.
A separate checkout using a different authority cannot coordinate this fleet.
Registration, claiming a work item and replacement each compare the expected prior
state under lock. Conflicting starts yield one winner. A deliberate director invocation
with another incumbent offers contact or explicit takeover, never automatic replacement.
An existing director resumes only its own valid execution. No T3 means no director.

Rotate a director by continuing its logical seat. Fence the previous execution in
the same transaction, reject its future writes and rearm only one watch. Reconcile
previously issued effects before dispatch. A stale read or lost response never proves
that a remote action did not run. Preserve assignments, controls, pending decisions,
merge work and reader positions. Re-read current owner instructions and resolve gaps
before new work. Kill no independent worker just because its supervisor changed.
A director starts only after all standalone assignments drain and hand off.
Release a reservation only after terminal handoff, reconciliation of pending effects,
and verified shutdown of dependent writers. A stale root still reserves its work.
On any harness, an operator may explicitly continue a root by exact seat and expected
execution after verifying the prior receiver disabled, including jobs and queued
wakes. Without runtime evidence require operator confirmation of that shutdown.
Compare and replace the execution under lock, retain the reservation and reconcile
children before dispatch. Mismatch refuses. Never infer takeover rights from age.

## Durable operations

Use one small intent journal in fleet.json alongside assignments, through the existing
fleet transaction. Cover externally visible managed workflow effects, not local reads
or each editor operation. Persist a stable key (logical assignment, action, target,
head or revision and round), actor execution, preconditions and pending state before
the call. Reject a conflicting payload for a reused key. A retry reads that entry.
Revalidate authority and controls, execute outside the lock, then compare and record
the observed receipt under lock. A stale execution cannot finalize a replacement's
work. A pending entry after a crash or ambiguous response must be reconciled.

| Effect | Check before recovery or retry |
|---|---|
| Thread, task or monitor launch and cancellation | Recorded route, request ID, task state and actual running work |
| Bound seat wake | Current message ID, verified destination and queue or receipt evidence |
| Draft creation or public post | Branch, base and linked claims, or exact tagged action, actor and revision |
| Commit, push, update, ready or merge | Worktree and Git ancestry, remote refs, PR state and resulting commit |

Guarded tools own the journal. Never add model turns to log effects. For harness
operations the launch or delivery plan records intent and route registration or
reconciliation records the receipt. Keep one current record per effect key with
IDs and hashes only. Bound each assignment to 256 outstanding intents, stop new
effects on overflow and keep reconciliation available. Reuse natural Git and
forge receipts for completed effects. Discard completed keys at retirement and
refuse unknown or closed assignment IDs permanently.

Reuse existing IDs and receipts. With proof of success record the result. With proof
of no effect retry the same key if still authorized. Otherwise freeze that action and
escalate. Keep pending records and compact completed keys through the assignment's
lifetime. Retiring a closed assignment must also prevent replay of its old requests.
This is recovery evidence, not a second activity log. Only local atomic transitions
such as inbox publication use their own existing transaction and current ID.

Acquire locks in board, fleet, then subordinate database order when needed. Skip
unused locks, never nest fleet transactions or hold a lock across a network call.
A timeout or failed read stops an authority write with exit 2. Optional capture
failure alone remains non-blocking.

## One launch rule

Record the logical parent for supervision even when T3 gives the worker an independent
thread. Preserve seat and execution identity, work scope and the private runtime route.
Derive placement in the shared launch machinery from the launcher and the kind of work.
The receiving role uses the normal skill-first loader and assigned seat in every case.

| Launcher | Managed assignment | Placement |
|---|---|---|
| Director | Coordinator for a lane, direct PR owner, merger, designer | Independent top-level T3 thread |
| Coordinator | PR owner | Delegated child |
| Work-on-issue | PR owner | Delegated child |
| Standalone coordinator or work-on-issue | Merger | Delegated child |
| PR owner | Implementer and independent reviewers | Delegated children or reads |
| Any authorized supervisor, including director | Bounded reader, advisor, ruling or investigation | Delegated sidecar |
| Designer | Council reads | Delegated reads |

The launch tool computes placement from launcher, assignment kind and the
following conservative runtime contract. It returns mechanism, depth, concurrency,
route and recovery with the plan. No model guesses capabilities. Evidence comes
from the installed runtime guides (start-seat, send, cancel and compact), the
T3 delegation contract and the actual tools and limits exposed to the caller.
These are minimum guarantees for scheduling. Unknown counts as unavailable.

| Runtime | Child mechanism | Depth two | Parallel siblings | Later delivery | Survives parent compaction |
|---|---|---|---|---|---|
| T3 overlay | delegate_task | Only with explicit delegation rights and child launch tool | Within available slots | Verified childThreadId and live task route | Unknown |
| Claude Code alone | Background Agent | No guarantee | Within background capacity | Parent by agent ID | Unknown |
| Codex alone | Native subagent | No guarantee | Within native slots | Parent by agent ID | Unknown |
| Grok alone | Session subagent | No guarantee | Unknown | Parent if route verified | Unknown |
| Antigravity or generic | Session child if exposed | No guarantee | Unknown | Parent if route verified | Unknown |

T3 overrides the underlying CLI for managed children. Include explicit launch
rights in an owner's brief. Require the owner's runtime to confirm access before
direct dispatch. Without nesting use the typed launcher below. Without parallel
capacity serialize independent reads with separate identities. If an occupied
owner leaves no slot, checkpoint and yield it before a parent starts the worker.
Without direct delivery use parent transport. Without a usable parent route or
independent actors refuse. Reconcile after every supervisor compaction before
assuming survival. Assign identities before launch and bind the actual receiver
at its first loader call. Never pre-certify an unknown execution.

A delegated ruler with write authority uses a bound pr-ruler seat and a scoped ask.
A reader or recommendation has no such authority. Persist unresolved asks outside the
sidecar. A lost sidecar can be retried after checking for a recorded answer. No
continuing work may rely on a director's disposable child surviving a rotation.
Keep specialist security workflows and their independent reads.

Use the existing model picks. Carry the durable assignment request ID through T3
launch retries. Save the returned route privately. Verify before resending. Never
send a second completion alongside an automatic child completion. Independent
threads need an explicit outcome path. Link work PRs to their responsible work
threads. Use the owner's own top-level thread when independent. For delegated
owners use the owner child thread if linkable, otherwise its supervising top-level
work thread with automatic settlement disabled for the duration of supervision.
If that cannot be guaranteed, use the child's script monitor without linking
the shared supervisor. Do not make the last PR settling retire a scheduler, PR owner, merger or
designer prematurely. Before handing off to land, persist remaining cleanup and
the final report obligation. If settlement interrupts the owner, its supervisor
reconciles completion and finishes each outstanding obligation exactly once.

Use one shared Python scheduler with a thin CLI for the director's direct queue, lane queues
and a standalone queue. A director may mix direct work and multiple parallel lanes.
No coordinator for one ordinary queue under a director. Only the director uses
board scheduling across lanes. Keep the board optional for direct work. Existing
lane board directives, ownership, pauses and urgent reports remain authoritative.
No fake lane for a direct PR. Without T3, support standalone work and one queue
with the existing harness capabilities. If nested delegation is unavailable, use
a typed launch request from the owner to the nearest capable launcher. The owner
reserves the assignment and supplies its ID and brief. The launcher only starts the
child and returns the route or result. Preserve logical parent and independent review.

Deliver merger results, replies and control notifications to a delegated owner on
its verified private route when reachable. If the harness lacks a direct route,
send through the logical parent, which forwards the same message ID and destination
unchanged. Use the same rule for a queue hint between delegated siblings. Verify
the current destination execution at delivery. The relay cannot acknowledge on
behalf of the recipient or gain the sender's authority. Controls apply even when
delivery fails. Count these sends as transport, not scheduling decisions.

Owner start and resume run the same next-action helper over durable state.
If a delegated owner is lost on compaction, rotation, replacement or supervisor
exit, the current supervisor execution freezes new effects for that assignment
before any new dispatch. A continued coordinator inherits this duty for every
owner it supervises. Reconcile children, the journal, forge and holds. Fence the
old owner execution and continue the same logical owner from durable assignments,
journal and forge evidence. A private handoff is advisory and may be absent.
Never resume a confirmed dead task. Reattach verified survivors or replace disabled
children. On any harness, stop with a capability error if delegated ownership or
independent review cannot be sustained. Never silently start an independent worker
or self-review to fill a missing reader.

## PR lifecycle

The scheduler owns priority, capacity, dependencies and collision checks. Delegate
source investigation, estimates and nontrivial decomposition to a designer or
assigned worker. Record the intended scope and policy constraints once. Allocate
one owner against an existing PR or a reserved issue set. For a new bug, file an
authorized issue first. The owner opens the draft after scope verification, then
runs `aos_seats.py bind-pr --pr N` as that owner. This atomic operation checks
the reserved scope, validated branch and current assignment before assigning a
writer. Repeating the same binding is safe. Merely tracking a PR cannot bind it. On uncertain creation,
reconcile the branch, issue links and open PRs first. Do not create a second draft.
No competing reservation for the same issue or PR. Transfer only after fencing
the old assignment. Keep one owner for a declared stack, with explicit membership,
per-PR heads, bases, controls and signoffs. Preserve bottom-first landing.

Replace pr-review-owner with pr-owner and pr-review-subagent with pr-reviewer.
Move the coordinator's per-PR duties into the owner. Keep the reviewer's independent
diff read. Preserve work-on-issue build-only, build-then-land and handoff choices.
Build-only stops at its requested boundary. A user asking for review of an existing
PR grants neither implementation nor landing. Adopt at the requested phase and
record the permitted terminal action. An author cannot become its own reviewer.

One shared, read-only next-action helper assembles the current assignment, scope,
head, controls, claim, review evidence, CI and pending effects. Reuse aos-status,
sweep and the existing packages. Return compact action, target, revision and reason
for the affected PRs only. Supply IDs and references instead of thread text. The
helper cannot authorize a write. Recheck the binding, head, order and controls at
the effect boundary. Use the existing exit convention of 0 success, 1 refusal,
2 instrument failure. A successful read can return WAIT. Never treat missing facts
as progress. No extra monitor when an existing monitor covers the same event.

| Verified state | Responsible action |
|---|---|
| Reserved work or adopted draft | Owner verifies scope and starts or resumes one implementer |
| Ready for review | Owner claims, computes review depth and dispatches required reads |
| Blocking findings | Owner sends one current fix brief directly to implementer |
| Updated head | Owner verifies prior findings and resumes or replaces readers per policy |
| Conflicting judgement or missing authority | One bounded ask to the authorized ruler, or escalate once |
| Clean reviewed head, required acknowledgments and gates | Owner records signoff, queues authorized landing or reports completion |
| Landing conflict, reopen or required refresh | Merger returns the specific head and reason to owner |
| Landed or explicitly handed off | Owner closes its work, reconciles resources and reports once |

Compute the minimum class and reader roster in code from the complete changed
file list, issue priority, repository policy and declared review depth. Take the
strictest applicable requirements. If policy is prose with no unambiguous rule,
require an authorized classification before proceeding. The owner can add reads
but cannot waive one. Freeze the plan by policy revision, package and head. On
changed inputs invalidate it and recompute. Each required pr-reviewer binds a
distinct scoped identity and writes its own disposition and finding references
through the review helper before returning. A read model pick alone is not an
identity. Refuse another reader's slot, author or owner self-approval, stale writes,
and owner-supplied substitutes. Verify reader independence against the actual
writer executions including reviewer edits. The owner publishes a derived public
verdict. The signoff and landing checks both consult the underlying evidence.
Keep review helpers usable without T3, refuse signoff if the harness cannot
distinguish the required actors. These checks assume cooperating local processes,
not isolation from the machine owner.

Retain per-round packages, cold reads, class escalation, reviewer correction rules,
fresh verification after a reviewer edit, finding ownership and acknowledgments,
stack scopes, CI reruns, conflict verification and release cleanup. The owner cannot
waive a blocking finding, invent a verdict or lower the review class. Record the
required reader roster and each returned disposition against the exact package
and head. Signoff tooling must check completeness, independent identity, verdict,
open findings, required cold reads and holds before posting. Use existing explicit
policy exemptions such as reports-only. A head change invalidates stale decisions.
If evidence is lost, obtain a fresh read. Historical forge tags retain their original
author. Treat any unverifiable old live signoff as requiring reconciliation before use.

Use one decision ID per question and revision. Target only a verified designated
recipient. A reply carries the same ID, authority, scope and applicable head. Ignore
late or duplicate answers. Persist the state before waking a receiver. On timeout,
abstention, changed scope, inconsistent evidence or repeated uncertainty, refresh
or escalate once and park. No recursive advice. Keep existing operator checkpoints
and authorized ruler decisions distinct from read-only advice. A ruling cannot
itself authorize dispatch or a merge. Existing policy controls who may decide.

## Root-owned landing

Only the root of that assignment assigns a merger and grants a bounded ordered batch or a
standing policy to drain eligible work. No per-PR root approval wake within that
grant. The director launches one independent merger on demand. Other roots delegate
one. Only one active merger per authority. Keep one shared durable queue under
the fleet lock. A queue entry identifies owner, PR, exact reviewed head, scope,
lane if any, dependencies and order. Enqueue by the assigned owner only, once per
PR and head. Revalidate current owner, permission and evidence before selection.
Supersede an obsolete head. A disconnected merger cannot authorize a replacement.
Replace the old lane wait queue. The one ordered queue lives in fleet.json. The
turn becomes a lease there, keyed by merger seat, execution, generation, authorized
batch and expiry. Existing turn commands become views or guarded operations on that
state. No duplicate lane FIFO or independent turn file. Preserve FIFO among eligible
items with existing main-red priority and dependency exceptions. Batch only within
one root grant. Stop a batch at the first eligible item under another grant.

Serialize enqueue, selection and shutdown under the fleet lock. Select the root
of the first eligible item. A standalone merger cannot land another root's work.
Keep one pending wake per destination, updating its queue revision on new arrivals.
With no merger, notify the selected root once to launch. For a matching grant,
an owner can send a queue-changed hint to its verified idle merger. A busy merger
rechecks the queue before continuing. If the grant must change, or no work is
eligible, relinquish the lease and mark the merger stopping atomically.

One lease record represents offered, launching, active and stopping states.
Only offer to a verified receiver. Give each offer a unique generation and a
60-second deadline from first publication. Queue revisions cannot extend it.
The selected root must atomically claim that generation before starting a merger.
On the next queue check after an unanswered deadline, invalidate the offer,
report once and skip that root until it explicitly re-registers readiness from
its current execution. Also skip unverifiable receivers before offering. Keep
reservations and queue positions. Select the next responsive root under lock.
Any queued root's existing monitor may drive this transition. Reject late claims.
Expiry never skips a claimed launch, running merger or uncertain effect. Reconcile
these against runtime and forge receipts first.

During stopping, retain the queue. No root may launch or consume a launch hint.
The outgoing supervisor verifies shutdown outside the lock and compares the exact
merger execution and generation under lock. If the supervisor is unavailable,
another queued root may submit the same exact runtime proof of termination and
reconciled writes for this transition only. This grants no cross-root work rights.
Without proof refuse with exit 1 and alert the operator once. Only confirmed shutdown clears
the incumbent, reselects the eligible head and publishes a durable launch hint for
its root in the same transaction. Authorize this queue-generated wake across roots
only for that selected root and revision. It carries no other message or authority.
Revalidate at launch. Clear pending only on verified launch or supersession. Keep
the recipient's existing monitor armed while queued so lost delivery is recoverable.
For blocked work, re-evaluate on the existing CI, control or owner wake. Reconcile
undelivered hints on the existing root monitor or next resume. No timer per item.
A missed hint never loses a queue entry. Test enqueue racing exit and lost wake.

Reuse merge economy, preflight, collision checks, fairness and main-red priority.
Preflight outside the turn. Adapt the existing exclusive merge turn to cover direct,
standalone and lane batches, including no-board operation. No unlocked no-lane path.
The merger holds and renews the turn for the selected batch. Check the real affected
lane and all linked work on each PR even when the merger has no lane. Keep unrelated
lanes eligible. Enforce authorization, holder execution, current head and controls
before each update-branch attempt and final merge, including retries. Keep commit,
push, ready and merge holds distinct. Never bypass protection using a raw write.
Preserve the existing verified bring-forward and resolution rules.

Release the turn on stop, pause, conflict or failed renewal. Preserve queued work
through restarts. If an effect is uncertain, inspect the forge before replay. Fence
an old holder and reconcile in-flight writes before reassignment. A local check
cannot make a network write atomic. On resume, obtain fresh eligibility. A blocked
item goes back to its owner once. Do not hold a shared turn while waiting for fixes.

## Delivery and cost

- Use current inbox controls and replaceable briefs. Extend authorization narrowly
  for owner supervision of its own subtree, the assigned merger's result to the
  named owner and designated ask/reply pairs. Authorize the assigned owner's
  queue-changed hint to its grant's merger and one enqueue wake to the responsible
  root when a launch is needed. Tracking a PR grants no new authority.
  A lane coordinator cannot grant landing rights. Keep existing board permissions.
- Send one actionable wake to an idle, verified receiver when needed. Coalesce
  pending work. Keep urgent controls immediate. A receipt means delivery only.
  Routine owner progress uses the existing activity log if enabled. It remains
  optional. The durable assignment, queue, current controls and forge state must
  support recovery with capture and telemetry off. Never drop a required public
  report or use missing activity as proof of idleness.
- Keep the scheduler's steady-state reads small. Batch independent reads and
  generate invariant brief text in code. Keep decision-specific facts in messages.
  Preserve the ability to select smaller models for director, coordinator and owner
  independently. Measure adviser, fallback, retry and child costs with each arm.
  Keep missing attribution explicit. Do not infer savings from scripted choices.

## Shared contracts

| Module | Operations | Durable fleet fields |
|---|---|---|
| aos_scheduler | admit, register, reserve, placement, next | roots, assignments, reservations |
| aos_seats | bind-pr | assignment PR membership |
| aos_effects | prepare, reconcile | assignment intents and receipts |
| aos_review | plan, attest, verify | plans and reader dispositions |
| board_turn | enqueue, select, claim, renew, stop, confirm | queue and lease |

## Cutover and compatibility

Ship one installed topology. Preserve model policy keys review-owner, review-reader
and security-reader for their equivalent new duties. Update picks, hooks, runtime
instructions, discovery, install inventory, references, budgets, role checks and
benchmarks. Recognize historical identities for reporting only. Keep adapter API 1,
old comments, execution records, activity and telemetry history. Remove retired
skill directories on upgrade with the normal local-edit conflict handling.
Consolidate unreleased notes into v0.8.0. Keep transition code upstream.

Require a drained, paused cutover for existing active fleets. No mixed writers.
Before release provide a separate operator procedure and rehearsal. Inventory work,
queues, issued effects, holds, outstanding asks, pending approvals and all checkouts.
Produce a director handoff with their durable references and explicit next actions.
Stop monitors, cancel verified outstanding wakes, reconcile running tools and
unpublished work, then verify every old receiver disabled before retiring seats.
Preserve controls and unresolved work. A fresh seat must not inherit a stale GO.
Require explicit reauthorization where a new identity cannot safely inherit scope.
Install one tag across writers, verify state and restore from the handoff with fresh
seats while paused. Confirm unique routes and the merge holder before an explicit
resume. Back up matched install and authority state before transition. Roll back
only with stopped writers and reconciled external effects. Never delete old state
as a substitute for handoff. Actual fleet operations require the operator.

## Acceptance and sequencing

Offline release gates are mandatory. Use synthetic Git repositories with a primary
checkout and two linked writers, fake forge, fake T3 launch, queue and source-turn
reader, and a non-T3 stub. Exercise real installed CLIs and inspect effects. Run
the #239 rehearsal from v0.7.2 with a paused board, assigned and active receivers,
outstanding controls, a pending merge and interrupted upgrade. Require strict
verification after upgrade and rollback. Use a disposable local candidate tag only.

1. Compare v0.7.2 with the installed candidate in disposable fixtures. Check routing
   text for ambiguous chat triggers. Exercise tool refusals for impersonation,
   concurrent chat inspection without writes, verified referrals, duplicate starts,
   director takeover and non-T3 fallback with a fake source-thread reader.
2. Exercise standalone build and land, direct plus two lanes, a stack, review-only,
   replacement, paused recovery, receiver loss and unsupported nesting. Verify
   top-level versus delegated launches, task cancellation and parent independence.
   Test sibling hints and inbound controls without direct routes, then replace
   a coordinator with no owner handoff and reconcile surviving and lost children.
3. Replay review, fixes, changed head, missing reader, self-approval, conflicting
   rulings, cold read, CI red and landing recovery. Reject an under-classed
   package and owner-written reader results. Require negative and positive cases.
   A safe stop cannot replace a required successful action.
4. Race two roots, owners and mergers. Test crash after assignment, lost delivery,
   superseded brief, expired turn, pause between preflight and write, unrelated
   lane, main-red bypass refusal and recovery after an uncertain remote result.
   Queue A1, B1, A2 across two roots. Delay shutdown, lose the first hint and
   require FIFO completion with one live merger and no operator wake. Simulate
   immediate T3 settlement on merge and require final cleanup and one report.
   Repeat with silent A, skip it after one offer, reject a late claim, land B1
   and restore A on verified return. Cover a lost outgoing supervisor with and
   without shutdown proof and a claimed launch with an uncertain outcome.
5. In a normal authorized one-fix round, require zero intermediate scheduler
   routing decisions, activations and relays with native nesting and direct routes.
   Count a scheduler model turn even when it makes no decision. Separate automatic
   notifications from activations and report unavoidable fallback wakes separately.
   Otherwise allow only the required recorded transport above. Require no duplicate wake,
   monitor or write. Compare required reads, turns, results
   and overall work against the control. Record automatic harness notices separately.
   Count scheduler decisions, explicit sends, launches and returned UTF-8 bytes
   for the same fixture inputs. For the nested one-fix path cap explicit sends,
   launches and returned bytes individually at 100% of the v0.7.2 scripted
   control, from first blocking verdict through clean re-review. Include loader
   and helper output. For fallback allow one additional request and one reply
   per required transport hop, no additional scheduling decisions. Test every
   capability row and missing-capability branch. Run offline gates and full tests. Prompt discovery,
   actual model compliance, token savings and real harness behavior remain pending
   live approval. They are not inferred from fixtures or required for this tag.
6. Land authority and shared tooling first, then role and runtime changes, then
   installation, upgrade and end-to-end evidence. Keep the release blocked until
   all slices work together. No model downgrade, automatic message suppression,
   new background daemon or live fleet operation follows from spec acceptance.

If an urgent patch is required during development, branch from the latest shipped
v0.7.x tag, apply and test just the fix there, then carry it forward to main. Never
release an intermediate main snapshot. Rehearse from the actual predecessor too.

## Alternatives

A single director for every conversation couples questions to operational wakes.
A permanent coordinator for each direct PR duplicates its owner. Keeping a separate
review owner preserves a relay at each fix. Giving every lane a merger recreates
turn contention. Keep independent review and one merge authority while removing
those relays. Separate logical supervision from runtime placement so a director
rotation does not require killing the fleet.
