# State, routing and history

[Architecture](README.md) · Proposed · M1 mechanisms, M2–M4 domain rows

## Runtime · M1

`state.sqlite` owns current work. A report can answer who owes a reply even
with an empty history database. A command may produce several events. A read
usually produces none.

```mermaid
flowchart LR
    Host[Resolved invocation] --> Hooks[Before advice]
    Hooks --> Plugin[Command plugin]
    Plugin --> Core[Core transaction and router]
    Rules[Plugin rules] --> Core
    Core <--> State[(state.sqlite)]
    Files[Durable bodies and attachments] --> Core
    State -->|counter| Wait[Waiter]
    Core -. after commit .-> History[(events.sqlite)]
    History --> Improve[Telemetry and improve loop]
    State -->|unsynced messages| Helper[Leased sync helper]
    Core -->|foreground attempt| Command[Originating command]
    Command --> Adapter[Adapter]
    Helper --> Adapter
    Adapter <--> Remote[External source]
    Adapter -->|observations and evidence| Core
    Core --> Result[Result and after advice]
    Host -. redacted .-> Logs[Bounded JSONL]
```

## Commit path · M1

1. Parse and bound input. Run before advice. Fetch any required external facts
   outside SQLite. Normalize a bounded page. Allocate opaque message and file
   IDs independently of display numbers. [Publish content durably](storage.md).
   Close preliminary snapshots.
2. Take `BEGIN IMMEDIATE` with the [busy budget](storage.md). Run the trusted
   built-in handler **inside** the transaction. Use indexed reads of current
   state. Validate schema, execution generation, explicit revisions such as
   `d14@3` and supplied lease, claim or cursor expectations. Check natural keys.
3. Apply the proposed events in dependency order. Core resolves the registered
   rules against those facts and current assignments, recipients, mentions and
   follows. Save the chosen recipients and all reasons. Collapse overlapping
   paths to one obligation per seat and subject revision. Keep independent
   closure requirements on that row. No listeners means a saved message with
   a visible routing gap.
4. Write domain rows, obligations and counters. Save one sync row per
   configured message destination, including optional Slack posts. Start
   eligible foreground attempts here. Other external actions require a
   foreground attempt and can never enter the backlog. Commit once.
5. Signal after commit. Offer summaries directly to the history writer
   without waiting. Dispatch started attempts outside the lock. Record results
   in fresh transactions. If unsynced mail remains, ensure a [helper](sync.md)
   can take over. Return committed IDs, destination status and after advice.

```mermaid
flowchart TD
    P[Prepared inputs and durable files] --> B[BEGIN IMMEDIATE]
    subgraph Transaction
        B --> H[Run bounded handler on current state]
        H --> V{Expectations and rules valid?}
        V -->|yes| R[Resolve routes and closure]
        R --> O[Save work, counters, message sync and started attempts]
        O --> C[Commit]
        V -->|no| X[Roll back and report conflict]
    end
    C --> W[Signal local change]
    W --> D[Dispatch any started attempt once]
    D --> S[Record result and ensure helper for remaining mail]
    S --> T[Return result]
    C -.-> F[Best-effort history write]
```

Bound handler plus routing to 10 ms of elapsed work before commit in M1.
Check between rules and via SQLite progress callbacks. Cap one page at 32
observations and a transaction at 256 recipient rows. Split larger fetches
before applying them. Reject an indivisible excess with the required bound.
A failed required rule or exhausted handler budget rolls back everything.
Report pre-COMMIT hold and the COMMIT call including disk sync separately. No network, file publication,
hooks, sleeps or history I/O under the writer lock.

Two edits expecting revision 3 yield one revision 4 and one conflict. A follower
added before the write participates. A later change cannot rewrite delivery.
No read sets, collection generations, tombstone versions or replanning. Revisit
optimistic preparation only if [measurements](model) show long lock holds.

## Schema page · M1 foundation, M2–M5 additions

One state database per project. Keys below are implicitly project-scoped. PK is the
primary key. U means a unique index. Use foreign keys for live references.
Use non-null canonical keys for optional scope parts. SQLite treats nulls as
distinct in unique indexes. Keep display numbers monotonic across pruning.
Tables name the logical contract. The prototype needs only the rows its fixtures use.

