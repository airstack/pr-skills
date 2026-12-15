# Scoped inboxes and fleet controls

**Status:** Accepted

**Issues:** #189 (delivery and controls), #179 (Batch 2). Related work includes #141, #166, #167, #175 and #176.

**Tag:** v0.7.0

## Summary

An Airship implementer waited over 23 minutes to start a queued instruction. A replacement was
already queued before the obsolete work began. A commit clearance nearly ran ahead of a hold.
Even a perfect queue cannot recall work a receiver has started. Store the current instruction
once. Send a short wake. Recheck permission before a consequential action.

Use the existing fleet authority and active execution binding. Keep the GitHub board as the public
record for board acts and keep its cursor separate. A private inbox does not replace a required
board post, ownership check or review. The telemetry outbox is observational. No service, model,
provider hook, remote filesystem or telemetry installation is required.

## Alternatives

Queue cancellation alone races the start of an old turn. A hook-only mailbox cannot wake an
idle seat or cover a harness without hooks. Copying control messages into replacement briefs
depends on the launcher remembering each restriction. Instead, resolve applicable controls at
read and action time and use transport only for latency.

## Scope and ownership

Require exactly one selector per publication or control mutation. Reject even repeated selectors.
A keyed slot is the tuple (selector kind, target, key). Replacement requires the identical tuple
and `--replace` with the current ID. Only action checks can combine PR and issue selectors.

| Selector | Audience |
| --- | --- |
| `--fleet` | All seats of this fleet, including standalone roots |
| `--lane NAME` | Seats with this lane |
| `--pr N`, `--issue N` | Seats with that assignment or tracked reference |
| `--seat ID` | One assignment |

On read take the union of matching slots for the recipient, once per message. No implicit
worktree audience. PR and issue numbers are distinct.
Lane-wide supervision checks only fleet, lane and the supervising seat. A PR pause must not stop
the lane monitor. At assignment check the launcher, the proposed child lane and the child work
targets. At resume check the recipient and the intended work again.
A tracked reference can outlive active work. For action checks use the target PR or issue, plus
fleet, lane and seat. The tracked PR and issue sets are not a mapping.
Pass the complete known issue set with repeated `--issue` alongside `--pr` at check time, including
from the merge helper's verified closing links. Use the issue in the assignment where known.
When no narrower mapping is available include every tracked issue. A missing target pair checks
all tracked work. Do not guess by number or claim narrower coverage on ambiguous links. A seat
handling several PRs can still act on another explicit target. Never infer permission from
absence of a message.

An active director administers this fleet. A coordinator administers its own lane (only in board
mode), its subtree and work assigned to it or its descendants. A standalone root administers its
own work and subtree. Other seats may send transient questions to an active ancestor or reply to
an authorized sender, and read and acknowledge their own mail. No peer inspection. Validate
targets, ancestry, role, scope, execution and fleet under the authority lock. Work scopes are
shared across lanes, so publish only content intended for every matching seat. Reject unknown or
completed direct recipients. A director may inspect history after takeover. These are cooperative
controls for trusted local agents, not isolation from other processes with filesystem access.

## Message contract

Under the installed protocol scripts directory expose the following operations.

```sh
aos-message.py send --seat ID --key brief --body-file brief.md
aos-message.py send --pr 6996 --key ruling --replace 41 "Updated instructions"
aos-message.py send --seat ID --notify-ack "Which check is failing?"
aos-message.py inbox
aos-message.py inbox --all
aos-message.py ack 42 43
aos-message.py list --tree
aos-message.py status 43
aos-message.py status --children --pending
aos-message.py inbox --seat ID
aos-message.py show 43
aos-message.py clear 43
aos-message.py cancel 44
```

- No key means a transient event. Snapshot live recipient seat IDs at send, including assigned
  seats. Reject an empty transient audience. Never replay to later assignments. A keyed message
  persists until replaced or cleared, including for future matching seats. Reserve control keys.
