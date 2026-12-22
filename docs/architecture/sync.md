# External sources, message sync and foreground actions

[Architecture](README.md) · Proposed · M1 fake transport, M3 providers, M4 merges

## Who keeps work moving · M1

**Only message sync can wait.** Mirror comments to PRs and issues and send
chat posts. Run every other external change in real time, in the foreground
of the command that asked. This includes merges, PR creation, review verdicts,
issue changes and publishing test results. Never queue an action whose late
execution could be unsafe. A plugin cannot opt out of this rule.

If GitHub is down, fail the merge clearly and queue nothing. If a request may
have reached GitHub, record uncertainty for inspection. An attempt record
never authorizes a later merge. Only a new explicit request can try again
after reconciliation and fresh checks.

| Caller | Duty |
|---|---|
| Originating command | Try its own message first within the remaining deadline. If work remains, start a detached sync helper unless one is live for the project. Never wait for the helper. |
| Later commands and waits | On seeing a backlog with no live helper, replace it. Waits never send. Give due polls, sweeps and inspections a bounded turn on each wait loop and on writes. |
| Reads and `--dry-run` | Never send. Read recorded evidence only. If a read sees a missing helper, the host replaces it after closing the snapshot. A preview never starts a helper. |
| Detached sync helper | Hold one fenced lease per project. Work through due messages with backoff. Inspect uncertain sends before retrying. Exit when empty or only stopped items remain. |

```mermaid
flowchart TD
    A[External write] --> B{Message sync?}
    B -->|no| C[Foreground only]
    C --> D[Return outcome or clear error]
    B -->|yes| E[Save message and try within deadline]
    E --> F{Retryable backlog?}
    F -->|no| G[Done]
    F -->|yes| H[Ensure one leased helper per project]
    L[Later command or wait sees missing helper] --> H
    H --> I[Check due items]
    I --> P{Message expired?}
    P -->|yes| Q[Close silently]
    Q --> N{More work?}
    P -->|no| J{Retry or age limit reached?}
    J -->|yes| K[Stop and show stuck item in report]
    J -->|no| M[Back off, inspect or send when safe]
    K --> N
    M --> N
    N -->|yes| I
    N -->|no| O[Exit helper]
```

The originating command and the helper are the only message senders. The
helper works across seats and checkouts. Keep the original attribution.
If GitHub returns within the retry limits, no waiter or further call is needed. Other commands
never join the helper or wait for its lease, startup, network or exit.
A failed launch leaves visible work for the next call. Check only for
work the helper can still process. A backlog of stuck or quarantined items
alone never starts a helper.

Serialize startup with the project lease. Check process identity, boot ID,
generation and monotonic expiry. Only the lease winner works. Fence an old
holder on replacement. Check again before sending and recording results.
A lost lease never proves that an earlier request failed. Recheck for new
work and release the lease together so a concurrent enqueue sees a holder
or starts one. Sleep outside SQLite until the next retry or lease renewal.

Use machine settings for backoff, retry count and maximum age. Count failed
connection attempts and missing dependencies too. Retry a known pre-send
failure after backoff. For ambiguous outcomes use the proof rules below.
At either limit stop scheduling the item. Keep the reason, age, attempts,
last evidence and destination in `aos report`. A later call cannot reset the
limit. A verified echo can still confirm a stuck item. At message expiry,
stop pending sync silently. Never post expired mail. Preserve enough evidence
to inspect a request already in flight.

Rotate due jobs for fairness. Separate slow work from local wake checks.
Use bounded worker slots, short independent leases, deadlines and nonblocking
completion checks. Renew on progress. Never hold the SQLite writer during
I/O. Lost workers recover by expiry. Show **open work, no waiter** for an
unattended inbox. Message sync proceeds independently.

## Poll once per subscription · M1, M3

A subscription key includes provider, host, account reference, namespace,
collection and resource filter. Ten waiters across boards can share one poll.
Lease and cursor keys use the subscription ID. The remote object key excludes it.

1. Claim a due subscription in a short transaction. Save holder, lease
   generation, boot ID, expiry and expected cursor. Fetch outside SQLite.
   Use conditional requests, bounded pages, overlap and jittered backoff.
2. Normalize and stage files outside the writer. Check lease generation,
   expiry and cursor again before committing a batch. Save observations,
   topic revisions, links, obligations, counters and continuation together.
   Write history separately after commit. Discard late pages. After lease
   expiry a successor resumes from the saved cursor.
3. Advance complete coverage only on the final verified page. A successful
   page clears the last transport failure even when the scan continues.
   Keep the last good watermark separate from an in-progress continuation.
   Polling and periodic reconciliation are the only import paths in 0.10.
   No webhooks.

