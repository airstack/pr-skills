# Operational fleet event log

**Status:** Draft

**Issues:** #104 (operational log), #179 (Batch 2). Related work includes #174, #141, #105 and #176.

**Tag:** v0.8.0

## Summary

A coordinator needs to know what changed while it was busy. An operator needs to see which lanes
are waiting, how long work takes and whether removing routine status messages saves turns. Record
compact facts once on the primary machine. Read them on existing wakes. Keep decisions, questions,
handoffs, blockers and urgent changes on the existing delivery paths. No new poll, hook or daemon.

Fleet state owns identity and assignments. The inbox owns current instructions, receipts and controls.
Git, GitHub and the board keep their existing authority. An event never grants permission, releases
a hold, proves current head or replaces a required public post. Recheck the source before acting.
A missing event is never proof that something did not happen.

## Storage and activation

Use a private `activity.sqlite` beside `fleet.json`, resolved by the same authority library from all
linked worktrees. Use Python SQLite with bounded lock waits, explicit transactions and durable commits.
A single writer lock order (fleet, then database) covers identity checks and mutations. No network
or subprocess inside these locks. Use short read snapshots. Refuse foreign ownership, links, public
access, corrupt or unknown schema, or a different repository, fleet, epoch or log generation. Bind a
random generation in both database and fleet metadata. Create a private database before recording
the binding. An interrupted start, missing bound database or orphan requires explicit recovery.
Never silently reset it. Document backup and recovery with writers stopped, SQLite backup and
matching authority. On loss, reconcile current work and start a new generation explicitly, with a gap.

Keep `events.sqlite` and its existing shadow contract intact. Its optional observations can be lost,
its collector owns a separate cursor, and deleting those rows would break replay. JSONL rotation
would require separate indexes and atomic cursor storage. SQLite supports indexed queries, stable
snapshots and transactional retention. No dependency on pr-telemetry, transcript parsing or remote
storage. Keep SQL behind one library so a future primary-host transport can run whole operations.

Use `aos-events.py` in pr-protocol/scripts. Operator setup explicitly enables capture on the primary
checkout. Default off with no database creation, extra output or mandatory calls. Status shows
mode, generation, health, retained range and consumer lag. Capture keeps existing delivery. A second
explicit operator step selects one lane for reduced routine relays after its director and coordinator
have registered readers and verified a full capture cycle. Show selected lanes. Support more lanes
independently. Removing a lane restores normal delivery immediately. Disabling capture first restores
all relays, preserves history and marks the observation gap on restart. Never infer consent to
change delivery from telemetry registration. Publish active mode and the seat's instructions through
the protocol loader, including recovery. Recheck current mode on each read and checkpoint so an old
brief cannot keep suppressing messages. Upgrade participating writers together before activation.
No migration for an existing fleet with the feature off.

## Facts and delivery

Version each row. Use a strictly increasing SQLite sequence that survives deleting every row,
UTC observation time, stable event ID, kind, source, full seat and execution IDs, skill and lane
at observation, typed subject (board, PR or issue), and applicable head, comment ID, action,
reason code or correlation ID. Store fleet, epoch, repository and generation in the envelope or
immutable log header. Keep PR and issue namespaces distinct. Index sequence and common filtered
queries. Deduplicate retries by stable source identity within the generation, including after prune.
Keep minimal deduplication keys when deleting detail. Refuse conflicting payloads for a reused key.
Bound the encoded event to 4 KiB. Validate fields and enums. Never copy message bodies, prompts,
tokens, raw errors, absolute paths, hostnames or native thread/session IDs. Use links by numeric
reference. No arbitrary free text. Local data can still be sensitive.

First release producers and limits for #104

- Record seat execution starts and ends from successful fleet transitions. Attribute an end to
  the execution that ended. Do not require it to still be active. Ignore unrelated state writes.
- Record verified tag actions after comment round trip and verified landings after merge confirmation,
  independently of shadow mode. Preserve existing stdout, result and telemetry. Include board reports
  as board facts. Do not infer a PR from a board number. Skip unverified writes.
- Record merge-turn acquisition and release, including PR or lane when known. Count actual transitions
  once. Renewals and empty polls are not acquisitions. Preserve safe release during pause or log failure.
- A bound seat may `emit` a structured checkpoint with a stable caller key and a small status enum
  (working, waiting, blocked, done), restricted to its assignment. Derive actor and scope from the
  binding. Refuse stale executions and spoofed work. Manual input cannot forge verified facts.
  A blocked checkpoint still needs direct escalation. Do not add a checkpoint for every action.
- Defer sweep diffs, issue claims outside tagged acts, optional hook signals, direct rulings and
  watcher delivery. Keep #104 open for remaining producers and live evidence.

