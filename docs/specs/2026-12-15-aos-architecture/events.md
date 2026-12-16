# Events, state and recovery

[Design overview](README.md) · [Plugin contracts](plugins.md) · [Event inventory](inventory.md)

## Separate the request from the fact

A command expresses intent. The selected provider decides whether the change
is allowed. It proposes domain events to synchronous subscribers. Only committed
domain changes can trigger publication or domain replay. A failed command can still produce
a diagnostic. A GitHub observation records what a reader saw. It has no inherent
authority to change local policy.

| Class | Examples | Replay into state? |
|---|---|---|
| Domain change | `board.directive.created`, `control.hold.applied` | Yes, with complete authorized transition data |
| External observation | `forge.github.comment.observed` | Only the resulting accepted domain change |
| Delivery and effect | `delivery.requested`, `effect.reconciled` | Restore outstanding obligations and receipts without sending |
| Diagnostic | `cli.completed`, `watch.source.failed` | No |
| Experimental output | `plugin.example.comparison.completed` | No by default |

### What a hook can affect

| Input | Sync veto | Async delivery |
|---|---|---|
| Proposed local domain change | Yes, before commit | Required or best effort after commit |
| External fact, including `pr.review.submitted` | Only the proposed local response can be vetoed | Observe the fact best effort. Bind required work to local acceptance |
| Delivery and effect receipts | Never suppress evidence of a completed action | Observe after recording. Stage follow-up work through a separate authorized command |
| CLI, health or experimental diagnostics | No | Best effort only, independent of history retention |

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
  "from": "local-board",
  "type": "board.directive.created",
  "schema": 1,
  "payload_version": 1,
  "at": "2026-12-16T06:01:40Z",
  "fleet": "example",
  "machine": "dev1",
  "actor": { "seat": "s-example", "execution": "exec-example" },
  "scope": { "board": 7, "lane": "deploy" },
  "data": { "directive": "d-42", "revision": 12 }
}
```

This is a diagnostic view. A reference such as `d-42` alone cannot reconstruct
a deleted directive. A replayable record must contain the necessary approved
data or point to an included checkpoint. Declare incomplete coverage explicitly.

- Use globally unique event IDs such as UUIDs, including for offline producers.
  A local sequence orders commits within one fleet epoch. Never infer causality
  from clocks or assume a global writer across machines.
- The core creates roots only at recognized ingress, such as CLI invocation,
  scheduled work or a new external observation. A root has no parent, its own
  ID as root and depth zero. A plugin must pass the triggering event to emit.
  The core stamps producer, parent, root and depth. Async work retains this
  context across restart and pruning. Preserve additional contributing IDs for
  combined inputs without inventing a second parent.
- Track the handler path for the current causal branch. Refuse a repeated
  subscription on that branch, direct self-delivery and any emission that
  would exceed a configured depth or fan-out limit. Independent branches may reach the same subscriber.
  Detect remote echoes by origin, external revision and operation key even if
  the transport drops the original trace. Keep live guards outside history.
- A sync cycle aborts its mutation. An async cycle stops the offending branch
  and records a bounded diagnostic. Do not send failure diagnostics back through
  the failing hook. An operator can trace the root and each branch, including
  retries, dropped events and missing ancestors.

## One local commit

```mermaid
flowchart TD
    Request[Command or accepted input] --> Prepare[Read remote evidence outside the lock]
    Prepare --> Lock[Acquire fleet writer and verify current revision]
    Lock --> Validate[Domain checks and synchronous hooks]
    Validate -->|Refuse or fail| Abort[Roll back staged changes]
    Validate -->|Allow| Commit[Commit state, wake and required delivery together]
    Abort --> Unlock[Release writer]
    Commit --> Unlock
    Unlock --> History[Append eligible history or signal a gap]
    Commit -. after unlock .-> Async[Drain independent deliveries]
    Async --> Receipt[Record result in a new transaction]
