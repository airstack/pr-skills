# Scoped storage, tracing and the improvement loop

**Status:** Accepted

**Issues:** #345 (tracking), #174 (measurement), #105 (supervision), #179 (rollout).

**Tag:** Unscheduled

## Summary

An operator should be able to go from a slow lane to a PR, a reviewer session,
a tool result and the exact internal calls that produced it without writing a
transcript parser. AOS records its work. The existing pr-telemetry readers
observe the agent. A short trace marker joins them where available.

RC20 writes scoped activity separately from managed history. Its adapter can
return historical seats and no event feed while a scoped fleet is busy. Successful
collection alone says little about coverage. The three-lane exercise recorded
518 forge requests across all operations. We could not isolate monitoring cost
or explain individual retries from those counts. See the [rollout tracker](../scoped-rollout.md).

This extends [scoped work](2026-12-17-scoped-work.md) and replaces the storage
and diagnostic choices in the [runtime plan](2026-12-18-scoped-runtime.md)
where they conflict. Observation never authorizes, delays indefinitely or vetoes
work. AOS work requires no registration, binding, agent export or extra turn.
Operators opt clones into companion collection separately.

## 1. The command contract

Each top-level invocation creates one trace before dispatch. Nested commands
such as the ready step of create share that trace. For AOS-owned human output
put one standalone line at the end of the result, including handled errors.

```text
#203 ready for review
Next  Start regular review
[aos:trace:K7m2X9qa]
```

For AOS JSON envelopes, add one top-level field on success and failure.

```json
{"ok":true,"trace":"K7m2X9qa","data":{"pr":203}}
```

Put the footer on stdout for normal text and stderr for handled text errors.
JSON errors retain their existing envelope stream without a text footer.
Preserve the payload, exit code and stream. Emit no duplicate header. A missing
footer is measurable. Do not pollute a pipe to compensate for truncation.
Never annotate native Git or gh stdout **or stderr**, including JSON, failures
and interactive calls. Preserve existing raw, silent, completion and machine
protocol streams. Instrument the execution even when no marker is printed.
Expose the output mode in command metadata so the companion need not maintain
an independent list of passthrough commands.

The alias is six random bytes rendered as eight case-sensitive, unpadded
Base64URL characters. Allocate it under a unique constraint in the local store
and retry collisions within the telemetry time budget. Print only an alias
confirmed stored. A missing database or a failure before initialization can
leave no marker. Never promise that a printed marker implies a complete trace.
Use the full trace ID for interchange. Scope short lookups to the source
database and generation. Never guess across resets, retention or machines.

## 2. From the agent to the trace

### Scoped discovery and private links

Add scoped registration and session discovery to the companion, including
its improvement report. Operators register the primary clone and approved
harness roots once. Discover linked worktrees through the registered clone.
Use the existing source reader's canonical working directory and ownership
checks to select sessions in those checkouts. Require one unambiguous owner.
Separate clones need separate registrations. Report absent, conflicting or
out-of-scope evidence without importing unrelated content. Recheck ownership
on refresh. Keep the managed binding filter only for managed history.
Neither scoped registration nor analysis depends on managed fleet identity.

Extend the Claude and Codex tool-result readers, including T3 framing.
Pair calls and results in memory. Raw call IDs, step IDs and process-keyed
fingerprints stay in memory. Persist a private occurrence locator consisting
of the registered source, existing pseudonymous session key, local transcript
generation, row byte offset and block ordinal. Link it to zero or more full
trace IDs. Keep the generation stable for verified append-only growth.
Invalidate affected locators and re-evaluate on rewrite, replacement or loss
of ownership. Never reattach by offset alone. Retain links only for the
session retention window and restrict access to the local operator. Retrieve
text on demand through the existing reader while the source is available.

### Matching rules

Unwrap recognized transport framing before extraction. Support plain tool
results, Codex output/metadata JSON, chunk and exit headers, T3's two-block
frame and individual command envelopes inside multi-command results.
Top-level means the outer AOS object in each decoded command stream.
Inspect the appropriate stdout and error streams. Do not recursively search
user JSON. Scan the final 4 KiB for complete footer lines independently of
the 1 MiB content cap. Mark possibly truncated streams, including partial
JSON, and never infer absence from an incomplete scan.

Pass call and result timestamps through normalization. Require the invocation
start inside the call-to-result interval with a two-second tolerance at
either end for exact or inferred attribution. Reject stale aliases outside
that interval even after pruning. Missing bounds, suspected clock skew or
competing generations leave the association unconfirmed.