GitHub coverage starts as `unknown`. A continuation shows `scanning`.
A failed request or invalidated cursor shows `partial`. A completed pass
through comments and, for PRs, reviews and checks shows `complete`.
The last complete cursor identifies that pass. GitHub offers no snapshot
for these lists. Missing rows still require individual verification.

Poll failures store a bounded cause in feed health and in private hourly
`logs/poll-<hour>.jsonl` segments. The project log age and byte limits apply.
Pruning segments creates `logs/gap`. The `log_gap` flag in `aos events status`
means older diagnostics were discarded. It does not imply a gap in event history.
For failed GitHub reads, include the exit code, available HTTP status and
first stderr line after removing credentials and URLs. Keep raw stderr,
response bodies and tracebacks out of reports and logs.

### Adapter coverage contract · M3

Each adapter documents an immutable resource mapping, a stable upper bound,
ordering and ties, cursor recovery, a reconciliation interval and an absence
rule per action. Unsupported guarantees must be visible. These are proposed
contracts to test against fixtures.

| Source | Cursor and coverage | Normalized facts and proof |
|---|---|---|
| GitHub or GitLab | Freeze a supported upper bound for each scan. Overlap timestamps and enumerate ties by object ID and version. If pagination moves, restart from the last complete boundary and mark partial until reconciled. | PR identity, head, target, comments, checks, reviews. Confirm by matching remote object or pinned merge commit. |
| GitHub Issues or Linear | Pin a change window or snapshot token. Deduplicate tied updates by stable issue and revision. On expired tokens replay overlap and rescan current objects. | Issue ID, state, links, comment ID or updated revision |
| Slack | Bound by channel and thread with an upper timestamp. Include equal timestamps and message IDs. Replay from the saved boundary after cursor loss. | Channel, message ID and thread replies. No automatic resend without a complete proof. |
| T3, Claude Code or Codex | Sample local identity and task handles on each call and wake. Recheck after restart. No ordered remote feed assumed. | Lifecycle and completion evidence where supported. A socket write cannot establish a model turn. |

For all remote collections start with hourly reconciliation and a full scan
after invalidation. Where a stable upper bound is unavailable, describe the scan boundary
and fetch current objects before replacing unordered versions. Never
upgrade best effort into absence proof. Surface last complete read, coverage,
age, last error, next poll, unsynced backlog size, oldest item, stuck items
and uncertain count. Report history gaps separately. A live poller says
nothing about complete PR checks.

### Import once, then match echoes

Deduplicate project-wide by `(provider, host, immutable_resource, object_id, version)`.
Include object kind in canonical IDs. Map equivalent endpoints to the same
resource. A PR comment returned by the issues API belongs to `pr:12`.
A rename keeps the ID. A fork gets another. Edits append revisions. A verified
deletion produces a deletion record. Link all interested boards to one fact.

For a local [marker](seats.md), check project, machine, frozen seat ID and alias,
sync ID, destination, expected remote author and payload fingerprint. Match the
remote ID where known. Only an unambiguous verified echo links the existing
message and confirms sync. It may beat the HTTP reply. Keep copied or
ambiguous markers for inspection. A marker from another machine is ordinary
remote mail attributed to its alias. Never echo an import back to its origin.

## Foreground actions and numbered message attempts · M1

Pin the operation ID, adapter, account reference, destination, action, purpose,
source revision, files, hashes, expected author, marker and preconditions.
Store no credentials. Missing provider, account or time leaves a message
unsynced. For other actions return an error before dispatch. Disable transport
retries. Each started attempt permits one call.

Before starting, subtract elapsed time and a result-recording margin from
the call deadline. Require enough remaining time for the adapter's minimum
request budget. Cap its transport timeout to this remainder. Report the
committed sync or action ID by the caller deadline even if the sender stops responding.

When inputs and time allow, claim and start attempt 1 in the originating
command transaction. The sender identity
is the actual dispatch process, including boot ID, PID, start ticks and PID
namespace. Prepare that identity before commit. A helper also presents its
current lease. Never grant dispatch before commit. Before dispatch
check the token and deadline again. A kill just after start is uncertain
even if the call never left the process.

```mermaid
stateDiagram-v2
    [*] --> queued: Message only
    [*] --> started
    queued --> started: Helper
    started --> absent: Proven pre-send failure
    started --> uncertain
    started --> confirmed
    started --> rejected
    uncertain --> confirmed
    uncertain --> rejected
    uncertain --> absent
    absent --> started: Message only
    rejected --> confirmed
    absent --> confirmed
    confirmed --> [*]
```