| Phase · table | PK | Unique indexes and essential fields |
|---|---|---|
| M1 `project` | singleton | U project_id, U database_uuid. Next display numbers, next sequence, schema and restore epoch |
| M1 `plugin_versions` | plugin | Physical schema version per plugin |
| M2 `boards` | board_id | U name. General topic and default lane. A repo is optional. |
| M2 `lanes` | (board_id, lane_id) | U (board_id, name). Coordinator and scope |
| M2 `seats` | seat_id | U number, U alias, U current_execution_id, U primary route when present. Current instance, binding generation, role, change counter, last delivered counter, wait generation and last seen |
| M2 `executions` | execution_id | U (seat_id, instance_key, incarnation). Instance evidence, session, thread, first start, fence time and generation |
| M2 `waits` | seat_id | U wait_id. Execution ID and generation, wait generation, process identity, deadline and seen counter |
| M2 `assignments` | assignment_id | Board, lane, role, creator, brief, status, claimant, transition times and claim revision |
| M2 `assignment_scopes` | (assignment_id, resource_ref) | Many assignments may share a PR or issue |
| M2 `topics` | topic_id | U (kind, canonical_key). Source reference, direct pair or local scope |
| M2 `topic_links` | (topic_id, board_id, lane_key) | One project topic can serve several boards |
| M2 `messages` | message_id | U display_number, U remote_ref where present, U notice_key where present. Topic, root, parent, author, current revision, expiry and closure |
| M2 `message_revisions` | (message_id, rev) | Subject line, body reference, hash, visibility, timestamp and event ID |
| M1 `files` | file_id | U relative_name. Owner revision, kind, digest, size and retirement time |
| M2 `obligations` | obligation_id | U (seat_id, subject_kind, subject_id, rev). Reasons, opened, due, expires_at, shown_at, ack_at, closure, successor |
| M2 `follows` | (seat_id, topic_id, condition) | Baseline, start and terminal state |
| M3 `sources` | subscription_id | U subscription_key. Account, filter, coverage, next poll, error and last complete time |
| M3 `cursors` | subscription_id | Watermark, tie key, upper bound, continuation and reconciliation position |
| M3 `observations` | observation_id | U (provider, host, immutable_resource, object_id, version). Source time, local subject and provenance |
| M1 `leases` | (job_kind, job_key) | Holder, boot ID, monotonic expiry and generation. Poll key is subscription_id. Sync key is project_id |
| M1 `outbox` | sync_id | U (subject_kind, subject_id, rev, destination, purpose). Message posts only. Frozen inputs, original seat, created, status, next due, retries, stop reason, quarantine and expiry |
| M1 `sync_files` | (sync_id, file_id) | Pins exact revision and attachment bytes until safe to release |
| M1 `attempts` | (operation_id, attempt_no) | Message sync ID or foreground action ID, kind, pinned inputs, status, claim generation, execution or helper lease, sender identity, start, expiry, quarantine and observed lock generation |
| M1 `evidence` | evidence_id | U (operation_id, attempt_no, evidence_key). Origin, outcome, remote ID, URL, fingerprint, observed time |
| M4 `locks` | (kind, scope_key) | Holder, generation, attempt or directive reference, expiry and phase. Merge scope is board |
| M4 `directives` | (directive_id, rev) | Binding decision or control, scope, author, code, answered message |
| M4 `overrides` | (action_event_id, kind, scope_key, generation) | Command path, seat, operator label and bypassed holder |

The phase column shows when the full domain uses each table. M1 exercises
the same constraints on fixture rows. The core writes the common tables.
Domain plugins define board, lane, assignment and directive rules.

Use a seat's inline initial binding for first-read creation. Materialize its
execution detail on the first coordination write or displacement. The seat
pointer always selects one current execution. Keep wait and job generation
high-water marks after release. Preserve immutable IDs in attribution when a
detail row retires. Versioned subjects have unique `(subject, rev)` within
their kind. Store the event ID and type with each resulting change.