1. Recognize a complete marker line or a top-level trace field in an AOS
   envelope. Ignore arbitrary substrings, nested payload fields and quoted
   examples. Validate candidates against stored traces, command compatibility,
   source, time and available session evidence. A copied marker is a hint.
2. Mark a unique corroborated match exact. Keep competing candidates ambiguous.
   Defer unresolved references until both streams have advanced. Reconcile
   late arrivals and preserve the original evidence for later inspection.
3. Without a marker, use a bounded search by clone, operation, invocation
   interval and session when known. Only a unique compatible candidate may be
   labelled inferred. Leave unknowns unmatched. Never run agent shell text.
4. Reconcile in both directions. List observed AOS traces without transcript
   links and expected invocations without traces. Distinguish passthrough,
   truncation, missing source, pending collection and unexplained gaps where
   evidence permits. Expose candidate links for human or improvement-agent
   grading. Record manual links with provenance, separate from exact matches.

One shell call can run a loop with ten AOS invocations. Count one harness call,
ten distinct roots and each underlying request once. A loop with suppressed
output may leave ten unmatched traces. Preserve those in operational totals.
Do not assign their costs to an agent on timing alone. A directly invoked gh
command can appear only in the transcript. Flag direct Git or gh when wrappers
were expected, repeated failures, successive narrow reads, custom polling and
loops over issues, PRs or references. Show the supporting calls and legitimate
fallbacks for inspection. These are leads, never automatic grades.
Add distinct direct Git and gh categories and bounded literal loop detection
to the companion. Dynamic scripts can remain unknown.

## 3. Storage and ownership

Use the Git common directory's aos/ directory on local disk. Linked worktrees
share it even when their checkout files differ. Resolve it once per process
using the launcher's existing directory helper. Independent clones have
independent stores. Keep policy and machine overrides in the existing
.aos-pr-skills/config location. Expose resolved paths and coverage locally
through `aos events status`.

| Store | Purpose |
|---|---|
| state.sqlite | Scoped observations, refresh ownership, revisions, timers, deliveries, routing, mail and pending write receipts |
| events.sqlite | Bounded queryable traces, spans, events, correlation and loss accounting |
| logs/ | Optional private rotating JSONL diagnostic segments |
| Companion cache | Cross-source joins, usage, historical comparison and cached operational reports |

Keep state transactions independent of observation. Record successful changes
only after commit, with safe object keys and revision transitions. Distinguish
attempts, rejected writes, rollbacks and uncertain external outcomes. Rebuild
public facts from the forge. Disclose lost private routing and pending receipts.
Never repeat an uncertain write to fill a telemetry gap.

### Logical schema

The following is a proposed SQLite layout. INTEGER references are local to
one database. Export stable identities and resolved values. The schema uses
local keys for joins and standard binary IDs for portability.

```sql
CREATE TABLE strings(id INTEGER PRIMARY KEY, value TEXT UNIQUE NOT NULL) STRICT;
CREATE TABLE versions(
  id INTEGER PRIMARY KEY, version TEXT UNIQUE NOT NULL,
  major INTEGER, minor INTEGER, patch INTEGER, stage INTEGER, revision INTEGER
) STRICT;
CREATE TABLE resources(
  id INTEGER PRIMARY KEY, aos_version_id INTEGER NOT NULL,
  skills_version_id INTEGER NOT NULL, event_tag_id INTEGER NOT NULL,
  machine_id INTEGER, policy_hash BLOB, plugin_hash BLOB
) STRICT;
CREATE TABLE contexts(
  id INTEGER PRIMARY KEY, participant_id INTEGER, role_id INTEGER,
  skill_id INTEGER, lane_id INTEGER, harness_id INTEGER,
  session_id INTEGER, worktree_id INTEGER
) STRICT;
CREATE TABLE traces(
  id INTEGER PRIMARY KEY, trace_id BLOB UNIQUE NOT NULL CHECK(length(trace_id)=16),
  alias BLOB UNIQUE NOT NULL CHECK(length(alias)=6),
  resource_id INTEGER NOT NULL, context_id INTEGER,
  operation_id INTEGER NOT NULL, started_us INTEGER NOT NULL,
  duration_us INTEGER, status INTEGER, exit_code INTEGER, last_seen_us INTEGER
) STRICT;
CREATE TABLE spans(
  id INTEGER PRIMARY KEY, trace_key INTEGER NOT NULL,
  span_id BLOB NOT NULL CHECK(length(span_id)=8), parent_span_id BLOB,
  operation_id INTEGER NOT NULL, kind INTEGER NOT NULL,
  started_us INTEGER NOT NULL, duration_us INTEGER,
  status INTEGER, outcome INTEGER, code_id INTEGER,
  input_bytes INTEGER, output_bytes INTEGER, attributes TEXT,
  UNIQUE(trace_key, span_id)
) STRICT;
CREATE TABLE events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, span_key INTEGER NOT NULL,
  at_us INTEGER NOT NULL, type_id INTEGER NOT NULL,
  severity INTEGER NOT NULL, code_id INTEGER, attributes TEXT
) STRICT;
CREATE TABLE trace_work(
  trace_key INTEGER, work_type INTEGER, number INTEGER, relationship INTEGER,
  PRIMARY KEY(trace_key,work_type,number,relationship)
) STRICT, WITHOUT ROWID;
CREATE TABLE changes(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, entity INTEGER NOT NULL,
  entity_key INTEGER NOT NULL, change INTEGER NOT NULL, at_us INTEGER NOT NULL
) STRICT;
```

