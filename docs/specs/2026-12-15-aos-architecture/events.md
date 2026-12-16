# Events, state and recovery

[Design overview](README.md) · [Plugin contracts](plugins.md) · [Event inventory](inventory.md)

## Separate the request from the fact

A command expresses intent. The selected provider decides whether the change
is allowed. It runs bundled checks on the proposal. Only committed
domain changes can trigger publication. A failed command can still produce
a diagnostic. A GitHub observation records what a reader saw. It has no inherent
authority to change local policy.

History stores diagnostics only. Required work and delivery receipts that
still protect an operation live in state. The dispatcher operates even when
history is disabled. No history consumer can veto or roll back a commit.

### What a hook can affect

| Input | Sync veto | Async delivery |
|---|---|---|
| Proposed local domain change | Yes, before commit | Required or best effort after commit |
| External fact, including `pr.review.submitted` | Only the proposed local response can be vetoed | Observe the fact best effort. Bind required work to local acceptance |
| Delivery and effect receipts | Never suppress evidence of a completed action | Observe after recording. Stage follow-up work through a separate authorized command |
| CLI, health or experimental diagnostics | No | Best effort only, limited to retained history |

A remote observation cannot be undone by a subscriber. If a hook refuses to
import a review, leave its source cursor before that change or atomically save
a pending reconciliation with enough evidence to retry. Verify that the review
remains discoverable after restart even with history off. An explicit decision
to ignore it must identify the authority and source revision.

Use stable lowercase segments, a domain first and a fact last. Reserve public
families for a single contract owner. Authorized providers can implement that
contract interchangeably. Put private extensions under `plugin.<id>.*`. Keep
provider specifics in the source or data fields. Do not put seat IDs, PR numbers,
machine names or versions in event names. Version the envelope and each payload.
Unknown versions must never be applied as trusted state changes.

## Follow one chain

An illustrative event follows. Store stable IDs on the wire even when local
storage uses compact references.

```json
{
  "id": "01940800-0000-7000-8000-000000000003",
  "root_id": "01940800-0000-7000-8000-000000000001",
  "parent_id": "01940800-0000-7000-8000-000000000002",
  "depth": 2,
  "from": "github-board",
  "type": "board.directive.created",
  "schema": 1,
  "payload_version": 1,
  "at": "2026-12-16T06:01:40Z",
  "fleet": "example",
  "epoch": 3,
  "machine_id": "01940800-0000-7000-8000-000000000004",
  "actor": { "seat": "s-example", "execution": "exec-example" },
  "scope": { "board": 7, "lane": "deploy" },
  "data": { "directive": "d-42", "revision": 12 }
}
```

A reference to `d-42` helps trace the change. The event does not contain the
private directive text or enough data to reconstruct it.

- Use globally unique event IDs such as UUIDs, including for offline producers.
  The fleet authority orders state revisions within its epoch. A diagnostic
  sequence orders appends on one producer only. Scope diagnostic cursors by
  fleet, epoch and producer. Never order two machines by wall clock.
  Forwarding preserves the original ID and cause. Distinct observations of
  one board order keep their own trace IDs and share one stable order identity.
  Resolve machine aliases for display only.
- The core creates roots only at recognized ingress, such as CLI invocation,
  scheduled work or a new external observation. A root has no parent, its own
  ID as root and depth zero. A plugin must pass the triggering event to emit.
  Carry the same cause through SDK calls, spawned CLI commands and retries.
  A hook invocation with missing or invalid parent context must refuse a
  nested command.
  The core stamps producer, parent, root and depth. Async work retains this
  context across restart and pruning.
- Refuse self-delivery and emissions beyond a bounded depth. Suppress
  repeated effects by operation key. Detect remote echoes by origin,
  destination and revision even if the transport drops the original trace.
  Keep live guards outside history.
- Sync hooks cannot emit events. An async cycle stops the offending branch
  and records a bounded diagnostic. Do not send failure diagnostics back through
  the failing hook. Trace retained branches and flag known missing ancestors.
  The absence of a diagnostic does not prove that a hook never ran.

## One local commit

```mermaid
flowchart TD
    Request[Command or accepted input] --> Prepare[Read snapshot and validate proposal]
    Prepare --> Validate[Pure synchronous checks]
    Validate -->|Refuse| Abort[No mutation]
    Validate -->|Allow| Lock[Acquire writer and recheck preconditions]
    Lock -->|Stale| Reject[Release and refuse or replan]
    Lock -->|Current| Commit[Commit state, wake and required work together]
    Commit --> Unlock[Release writer]
    Unlock --> History[Optional diagnostic append]
    Unlock --> Async[Authorized sender checks required work]
    Async --> Receipt[Record result in a new transaction]
```

The core state manager serializes mutations across processes and worktrees. Reads
see committed snapshots. Keep the critical section short. Index by affected
scope. Never scan all past seats, wait for GitHub or run a slow observer under
the lock. A lock timeout refuses the change. Concurrent retries of one operation
must converge on one result. A crash may leave an external outcome unknown.
Reconcile against the destination before repeating it.

A failed or late append cannot change a command result. A crash can lose
diagnostics. No cross-database commit, history backlog or coverage ledger is
needed. Mark known losses and avoid claiming complete measurements.

## Two data lifetimes