```

The state provider serializes mutations across processes and worktrees. Reads
see committed snapshots. Keep the critical section short. Index by affected
scope. Never scan all past seats, wait for GitHub or run a slow observer under
the lock. A lock timeout refuses the change. Concurrent retries of one operation
must converge on one result. A crash may leave an external outcome unknown.
Reconcile against the destination before repeating it.

History is optional. Do not require atomic commit across two databases. Assign
a monotonic change number and epoch in the state transaction. Group multiple
facts of one commit so a reader can identify an incomplete group. History may
arrive out of order. Compare contiguous coverage with the state high-water mark,
including the last commit. Report gaps even after a crash before append.
Keep only current coverage metadata in state. Do not retain a second history
queue when recording is off. A failure to record history must not turn an
already committed operation into a failed command.

## Two data lifetimes

| State plugin owns | Core event store owns |
|---|---|
| Current seats, authority, assignments, controls and active board | Lifecycle, board changes and past assignments |
| Pending mail, wakes, review plans, decisions, landing leases and unresolved effects | Delivery attempts, previous verdicts, timing and outcomes |
| Current source cursors, required publication work and bounded recovery evidence | Observations, CLI diagnostics and subscriber results |
| Fences and deduplication keys still needed to prevent reuse | Completed details and optional replay data |

Prune retired state by default. Bound retry validity and expire compact deduplication
keys only after their last valid use. A stale request beyond that window must
be refused or reconciled. An elapsed TTL alone cannot prove a pending merge
failed. Retain only the proof still needed for safety. History readers cannot
pin state indefinitely.

### Keep history small and disposable

- Cover every CLI attempt, including reads, help, refusals, failures and unknown
  commands, when recording is enabled. Correlate start and result. Treat missing
  results as unknown. Keep only normalized route, timing, outcome, scope and
  bounded allowlisted metadata. A long `watch` is one invocation. Internal
  polling iterations are counters, not separate CLI calls.
- Record observed GitHub changes once per source revision. Keep aggregate read
  cost and failures. Never copy full API responses, transcripts, tool output,
  raw arguments, private routes or secrets. Expose scope-filtered views. Restrict
  any replay data containing private fleet content to authorized recovery.
- Favor compact relational storage for repeated identifiers and event types.
  Consider binary UUIDs and local integer references. Resolve references again
  for export. Avoid copying ancestor chains and repeated JSON envelopes. Measure
  storage including indexes, temporary files and database journals.
- Support recording off, a short time window, a size ceiling, a free-space reserve
  and explicit prune or clear. Bound payloads and cleanup work. Reclaim actual
  disk space under pressure. Suspend recording before consuming the reserve.
  Surface the gap and resume safely. If the state store itself cannot commit,
  refuse the operation. Never discard live obligations to free space.
- A clear changes the history generation. Old cursors report a reset or gap.
  Slow readers cannot defeat retention. Do not silently substitute a zero
  measurement for missing history.

A reader cursor must include the history generation and reflect append order.
A later append for an earlier state revision must still appear on a subsequent
page or produce an explicit gap. Keep state revision order separate for replay.
Fence pending appends on clear. A writer holding the old generation must not
repopulate a cleared store. Test by delaying revision 12 until after a reader
consumes 13, then repeat with a clear between commit and append.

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

## Reconstruction

State must run with zero retained history. Reconstruction is a separate capability.

1. Start from a verified empty origin or matching checkpoint. Record fleet identity,
   epoch, state revision and compatible plugin versions. A checkpoint is a backup
   artifact, not a third live store.
2. Require complete, ordered groups of replayable transitions to the requested
   revision. Reject missing, conflicting, redacted or unsupported required inputs.
   Collapse exact duplicates. A pruned diagnostic need not invalidate domain replay.
3. Build an isolated candidate using deterministic state transitions. Do not run
   live policy hooks, deliver messages, launch seats, contact GitHub or repeat effects.
   Compare normalized state and outstanding obligations with expected evidence.
4. Preview differences. Require a separate operator decision before replacing
   live state. Reconcile uncertain effects, receivers and authority first.
   Old executions cannot become active by replaying a past binding.

A wipe, recording outage or short retention window can end replay coverage.
Create a new checkpoint to establish a later baseline. A mirror import follows
the [separate import policy](plugins.md#multiple-mirrors-and-import).

## Small integration test

Run a directive command in a disposable fleet. Assert one committed
`board.directive.created`, one pending wake for the target lane, and one
publication per configured required mirror. Check parent IDs and the final
CLI result. Repeat the request with the same key. Expect a second CLI attempt
and no second directive, wake or publication. Repeat with history off and compare
state. Then replay a complete recorded run into an empty fixture and check
the same state without any external calls.
