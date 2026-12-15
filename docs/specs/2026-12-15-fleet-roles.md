# Fleet roles and PR ownership

**Status:** Draft

**Issues:** #237 (tracking), #179, #104, #141, #167, #176, #177, #229.

**Tag:** v0.8.0

## Summary

Keep user conversations independent from running work. One root schedules work and owns
landing. A lane is an optional scheduling boundary. One PR owner drives implementation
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

On a subsequent explicit request use fresh authority state, never the status cache.

- With a live director, route even a single item to it. Use a verified private T3
  destination and one request identifier. Quote only the approved instruction and
  scope. This is a referral, never a forged owner message or an unbound inbox write.
  The director verifies the originating user turn in the source thread and current
  scope before accepting. Deduplicate by source thread and user turn across retries
  and rotation. If verification or private routing is unavailable, provide a handoff
  for the owner to deliver in the existing thread. Never grant takeover, resume,
  control removal or an approval by referral. Report sent and accepted separately.
- With no root, hand one item to work-on-issue. For a queue propose a separate
  director thread on T3, or a standalone coordinator on a capable non-T3 harness.
  Launch only with explicit orchestration authority. Keep the chat available.
- With a standalone root, route to that root only within its assignment. Otherwise
  ask for a handoff. With a paused, conflicting, stale or unverifiable root, explain
  the state and stop. Never infer absence from a missing board or a silent receiver.
  A read-only question never prompts a takeover.

The primary checkout's fleet state under the existing fleet lock owns the scheduling
root and active assignments. Use one root per fleet, including standalone work. A
separate unrelated checkout using a different authority cannot coordinate this fleet.
Registration, claiming a work item and replacement each compare the expected prior
state under lock. Concurrent starts yield one winner. A deliberate director invocation
with another incumbent offers contact or explicit takeover, never automatic replacement.
An existing director resumes only its own valid execution. No T3 means no director.

Rotate a director by continuing its logical seat. Fence the previous execution in
the same transaction, reject its future writes and rearm only one watch. Reconcile
previously issued effects before dispatch. A stale read or lost response never proves
that a remote action did not run. Preserve assignments, controls, pending decisions,
merge work and reader positions. Re-read current owner instructions and resolve gaps
before new work. Kill no independent worker just because its supervisor changed.
Transition from a standalone root to a director requires explicit drain and handoff.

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

A delegated ruler with write authority uses a bound pr-ruler seat and a scoped ask.
A reader or recommendation has no such authority. Persist unresolved asks outside the
sidecar. A lost sidecar can be retried after checking for a recorded answer. No
continuing work may rely on a director's disposable child surviving a rotation.
Keep specialist security workflows and their independent reads.

Use the existing model picks. Carry the durable assignment request ID through T3
launch retries. Save the returned route privately. Verify before resending. Never
send a second completion alongside an automatic child completion. Independent
threads need an explicit outcome path. Link work PRs to their responsible work
threads. Do not make the last PR settling retire a scheduler, merger or design
assignment prematurely. Complete required reporting and handoff before settlement.

Use one scheduler implementation for the director's direct queue, lane queues
and a standalone queue. A director may mix direct work and multiple parallel lanes.
No coordinator for one ordinary queue under a director. Only the director uses
board scheduling across lanes. Keep the board optional for direct work. Existing
lane board directives, ownership, pauses and urgent reports remain authoritative.
No fake lane for a direct PR. Without T3, support standalone work and one queue
with the existing harness capabilities. If nested delegation is unavailable, use
the existing parent relay for a typed launch on behalf of the PR owner, preserving
logical parent and independent review. If independence cannot be provided, stop
and name the missing capability. Never self-review to fill a missing reader.

## PR lifecycle

The scheduler owns priority, capacity, dependencies and collision checks. Delegate
source investigation, estimates and nontrivial decomposition to a designer or
assigned worker. Record the intended scope and policy constraints once. Allocate
one owner against an existing PR or a reserved issue set. For a new bug, file an
authorized issue first. The owner opens the draft after scope verification, then
binds its PR number under lock before assigning a writer. On uncertain creation,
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

Only the current root assigns a merger and grants a bounded ordered batch or a
standing policy to drain eligible work. No per-PR root approval wake within that
grant. The director launches one independent merger on demand. Other roots delegate
one. Only one active merger per authority. Keep one shared durable queue under
the fleet lock. A queue entry identifies owner, PR, exact reviewed head, scope,
lane if any, dependencies and order. Enqueue by the assigned owner only, once per
PR and head. Revalidate current owner, permission and evidence before selection.
Supersede an obsolete head. A disconnected merger cannot authorize a replacement.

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
  named owner and designated ask/reply pairs. Tracking a PR grants no new authority.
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

1. Compare v0.7.2 with the installed candidate in disposable fixtures. Check ambiguous
   chat triggers, simultaneous chats, no writes on inspection, verified referral,
   denied impersonation, duplicate starts, director takeover and non-T3 fallback.
2. Exercise standalone build and land, direct plus two lanes, a stack, review-only,
   replacement, paused recovery, receiver loss and unsupported nesting. Verify
   top-level versus delegated launches, task cancellation and parent independence.
3. Replay review, fixes, changed head, missing reader, self-approval, conflicting
   rulings, cold read, CI red and landing recovery. Require negative and positive
   cases. A safe stop cannot replace a required successful action.
4. Race two roots, owners and mergers. Test crash after assignment, lost delivery,
   superseded brief, expired turn, pause between preflight and write, unrelated
   lane, main-red bypass refusal and recovery after an uncertain remote result.
5. In a normal authorized one-fix round, require zero intermediate scheduler relays
   and no duplicate wake, monitor or write. Compare required reads, turns, results
   and overall work against the control. Record automatic harness notices separately.
   Run offline gates and full tests. Live comparisons require separate approval.
6. Land authority and shared tooling first, then role and runtime changes, then
   installation, upgrade and end-to-end evidence. Keep the release blocked until
   all slices work together. No model downgrade, automatic message suppression,
   new background daemon or live fleet operation follows from spec acceptance.

## Alternatives

A single director for every conversation couples questions to operational wakes.
A permanent coordinator for each direct PR duplicates its owner. Keeping a separate
review owner preserves a relay at each fix. Giving every lane a merger recreates
turn contention. Keep independent review and one merge authority while removing
those relays. Separate logical supervision from runtime placement so a director
rotation does not require killing the fleet.