| Core state manager owns | Core event store owns |
|---|---|
| Current seats, authority, assignments, controls, board cursor and subject evidence | Lifecycle and assignment summaries |
| Pending mail, wakes, review plans, decisions, landing leases and unresolved effects | Delivery attempts, previous verdicts, timing and outcomes |
| Current source cursors, required publication work and bounded recovery evidence | Observations, CLI diagnostics and subscriber results |
| Fences and deduplication keys still needed to prevent reuse | Bounded completion summaries |

**Retention follows the work.** Before deleting a retired seat, retain the
minimum identity evidence that `aos_review.independent()` needs for each open
PR or issue. Include retired implementer executions, cold-reader identities,
package and verdict links, author aliases for public tags and landed-PR
suppression keys that prevent redispatch. Test retiring
an implementer, pruning and clearing diagnostics, then attempting to review the
same PR under a new seat. The same independence rule must still refuse.

Expire proof only after the last dependent subject, outstanding effect and
valid retry window are closed. Keep compact fences and duplicate keys through
that point. Never assume an unresolved merge failed because time passed.
If work reopens without enough evidence, require reconciliation before action.

### Retry boundary

Derive duplicate identity inside the domain from fleet, epoch, logical actor,
operation, target, intended revision or round and a normalized input digest.
Use the original intent revision across retries. Exclude invocation ID,
execution ID and wall time. An agent can repeat a released command after
compaction without remembering a token. Recheck the current actor's authority
before returning an outcome or continuing the work.

Record intent before an external write. Return the known result for an
identical retry. Reconcile pending attempts against [destination evidence](plugins.md#evidence-for-external-effects).
Require a distinct domain round or explicit new intent for a deliberate
repeat. If the command cannot distinguish a repeat from a retry, stop for
reconciliation. Never infer a new round from elapsed time.

Publish the retry window. Use authority time only for retention. Keep a
compact per-subject revision or round boundary when pruning receipts.
Reject earlier epochs and retired rounds even after pruning. If the original
revision is unavailable, verify the destination before treating the request
as new. Preserve uncertain effects until resolved. Test lost replies before
and after compaction, pruning and restart with diagnostics disabled.

### Keep history small and disposable

- Cover every CLI attempt, including reads, help, refusals, failures and unknown
  commands, when recording is enabled. Correlate start and result. Treat missing
  results as unknown. Keep only normalized route, timing, outcome, scope and
  bounded allowlisted metadata. A long `watch` is one invocation. Internal
  polling iterations are counters, not separate CLI calls.
- Record observed GitHub changes once per source revision. Keep aggregate read
  cost and failures. Never copy full API responses, transcripts, tool output,
  raw arguments, private routes or secrets. Expose scope-filtered views. Keep full output out of history.
- Favor compact relational storage for repeated identifiers and event types.
  Consider binary UUIDs and local integer references. Resolve references again
  for export. Avoid copying ancestor chains and repeated JSON envelopes. Measure
  storage including indexes, temporary files and database journals.
- Support recording off, a short time window, a size ceiling, a free-space reserve
  and explicit prune or clear. Bound payloads and cleanup work. Reclaim actual
  disk space under pressure. Suspend recording before consuming the reserve.
  Surface the gap and resume safely. If the state store itself cannot commit,
  refuse the operation. Never discard live obligations to free space.
- Invalidate stale cursors on clear or prune. Read in append order even when
  state revisions arrive late. A clear must exclude pending older writes.
  A missing record is never evidence that an action did not happen.

## Operational waits

`aos watch` consumes scoped notifications backed by current obligations.
`aos events read` pages optional history. Their cursors are independent.
Clearing diagnostics cannot strand a waiter. A reconnect can repeat
a hint. Dedupe effects by operation key and acknowledge only the delivered
revision for the verified execution. See [wait recovery](fleet.md#service-lifecycle).

## Telemetry and observers

```mermaid
flowchart LR
    Events[(Core event history)] --> Read[aos events read]
    Read --> Telemetry[pr-telemetry]
    Provider[Provider data outside AOS] --> Telemetry
    Telemetry --> Cache[(Independent measurement cache)]
    Cache --> Reports[Cost and coverage reports]
    Read --> Debug[Trace and offline comparisons]
```

pr-telemetry only reads AOS events through a versioned, paginated CLI contract.
It never opens the underlying store or writes events. It owns transcript analysis
and its own cache. Keep provider transcript data out of both AOS stores.
The core may log a CLI read, but exclude reader diagnostics from that reader's
feed. Fix an upper bound per export so a series of reads cannot chase itself.
No synchronous call to the companion from the writer. A repo may run an optional
async observer to compare alternative decisions without authority to act.

### One read contract

Use `aos events read` for all retained AOS diagnostics. Keep `aos activity`
as a compatibility view while callers migrate. Move its operational wake and
acknowledgment rules to state. Adapt old `events commit` and `events record`
callers to private recording functions, then retire the aliases after checking
external callers. Keep `aos telemetry` for companion registration and reports.
Test adapter API 1 response fields, unknown coverage and failure behavior
before changing readers. The 0.8.x spike files are temporary inputs only.

## Recovery boundary

[Recover operational state](state.md#recovery) from a verified state backup
and external evidence. History can be empty. Do not store checkpoints, private
replay payloads or a second state journal in the events database.

## Small integration test

Run a directive command in a disposable fleet. Assert one committed
`board.directive.created`, one pending wake for the target lane, and one
verified GitHub publication. Check parent IDs and the final
CLI result. Repeat the request with the same key. Expect a second CLI attempt
and no second directive, wake or publication. Repeat with history off and compare
state. Replay synthetic inputs with deterministic time and fake external results
in an isolated fixture. Compare the resulting state without live effects.