- A positive integer ID increases fleet-wide on each publication, replacement, clear or cancel.
  The ID is also the change revision. Keys identify slots within one scope. Require the current
  ID for replacement, clear and cancellation. Reject stale changes without modifying anything.
  Only the issuer or a superior with scope authority can replace, clear or cancel, even when two
  coordinators administer the same PR.
  Keep an immutable history of sender, execution, scope, key, body, time and supersession.
  A new director can discover IDs, keys and bodies via list, show and recovery.
- Reject empty or oversized bodies. Store multiline text losslessly in private state. Print compact
  headers such as `PR|43|6996|ruling` and indent every body line. Never interpret text as commands,
  flags or headers. Offer machine-readable output. Quiet reads emit nothing. Bound page sizes.
  Order controls first, then ID. Never silently truncate instructions. Show how to continue.
- Return current unacknowledged items. Include active keyed items again on recovery or `--all`.
  A returned item records read for that execution. Observation by a parent, a hook, list or status
  never consumes mail. Read is distinct from explicit acceptance and completion. Ack only named,
  read, still-current IDs as the same execution. Validate the whole batch before writing. Repeated
  acknowledgements are harmless. No blind cursor advance. A transient acknowledged by a seat stays
  acknowledged across continuation. Persistent acknowledgement is per execution. An unread or
  unacknowledged transient survives continuation. Suppress stale bodies on normal reads.
- Make removal visible to seats that saw the old instruction. Deliver a compact cleared or
  cancelled event, without the obsolete body. Revalidate current state before acting. Clearing an
  instruction never grants permission. Repeating a wake must not repeat an operation.
- Status distinguishes pending, read, acknowledged, superseded, cancelled and ended recipients.
  Provide counts and outstanding seats with age. Ordinary acknowledgements generate no turn.
  A requested receipt gives the operator a wake instruction for the sender after ack.
- A verified continuation keeps its seat and inbox. Compaction retains the execution. A replacement
  gets a fresh seat. The launcher inspects the predecessor's outstanding questions and writes one
  fresh brief. No automatic transfer of seat mail, positive grants or old ACKs. Shared restrictions
  apply immediately. A previous execution cannot write after takeover.

## Protected controls

```sh
aos-fleet.py pause --fleet "Owner requested pause"
aos-fleet.py pause --lane platform "Awaiting review"
aos-fleet.py resume --lane platform --id 91
aos-fleet.py hold --pr 6996 --action commit "Awaiting security"
aos-fleet.py release --pr 6996 --action commit --id 103
aos-fleet.py check --pr 6996 --action commit
```

Support all five selectors on pause/resume and hold/release. Use reserved persistent slots for
pause and holds on commit, push, ready or merge. Only the corresponding control command can change
them. A parent restriction always wins. A resume removes exactly the named pause and never a hold.
Refuse duplicate live controls with the existing ID. No implicit expiry, cascading release or GO.
An issuer or its authorized superior may lift a restriction with its exact ID. Only the director
may change fleet scope. Require an explicit owner confirmation flag for fleet resume and a current
owner instruction in the runbook. The flag records attestation, not proof of owner identity.

The protected record is the single source for new pauses. Preserve the legacy director handoff
`paused: yes` as an independent stop during upgrade. Reconcile an old pause before arming. Never let
an old timer, ordinary inbox clear, or stale `paused: no` lift a protected pause. On owner resume
verify routing, reconcile legacy state and live pause IDs, then wake continuing lanes and arm once.
Allow read, ack, handoff, status, control recovery and safe stop while paused. No new work under a
matching pause. Keep controls visible even after acknowledgement at each recovery.