The log and external actions cannot commit atomically. Warn on failed append after a completed
action. Never repeat the action or turn its success into failure. Show known gaps on status and
reports when writable. A process can die before recording even a gap. Reconcile against authority
on recovery and periodically at existing checkpoints. Never suppress a required message based on
expected automatic capture. Only an explicitly confirmed checkpoint may replace a redundant
informational status copy, for a selected lane with healthy readers and current binding. Require
a fresh result for that send. On uncertainty use existing delivery. Preserve required board reports,
urgent wakes, work completion needed to unblock a parent and all existing controls. Pauses allow
reads and safe cleanup. Do not add sends where the current protocol already omits them.

## Reading and managing the fleet

- A bound director reads fleet facts. A bound coordinator reads its lane, or its own work for
  standalone operation. Keep other roles on current instructions. Derive scope from state, never
  from a caller-supplied role. Register durable readers by seat and scope. A new execution of the
  same seat resumes its cursor. A replacement seat starts at the retained floor with explicit
  handoff and reconciliation. A changed scope cannot inherit a different cursor.
- `read` returns a compact bounded page in ascending sequence and a mark tied to reader, scope,
  generation, current execution and previous cursor. Display truncation and continuation.
  Reading never acknowledges. After processing, `ack` advances only through that issued page
  with compare-and-set. Reject fabricated, stale, cross-reader and out-of-range marks. A crash
  before ack redelivers. Concurrent appends cannot be skipped. Advance over irrelevant rows only
  through a verified scan boundary. No filtered or summary query moves a reader.
- Show pending work on existing wakes without rereading full history. Surface reader lag, latest
  checkpoint and age per lane, and blocked or waiting reports as last observed. Never label a seat
  dead based on silence. Bound default output and provide pagination. Support an explicit operator
  retirement of a reader only after disabling affected relay suppression and confirming handoff.
  No timeout-based retirement.
- Operator commands use the local trusted checkout. Document the trust boundary. Seat commands
  enforce active binding. Local filesystem access is not a security boundary between agents
  sharing an OS user. Use exit 0 for success including empty reads, 1 for refusal and 2 for
  instrumentation failures. Fail closed on uncertainty about delivery. Keep existing safe paths.

## Improvement loop and retention

Provide machine-readable versioned JSON or JSONL alongside compact output. Include log identity,
requested and observed range, high-water mark, retention floor, gaps and unknown values. Support
bounded export with a fixed high-water mark across pages and filters by time, lane, seat, kind, PR
and issue. Detect invalidated continuations. Consumers can join to telemetry by execution and fleet
without copying transcripts. Document reproducible before/after queries and a downstream example.

Report counts by kind and lane, active reporting seats, latest checkpoints, reader backlog and
elapsed times for unambiguous execution or merge-turn pairs. Include sample size and incomplete
pairs. Count confirmed relay substitutions separately from observed transport sends. Never infer
tokens, saved wakes, idle time or throughput improvements from event counts. Use #174 and actual
delivery evidence for comparisons. Surface excluded and missing coverage, including pruned history.

Prune only by explicit operator command. Default to preview. Require a positive minimum age,
a confirmed generation and through-sequence for apply. Recompute eligibility under the write lock.
Delete only a contiguous old prefix bounded by every registered reader's acknowledged cursor,
including paused readers. Never cross an unread row or a recent row even with clock skew. Show the
blocking reader or limit. Update the retained floor in the same transaction. Bound work per call.
Keep the sequence monotonic and expose truncation to exports and new readers. Retain reader and
deduplication metadata. Export or back up before pruning. No scheduled deletion, vacuum in the
write path or edits to the telemetry outbox. SQLite can reuse pages without shrinking the file.

## Rollout and verification

1. Exercise two linked checkouts with concurrent readers and writers, interrupted initialization,
   wrong identity, missing or corrupt files, lock pressure, deduplication, disabled mode, pause,
   stale execution, transfer, pagination, crash before ack and pruning through an empty log.
2. Test real producer entry points with synthetic Git and forge responses. Verify side effects
   happen once even when logging fails. Cover independent telemetry modes, malicious fields,
   redaction, exact filters, unknown durations, stable export, safe retirement and rollback.
3. After a separately approved release, trial llm-wiki-plugins in capture mode first. Compare a
   day with tags, board, merge turns, executions and delivery evidence. Reconcile discrepancies.
   Enable one lane only after verifying both readers, replay and rollback. Stop on missed decisions,
   duplicate actions, unexplained gaps or rising handoff latency. Disable reductions first.
4. Leave Airship unchanged until a separate rollout decision. Compare a week of actual coordinator
   and director sends per landed PR against the baseline with sample sizes and provider coverage.
   No watcher, polling changes, model-policy changes or deployment in this implementation.