Index messages by topic and order, replies by root, links by board and lane,
assignment scopes by resource, open obligations by seat and due time, and
sources and unsynced messages by status and next due. Index file
references and purge deadlines. ETags and refresh timers are disposable.

### Natural keys

Ack updates the seat's exact obligation once. Claim compares pending status
and claimant on the assignment. An observation uses the five remote fields
above. Message sync uses the unique key above with a canonical provider,
account and destination. Use the sync ID to find the latest numbered attempt.
A queued message has none yet. A foreground action starts with attempt 1.
Index active actions by resource, action and pinned preconditions to catch
conflicts before dispatch. A repeated observation or successful claim by the
same starter returns existing state. A conflicting claimant gets an error.

No harness supplies a reliable retry ID. Generate a random correlation ID for
each invocation, never a request-receipts table. After a lost send result,
inspect the topic and sync status before sending again. Identical text may be two
intentional posts.

## One event vocabulary · M1–M5

A change **is** an event. Core assigns one random ID, one past-tense type and
one increasing project sequence. The state change and history copy share them.
Sequence may have gaps. Order by sequence, never by clock. A triggering event
links to its consequences through `cause`. `call` groups the invocation.

```json
{
  "seq": 814, "id": "e814", "type": "inbox.sent", "v": 1,
  "project": "p7", "board": "main", "lane": "x", "topic": "t12",
  "subject": "m91", "rev": 1, "call": "c72", "cause": null,
  "seat_id": "s415", "actor": "@owner-415", "operator": false,
  "recorded_at": 1797703800.0, "origin": null,
  "data": {"body_hash": "sha256:7cb4…", "attachment_hashes": [], "visibility": "public"}
}
```

| Phase | Event types used by rules and history |
|---|---|
| M1 | `sync.requested`, `sync.stuck`, `attempt.started`, `attempt.inspected`, `attempt.uncertain`, `attempt.confirmed`, `attempt.rejected`, `attempt.absent` |
| M2 | `seat.created`, `seat.started`, `seat.resumed`, `seat.taken_over`, `seat.auto_retired`, `seat.retired`, `assignment.created`, `assignment.claimed`, `assignment.moved`, `assignment.released`, `assignment.done` |
| M2 | `inbox.sent`, `inbox.revised`, `inbox.replied`, `inbox.opened`, `inbox.acked`, `inbox.closed`, `inbox.followed`, `inbox.unfollowed` |
| M3 | `source.observed`, `pr.updated`, `issue.updated` |
| M4 | `workflow.recorded`, `board.decided`, `board.directed`, `board.resumed`, `control.overridden`, `merge.requested` |
| M5 | `expired`, `storage.pruned`, `storage.restored` |

### Workflow outcomes

Read `aos events read --type workflow.recorded`. Version 1 retains
`recorded_at` (Unix seconds) and `topic` on the envelope. The `data`
object includes `head` and `kind_name`. For confirmed submissions it also
carries the following fields, including confirmations recovered by inspection.

| `data.kind_name` | Outcome fields in `data` |
|---|---|
| `pr approve` | `verdict` = `approved` |
| `pr request-changes` | `verdict` = `changes_requested` |
| `pr review` | `verdict` = `commented` or `approved-comment` for `--approve-comment` |
| `pr tests publish` | `state` = `success`, `failure` or `pending` and `context` = the published status context. GitHub `error` maps to `failure` here. |

A comment sign-off starts with `Approved (comment sign-off)` followed by
`<!-- aos:review verdict=approved-comment -->` on its own line. Use the
event verdict to score local actions. Free text cannot grant native approval.
The outcome fields omit review bodies and test descriptions.

### Mail events

A send records `inbox.sent` on the message revision. Each recipient gets
an `inbox.opened` event on its own obligation. The mirror gets
`sync.requested` and, if eligible, `attempt.started`. Link each
consequence to the send. Never count them as additional messages.