Check pause before dispatch, at monitor entry and on each poll. In the existing opt-in
`aos_events.py commit PR -m MESSAGE`, check pause and commit hold after validation directly
before `git commit`. In `pr-merge-land.sh` check pause and both commit and push holds before
**each** `gh pr update-branch` attempt, including retries. Read the linked issues before this
write. After final verification check pause and merge hold again just before `gh pr merge`.
Keep telemetry optional. Outside those helpers require a seat to run `aos-fleet.py check` just
before each raw commit, push, ready or merge and once before each uninterrupted batch of edits.
Recheck after a new instruction or wait. Preserve unmanaged behavior. A refusal stops that action
and reports the blocking ID. Broken authority is an instrument error, never permission. The check
linearizes at the locked read. A command past that point is in flight.
Do not hold a fleet lock across Git, a hook or a network call. This release does not intercept raw
commands or guarantee recall. Positive approvals still require the existing head, tree and owner
checks. A later grant protocol can enforce atomic local authorization separately.

## Delivery and cost

Return compact wake targets from publication and a way to regenerate outstanding wakes from status.
The caller uses the existing runtime adapter. Publishing to a scope is one state change. Transport
can still require one wake per live receiver. Never send to the old execution or wake a retired
seat. Missing or ambiguous routing leaves the item pending. Retry from state. No dependency on
background workers. Agents check on wake, handoff and before protected work even if a notice is lost.

Under T3 use `mode: auto` for a short inbox notice. Its implicit steer into a running turn is
intentional. Save the returned queued run ID with the target and sender in the handoff. Without
that ID never cancel. Preserve `/compact` and the queued continuation
behind it. Coalesce an already queued equivalent notice. Cancel only the sender's own positively
identified obsolete queued instructions. A lost cancellation race means reread the inbox. Urgent
stops publish first and notify immediately. No blind FIFO replay, explicit steer or per-ack chatter.
Keep the usual single run-end notice. Original data stays in fleet state. Never place a private
thread or environment identifier on the board.

On supported Claude hook events allow a bounded read-only pending hint from a local cache.
The inbox library refreshes the cache after committed changes. A missing cache means no hint.
No process launch, fleet module import or authority lock in the hint path. Do not replace the wake
path based on configuration or a previous hook firing. No hook acknowledges or continues a turn.
Codex lifecycle hooks retain recovery. Defer active hook negotiation, automatic background delivery
and cross-machine transport. Store timestamps for send, first read and ack, plus cancellation and
replacement links. Use private data for latency and obsolete-work analysis. No raw text in telemetry.

## Persistence, rollout and verification

Use a shared library with the existing fleet lock and atomic writes. Keep history out of the hot
seat JSON. Bind private records to fleet identity and epoch. A pristine fleet needs no conversion.
Do not interpret a lost or malformed initialized store as empty. Serialize membership, publication,
inspection and acknowledgement against seat continuation. A crash must preserve the previous or
new complete transaction. Keep current slots, receipts and history in one private SQLite database
and transaction. Create and commit the empty database before recording its identity in fleet.json,
under the fleet lock. Publish nothing until the marker is durable. A database without the marker
or a marker without its matching database stops work for explicit recovery. Hints are disposable.
Refuse ambiguous recovery. No network inside a transaction. Exit 0 for
success, 1 for refusal and 2 for broken input or state. Hooks fail open only as notifications.

Upgrade the participating checkout and rebrief writers together while idle. Check old queues,
legacy pauses, all receivers and unresolved restrictions before enabling delivery. Old binaries
cannot enforce new controls. Before rollback stop writers, reconcile outstanding controls into the
old workflow and preserve private history. Test one lane before widening. No automatic Airship update.

Acceptance covers both sides of every refusal with disposable consumers. Race two replacements,
ack against replace, delayed notifications after cancellation, repeated wake, scope collision,
a lane monitoring A and B while only A is paused, a hold on X linked to A but not B, ambiguous
issue mapping, equal PR and issue numbers, cross-lane replacement refusal, late join,
continuation, new assignment, paused recovery, authority loss,
multiline text, quiet empty reads, observer purity, bounded paging and unauthorized changes.
Verify real loader and monitor paths, final commit and merge checks with fake dependencies,
refusal before update-branch and its retry for pause, commit hold and push hold,
compaction ordering, optional hooks and the distribution budgets. Report live coverage separately.