### Transition contract

Let `(S,n,g)` mean expected state, current attempt number and claim generation.
Read the latest attempt for the operation. For a message without an attempt
use `(queued,0,0)`. Every update compares all three in one transaction.
The helper checks its lease, the message deadline and the retry limits in
that transaction and again just before sending.
New rows use the natural unique key. Append immutable evidence by attempt
even on a failed comparison.
A queued row has no claim. Claiming and starting are one transition, so
there is no intermediate claimed status. A pre-start reservation may expire
without consuming an attempt. Stop scheduling on expiry or a retry limit.
Keep this stop reason on the sync row independently of any in-flight or
uncertain attempt. A quarantine flag also blocks dispatch, including
overrides, while still allowing inspection. On restore, treat started
claims as expired.
For an older queued snapshot, inspect the natural key before clearing quarantine.
If a later send may have occurred, recover its attempt and evidence from the
preserved ledger or leave the row quarantined. Never infer absence from a
missing attempt in the backup.

| Expected | Condition | New tuple and consequence |
|---|---|---|
| Missing | Message only, no time or dependency | `(queued,0,0)`. No dispatch token. |
| Missing | Eligible foreground send | `(started,1,1)`. Insert claim and attempt together. |
| `(queued,n,g)` or `(absent,n,g)` | Helper with live lease, unexpired message, within limits, no stop or quarantine | `(started,n+1,g+1)`. Append a new attempt. |
| `(started,n,g)` | Current, live sender returns definitive success or rejection | `(confirmed,n,g)` or `(rejected,n,g)` with destination evidence |
| `(started,n,g)` | Current sender proves the request never left and cannot be sent on this attempt | `(absent,n,g)`. Back off for message sync. Fail a foreground action. |
| `(started,n,g)` | Timeout, disconnect, ambiguous reply, expiry or fence | `(uncertain,n,g+1)`. Revoke dispatch rights. Inspection only. |
| `(started,n,g)` or `(uncertain,n,g)` | Inspector verifies exact success, including an imported echo | `(confirmed,n,g)`. Link remote identity and finalize atomically. |
| `(uncertain,n,g)` | Inspector verifies final rejection with no possible later dispatch | `(rejected,n,g)`. Keep the reason. |
| `(uncertain,n,g)` | Sender finished and adapter establishes absence | `(absent,n,g)`. Close that attempt as proven absent. |
| `(absent,n,g)` or `(rejected,n,g)` | Reconciliation verifies contradictory success for the operation | `(confirmed,n,g)`. Flag the contradiction and cancel further dispatch. |
| `(confirmed,n,g)` | Any later result | No change. Retain even contradictory evidence. |

An expired started claim is **inspection only**, regardless of when cleanup
runs. A stale sender only appends evidence. A current inspector may independently
confirm it. Inconclusive inspections update evidence and backoff only.
If proof from an earlier attempt arrives during a later one, stop further
dispatch, inspect both and flag possible duplicates. Never let a stale token
rewrite the current attempt. Finalize the operation on verified success and keep
the actual attempt attribution. A definitive rejection ends that request.
Corrected inputs require a distinct intent. Never silently change credentials.

### When absence permits another attempt

For an uncertain attempt, “sender finished” means a changed boot or proof
that the exact process is gone, including verified PID reuse. A stopped process, expired
lease, missing permissions or inaccessible namespace proves nothing. Require
both sender completion and a provider guarantee that no in-flight request can
still succeed. A negative partial or eventually consistent list is insufficient.

For comments and chat posts, inspect the exact destination after the sender
finishes. Require a complete listing through settlement.
Check ID, operation key or marker and fingerprint. If it proves absence, the
helper may start the next numbered message attempt within limits. Otherwise
keep inspecting with backoff until the limit. Require documented proof and
manual resolution procedures before enabling unattended recovery for each
provider. A foreground action ends on proven absence. A new merge requires
a new explicit request and a fresh [lock and candidate check](cli.md).
Show the last inspection and destination link. There is no general exactly-once
guarantee.

```mermaid
sequenceDiagram
    participant C as Send command
    participant S as State
    participant G as Forge
    participant P as Leased sync helper
    C->>S: Commit m91, obligations and started attempt 1
    C->>G: POST once with frozen marker
    G--xC: Success response lost
    C->>S: Record uncertainty if still running
    C->>P: Start helper if needed
    P->>S: Acquire project lease
    P->>G: Read matching object
    G-->>P: ID, author, destination and payload
    P->>S: Verify match and confirm original sync ID
    S-->>C: Late timeout can only add evidence
```