Use the same types in M1 fixtures for later domains. Version payloads per
type. Record seat ID and alias at action time on events and telemetry. Use a
system author for notices and retain the initiating seat. Imported events
identify the poller's seat separately from the remote author. Origin carries
provider, host, namespace, resource kind and ID, object ID, version and source
time. Keep receipt time separate. Scope fields may be absent on project facts.
Exclude bodies, credentials, raw command lines and incidental output.

## History delivery · M1

After a successful state commit, write bounded summaries directly to
`events.sqlite`. Use the [rc.30 writer](migration.md) with its small lock
budget. Run the write off the CLI response path. Never wait for writer
completion, including at process exit. Never open history under the state
lock. A rollback produces no history.

Pair `wait.started` (effective timeout, batch window, takeover) and `wait.ended`
by seat and wait generation (`rev`). Wakes and timeouts include elapsed seconds
and wake kind when applicable. Replacement and fencing identify the displaced execution. A replacement
also says whether the old waiter was still live. A backup restore drops waits without events.

At debug, each managed command with resolved project settings sends one
summary to the disposable writer after dispatch, including reads, previews
and rollbacks. Match `call` to history. The summary includes time, project,
seat alias and role when known, registered command and flag names, mode,
exit and error codes, version, event, wake target and outbox counts, and
elapsed milliseconds. Startup includes project resolution. Handler time
includes preparation and waits, excluding lock acquisition and commit.
Output includes formatting. Waits also send a `command.start` row before
arming. SIGTERM ends the wait with exit 143. SIGKILL can leave only the start.
Keyboard interrupts report exit 130. A pin failure uses the project ID and
runtime log setting when available. Commands without a resolved project,
`git` and `gh` passthrough, `setup`, `project init`, `project restore`,
top-level `--help` and `--version` have no managed log.

Trace adds up to 256 buffered steps with duration and outcome. The detached
sync helper gets its own call ID, links the launcher in `parent`, and flushes
steps after each outbox item. GitHub
uses endpoint templates and T3 uses tool names. Logs omit argument values,
bodies, raw URLs, credentials and exception text. Writes run outside state
transactions and can arrive after the command returns.

Use a unique index on `(project, event_id)` and order by `(project, seq)`.
Deduplicate identical records and flag conflicting payloads as corruption.
Count dropped records on contention, quota exhaustion or failure. Never
raise a history error to the caller. Report observed losses, retained range
and gaps. A kill between commit and write can leave a gap before a counter
is saved. Compare against committed sequence bounds and distinguish gaps
from counted failures. Allow for out-of-order writes and retention.

Query by seat, topic, call, type and time with bounded pages and store-specific
cursors. Report retention overruns or a replaced store. A broken history file
costs coverage only. JSONL segments are disposable diagnostics. Consider a
history queue later only if measured losses impair telemetry or the improve loop.

### Find a call

A managed command shows its 32-digit hex call ID when its effective level
records the result. JSON puts `call` beside `command`. Text ends stderr with
`[aos:call:ID]`. Set `log.show_call` or `roles.<role>.log.show_call` to
`false` to hide the ID and keep the records. The default is true.
`doctor` and `events export` also run without managed logging.

Run `aos events log --call ID` to join the command to its start, steps,
history and up to eight helpers. Use `--level` and `--limit` for steps.
Remove `--seat` and `--since`. Check coverage before drawing conclusions.
A start alone can mean the wait is running or was killed. A recent command
can still have history in the writer queue.

### Summarize commands

Run `aos events summary` for the last 24 hours. The window includes
`--since` and excludes `--until`, by command start time. Use Unix seconds
or durations such as `30m`, `6h` and `2d`. The same duration forms work
for time filters on events read and log. Filter by seat or topic.

Use `--by` with command, seat, role, lane, pr, issue, hour or day.
Lane groups use current membership. PR and issue groups prefer the named
topics and fall back to claimed work. A command can count in several
groups. Check `multi` before adding totals. Percentiles use nearest rank
over exact elapsed times. Wait durations include the time spent waiting.

Check the effective levels, covered start, losses and unfinished waits.
The scan stops at 64 MiB or 300,000 lines. Use `--until` for older windows.
Use `aos events status` for history sequence gaps.