Use null-safe unique expression indexes on all resource and context fields
when interning them. Reserve zero for missing positive lookup IDs and an
empty blob for missing fixed-length hashes. Change kinds are 1 (upsert)
and 2 (tombstone). A tombstone carries the deleted key and time.

The trace row indexes the invocation. Its one root span has no parent.
Every other span names a parent within that trace. Each event inherits its
span's trace, resource and context. Missing parents from partial capture are
visible. Never fabricate ancestry. Use a view to query version, tag, full IDs
and operation names directly. Keep repository identity, database UUID,
generation, schema version and retention floor in store metadata. Qualify
local event IDs by source and generation. Never reuse exported entity keys
within a generation, including after pruning.

Intern repeated strings and use documented integer enums for kind, severity,
stage, status and outcome. Keep attributes bounded and allowlisted. Add
indexes for time, tag and version, session, operation, work lookup in reverse,
span events and exceptional outcomes. Measure write cost before adding more.
Keep links between separate traces for confirmed causes such as wake delivery.
A shared PR alone establishes association only.

Record PR number, exact revision, issue relations, review kind, scope, phase,
round and verdict on the relevant work or event. Index repeated review facts
in the companion. Separate observation from participation. A fleet report
listing 100 PRs does not make its caller a contributor to all 100.

## 4. Versions and experiment tags

Set `AOS_EVENT_TAG="review-v2"` in the primary checkout's
`.aos-pr-skills/config/pr-skills.local.env`. Resolve the same local override
from linked worktrees. No commit or reinstall is needed. Use a bounded label
of up to 64 letters, digits, dots, underscores or hyphens. Missing means
`default`. Invalid or unreadable overrides produce a diagnostic and an
explicit unknown bucket. Record installed AOS and skills versions separately,
using the same release for both while distributed together. Never infer a
version from the current working branch.

Snapshot at invocation start. Child operations inherit that resource.
A long-running watch starts a linked observation trace each cycle and reloads
the tag there. Count the original watch as one CLI invocation. Record optional
policy and plugin fingerprints to expose drift without copying configuration.

Normalize optional v prefixes and equivalent rc spellings such as
0.9.0rc20 and v0.9.0-rc.20. Keep build and local suffixes for display and
ignore them for ordering. Use alpha=0, beta=1, rc=2 and stable=3.
Use dev plus revision for untagged checkouts and exclude them from ranges.
Filter AOS with `--version` and skills with `--skills-version`.
Compare tuples, never local IDs or version strings. Preserve
unrecognized versions for exact lookup and report exclusions from ranges.
Support `0.9.x` including prereleases and inclusive `0.9.0-rc.19..0.9.0-rc.21`.
Show both versions and the tag in trace, session, PR and comparison reports.

## 5. Timing, logging and propagation

Use [OpenTelemetry trace semantics](https://opentelemetry.io/docs/specs/otel/trace/api/)
and [log correlation](https://opentelemetry.io/docs/specs/otel/logs/data-model/).
Generate nonzero random trace and span IDs. Keep span status separate from
business outcome and process exit. A successful CLI can still defer a merge.
Record UTC microseconds for placement and monotonic durations for elapsed
time. Sort siblings by start time with a stable source-local tie break.
Show overlap explicitly. Never sum parallel child times as wall time or treat
collector arrival order as causality. Null duration means unfinished or lost.
Keep OTLP export in the companion as a future option. No SDK, remote sink or
background service is needed to run AOS.

Provide a small context manager, event emitter and logging facade. For example,

```python
with trace.span("forge.request", kind="client", route=route) as span:
    log.trace("request", params=safe_params)
    response = send()
    span.set(http_status=response.status)
    if response.retryable:
        trace.event("forge.retry_suggested", attempt=attempt)
```

Use an immutable ContextVar value and restore the previous context in finally.
Copy context separately for each executor submission. Propagate W3C traceparent
only to participating child processes and approved plugins. Pass resource
identity alongside it. Reopen database handles in children. Never export
context globally or use it to select credentials. Independent agent calls
start new traces even when they share a PR.

Instrument dispatch, nested actions, policy and carry decisions, plugin calls,
state commits, watch suppression and wakes, broker publication, queue decisions,
native calls and individual adapter request attempts including retries and
pagination. Record request purpose so monitoring cost is separable. Mark
unobserved native traffic unknown. Suppress recursive telemetry about
collection and inspection. Count actual requests at one layer only.

Structured recording remains on by default. Optional JSONL uses
`AOS_LOG_LEVEL=off|error|warn|info|debug|trace` (default off) and optional
component overrides such as `AOS_LOG_FORGE=trace`. Info records milestones,
debug adds decision inputs and results, trace adds bounded request parameters,
response bodies and internal I/O unavailable from transcripts. Prefer the
existing transcript for CLI input and output. Allow explicit CLI trace capture
of AOS-owned arguments and responses for missing transcripts. Never intercept
interactive native streams or change buffering for capture.

Automatically attach timestamp, trace ID, span ID, optional event ID,
component, severity and sequence within a span. Inherit resource tags by
reference. Index segment ID, byte offset and length by span and event.
Use collision-free per-writer segments or serialize append and offset
allocation. Detect incomplete lines, expired files and mismatched IDs.
Private local storage only (0700 directories, 0600 files). Apply redaction
before writing at every level. Exclude authentication data, credentials,
cookies, sensitive arguments and environment values. Omit unknown sensitive
payloads. Mark truncation, redaction and unavailability. Keep raw content out
of routine collection and fetch it only on explicit local inspection.

## 6. Bounded storage and collection

Use WAL on local disk and short batched transactions. On unsupported
shared filesystems disable local SQLite capture and report missing coverage.
Start with a 2 ms busy timeout and one retry per flush. Cap cumulative lock
wait at 10 ms per invocation or watch cycle, including alias allocation.
Buffer up to 256 pending records in memory and try a final flush within
that budget. Count discarded records on the next successful transaction.
Loss at process exit may be unmeasurable. Never retry business operations.
Update watch last_seen_us at least once per minute. Preserve live roots
during age pruning. Report stale heartbeats after two missed intervals as
unknown liveness. At that point normal age pruning applies again.
If size limits force eviction, disclose the gap.
Never hold a write transaction across a network call. Flush starts
for long operations and periodically flush long watches. Short spans may
be batched. Avoid dropping complete bursts on transient contention. Measure
write latency, busy counts, committed rows and losses. Reuse bounded pruning
and gap reporting from diagnostic history. Start with the existing 24-hour
and 128 MiB diagnostic limits, pruning oldest traces first. Bound JSONL
independently by age and total bytes. Keep longer experiment history in
the companion. Report actual coverage when caps shorten retention.

Expose a versioned read-only scoped adapter independent of managed enrollment.
Return source identity, generation, capabilities, freshness, retention floor
and bounded pages for two independent feeds. Each store uses the §3 changes
table layout with its own generation, cursor, retention floor and high-water mark. State changes
and their cursor entries commit in state.sqlite. Trace changes and their
cursor entries commit in events.sqlite. Take one consistent read per store.
Expose both observation times. A crash after a state commit can leave no
corresponding diagnostic event. Preserve the state observation and show
incomplete correlation. There is no atomic cross-store snapshot.
Do not claim the legacy verified outbox contract.
Commit change entries atomically with each insert or update including
completions, work links and log references. Return current entity snapshots
with referenced dictionaries from one consistent read per store. Bound pages by bytes
and rows. Use a high-water mark and tombstones or explicit gaps for pruned
changes. Keep change records bounded too. Consumers upsert by source,
generation and stable entity identity and advance cursors only after commit.
Replay is idempotent. Reset or expired cursors trigger explicit partial
coverage and bounded resync. Never silently mix databases.

On disk, lock or schema failure, continue the requested operation. Report
known drops on recovery. A killed process may leave an unmeasurable gap.
Track collector heartbeat, per-source ages and missing completions separately.
An empty feed cannot prove inactivity. Dashboard reads use the companion
cache and add zero forge calls. Reuse scoped observation refreshes and show
their age. A stale board requires an observer, independently of log ingestion.

## 7. Operator experience and measurement

Proposed commands, with structured output also available,

```sh
aos events status
aos events trace K7m2X9qa --logs
pr-telemetry live airship
pr-telemetry problems airship --since 15m
pr-telemetry watch airship --problems
pr-telemetry trace airship K7m2X9qa
pr-telemetry session airship SESSION
pr-telemetry pr airship 203
pr-telemetry compare airship --from-tag review-v1 --to-tag review-v2 --version '0.9.x'
```

- Live and problems show source ages, unmatched traces, stalled decisions,
  repeated failures, expensive loops, review churn and request rates.
  Reconcile outstanding problems periodically even after a missed wake.
- Trace shows the agent call and visible result where retained, timed internal
  tree, changed state, policy decisions, external requests and next agent
  action. Raw detail requires explicit opt-in and available local logs.
- Session lists role or seat alias, lane, model, PRs touched, commands,
  retries, failed tools and usage. Preserve unknown participants. Never use
  the alias alone to deduplicate people or infer independence.
- PR groups distinct participants, roles and sessions, revisions, review
  rounds, cold reads, corrections, test reuse, queue time and landing.
  Count one revision round per submitted head, with multiple readers or
  phases in that round. Track changes to the target separately.
- Compare operation metrics under the actual resource of each trace.
  Compare deliveries from forge creation to confirmed merge, also reporting
  ready-to-merge elapsed time, mean, median, p95, sample sizes, incomplete
  work, failures and calls per landed PR. Separate mixed tags or versions,
  unknown attribution and shared costs. Show workload size, risk and lane.
  Never charge a full multi-PR session to each PR. Report exact and inferred
  coverage separately. Keep unmatched activity visible. Avoid causal claims
  from a before-and-after comparison alone.

### Help directors investigate from their reports

When telemetry is enabled, an optional companion integration supplies a
local capability summary for the current clone. Use one shared report
formatter for fleet and lane reports and their watch results. Include the
same guidance on a scoped PR report when relevant. No additional protocol
read, service startup, transcript scan, shell command or forge request is
needed to render a hint. Read only bounded local metadata.

#### Capability file v1

Enable hints with the existing local `AOS_TELEMETRY=shadow` setting.
Otherwise omit them, even if an old file remains. The registered
pr-telemetry collector alone writes
`<GIT_COMMON_DIR>/aos/telemetry-capabilities.json`. Atomically replace
the owner-only file after each collection attempt. Remove it on unregister.
Linked worktrees share it. An absent or older companion needs no upgrade
for AOS work to continue. The file is a local hint, never authority.

```json
{
  "schema": 1,
  "source": "4ab23a26-e334-40f2-9db4-413fa3804974",
  "repo": "airship",
  "as_of": 1797599500,
  "coverage": "partial",
  "commands": ["problems", "pr", "trace"]
}
```

All six fields are required. Read at most 4096 bytes of UTF-8 JSON from
a regular private file owned by the current user. Reject symlinks.
Match source to the local events database UUID. Repo is the registered
CLI key matching `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`. The collector advertises
only supported v1 subcommands. Ignore unknown strings and additional fields.
Never take executable paths, options or command text from the file.

Coverage is complete, partial or unavailable for the scoped feed and
transcript join together. Use partial for exclusions or incomplete matches.
The integer as_of is the oldest last successful observation across required
feeds in Unix seconds. Use zero and unavailable if any has never succeeded.
On a failed refresh report unavailable and retain the old observation time.
Never refresh age from file modification time. For positive timestamps
compute age from the local clock, clamping up to two seconds of future skew
to zero. More skew, a wrong source, malformed data or an unsupported schema
means incompatible. Missing or unreadable means unavailable. Age above
120 seconds means stale even if the collector reported complete coverage.
Preserve both freshness and coverage in JSON.

#### Rendering

Append a top-level `telemetry` field only after scheduling and watch
deduplication. Exclude it from attention, decision fingerprints and wake
conditions. For a fresh complete or partial feed, choose an advertised
action using the current report's single failed trace if available, then
its single PR, then fleet problems. Validate the alias or positive PR
number. Use an executable lookup without launching pr-telemetry.
For example, a partial PR report could append

```text
Telemetry · partial · 12s old
Investigate  pr-telemetry pr airship 203
```

```json
{"telemetry":{"coverage":"partial","freshness":"fresh","age_seconds":12,
              "next":["pr-telemetry","pr","airship","203"]}}
```

Use the same argument vector for text and JSON. For stale, unavailable
or incompatible data, omit companion advice and show the gap with
`["aos","events","status"]` for local diagnosis. Use null for unknown
age or absent next action. Never recommend an unavailable executable.
A repo may link an optional troubleshooting section.

Test disabled, missing, wrong-clone, malformed, unsupported, absent executable,
partial, failed refresh and ages 120 and 121 seconds with a fake clock.
Changing the file or its age alone must cause zero wakes, work-list changes,
shell executions and forge requests. Verify matching argv on a real work wake.

See [targeted reference reads](2026-12-18-targeted-reads.md) for the
optional Markdown path and the telemetry needed to detect overreading.

## 8. Cutover, cleanup and acceptance

Inventory installed routes, plugin entry points, setup and rollback dependencies.
Keep useful standalone tools and tests for behaviors still supported. Remove
unused managed enrollment, authority and seat lifecycle code from the shipped
runtime once dependencies move. Reuse history, query and tracing primitives
where useful. Retire duplicate activity.jsonl writes. Keep historical conversion
and rollback tooling separate. No dual writers or seat compatibility mode.

During a full pause, stop old writers and collectors, back up and archive old
managed databases with sidecars, scoped cache and activity logs. Verify store
formats before creating fresh files. Never open a managed database as scoped.
Inventory unresolved writes, holds and routing before rebuilding. Restore
required private decisions deliberately. Verify adapter registration and
fresh coverage before unattended work. Roll back under pause with matching
runtime and archived stores. Reconcile public changes before resuming.
Ship the companion reader first or explicitly report unsupported coverage.

### Exit evidence

1. Verify seat-free discovery for ordinary and oversized Claude and Codex
   sessions in a clone and linked worktree. Cover ambiguous ownership,
   unrelated clones, loss of ownership on refresh and missing working
   directories. Apply the
   same ownership rules to large-file readers and expose size exclusions.
   Test every framing in §2, including a footer past the content cap,
   stderr, and session replay after restart and transcript replacement.
   Verify persisted links contain no raw call IDs or process fingerprints.
   Exercise the installed entry, candidate, scoped flow, runtime, receipt,
   watch and JSON consumers, benchmark readers and companion parser.
   Parse Claude, Codex and T3 fixtures with success, error, JSON, spoofed
   markers, collisions, truncated output, pipes, compound calls and hidden
   loops. Confirm native byte and exit parity. Verify ten hidden traces remain
   visible and a direct gh call is flagged without inventing an AOS trace.
2. Trace create with nested ready, concurrent requests, a plugin child,
   a committed change and a failed broker write. Verify nesting, overlap,
   one CLI count, exact log retrieval, redaction and no cross-task leakage.
3. Compare rc.9, rc.19 through rc.21 and stable across tag changes, a
   downgrade, a long watch and a mixed PR. Verify totals against known fixtures.
4. Exercise linked worktrees, independent clones, concurrent readers and
   1, 10, 25 and 50 writers. Preserve the 50 ms added p95 native-read budget.
   Measure alias commit latency separately at 50 writers.
   Measure losses and latency with logging off and trace enabled. Test
   interrupted writes, retention, read-only storage, disk exhaustion, lock
   contention, collector restart, replay and stale cursors. Crash between
   the two store commits and reset each feed independently. No silent
   double counting or workflow failure due to instrumentation.
5. Rehearse a paused upgrade and rollback. On a fresh test repo with zero
   managed seats, diagnose an injected failure through the companion without
   ad hoc transcript parsing. Target visibility within 60 seconds for local
   failures and two minutes after a stall threshold. Show stale coverage when
   collection stops. Verify cached reads issue no forge requests and preserve
   the monitoring budgets in the rollout tracker.

Defer remote export and automatic grading. First deliver local trace lookup,
honest coverage and reproducible PR and session reports. Track implementation
and qualification separately from design acceptance in #345.
