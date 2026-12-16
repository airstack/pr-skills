# Pre-cutover evidence from 0.8.x

[Overview](README.md) · [Event inventory](inventory.md) · [Parity map](parity.md)

The [0.8.5 proposal](https://github.com/airstack/pr-skills/issues/294) separates
capture from interpretation. The active fleet keeps its existing authority.
Nothing in this draft enables capture, changes Airship or authorizes a live test.

```mermaid
flowchart LR
    CLI[Launcher and direct scripts] --> Old[Existing operations]
    Old --> Live[(Live 0.8.x stores)]
    CLI -. invocation metadata .-> Capture[Bounded local observations]
    Old -. committed changes .-> Capture
    Capture --> Project[Isolated projector]
    Project --> Compare[Compare covered fields and predicted wakes]
    Sample[Independent read-only snapshots] --> Compare
```

## What to ship and what to keep local

The evidence requirement for 0.8.5 is a local opt-in observation channel at
existing entry points and writers. No launcher or prose change is required for
this experiment. Measure any separately shipped shim as its own cohort.
Keep the observer outside the distribution. Build an offline projector only
after agreeing on the fields to compare. This design does not change #294.

A local environment setting such as `AOS_CLI_SHADOW` could select a private
output directory. Use one channel for CLI and writer observations. Keep the
sink bounded, nonblocking and independent of normal telemetry. No callback
under the lock. The observer cannot issue live writes, publish, send hints
or inherit a seat's authority. The same workload with capture disabled must
have unchanged command behavior and no capture files.

| Capture boundary | Minimum useful evidence |
|---|---|
| Launcher, direct shell and Python entry points | Normalized invocation, nested call IDs, start, end, elapsed time, exit or unknown, version, seat, execution, role, harness and machine when known |
| Fleet transaction | Source sequence, revision, changed resource IDs and allowlisted values, lock wait and hold time, bytes written and result |
| Inbox, board, landing and other independent writers | Same correlation plus source-specific revisions and receipts. State uncovered writers explicitly |
| External observation | Provider, subject, revision, bounded result fields, read failure, retry, gap and duplicate identity |
| Independent comparison | Same source revision or an explicit uncertainty interval. Compare only fields that both inputs cover |

Record output size, structured result codes and bounded safe fields. Do not
record whole environment blocks, transcripts, message bodies, arbitrary command
arguments or raw output by default. Use synthetic fixtures for full-output
experiments. Any live payload expansion needs a separate scope, privacy and
retention decision. A launcher that replaces itself cannot observe exit on its
own. Do not change streaming, exit codes or signal handling to improve coverage.

## Interpret results

Start with synthetic failures, concurrent writers and disposable linked
checkouts. After separate operator approval, sample a bounded workload and
compare the projector with independent read-only snapshots. Label the exact
version, enabled emitters and missing sources. Distinguish direct calls from
launcher calls and compare before and after prose changes separately.

Measure invocation mix, unknown exits, changes per operation, bytes per day,
writer contention, observer overhead, duplicate or out-of-order observations,
projection disagreements and time from a predicted wake to observed action.
Report eligible denominators. Missing data is unknown. Replay selected inputs
only in isolated tests. The diagnostic stream cannot restore production.

This cannot prove agent behavior under new instructions, actual missed wakes,
token savings, service recovery, new storage performance or rollback. Verify
those separately. Compare the [consumer map](consumers.md) with observations
before proposing removal. Unobserved commands can still be critical recovery
paths, external contracts or indirect dependencies.

## Provisional budgets

These are proposed design targets for review, not measurements or approved
defaults. Use a representative two-vCPU fixture with 100 live seats, then
repeat with 10,000 retired seats after pruning. Include concurrent commands,
an unavailable observer and a slow external source.

| Measure | Starting target |
|---|---|
| Local write critical section | p95 under 10 ms. No network or plugin work under the lock |
| Capture overhead | Under 5 ms added p95 per short command relative to the same fixture with capture off |
| Diagnostic disk use | Start with 24 hours or 128 MiB, whichever comes first. Suspend writes before 512 MiB free space remains. Measure sidecars and peak cleanup space |
| Historical growth | Less than 10% change in p95 local write time with fixed live work after pruning |
| Local wake | p95 under 5 seconds from committed change to an armed client's receipt, including during forge delays |
| Idle fleet | One watcher service and 100 blocked clients. No per-client database or forge polls. Target under 5% of one CPU core in aggregate |

Tune budgets from measured distributions. A failed budget must not disable
controls or make a live command depend on successful diagnostics.

## Validator comparison

Compare msgspec typed decoding with standard-library JSON plus equivalent
validation and compact records. The [published benchmarks](https://msgspec.dev/benchmarks)
motivate the experiment. Their memory figures do not predict fleet cost.
Use the same valid and malformed fixtures and require equivalent decisions,
including [unknown-field rejection](https://msgspec.dev/structs) on writes.

| Workload | Measure |
|---|---|
| Fresh CLI processes | p50 and p95 wall time for help, a small read and a guarded write. Separate dependency setup from repeated cold starts. |
| Watcher plus 1, 10 and 100 idle waits | Aggregate proportional memory where available, private memory per client, service peak and idle CPU. Report shared pages separately. |
| Typical and large payloads | Decode, validate and encode event batches, plugin results and state exports. Measure throughput, peak memory and malformed-input cost. |

Pin the candidate version for the experiment. Verify installation on supported
Python and OS combinations and offline startup after provisioning. Keep one
production validation path. Choose msgspec if correctness and packaging pass,
idle memory or throughput improves materially and startup stays within the
agreed budget. Otherwise retain the standard-library baseline. Report tradeoffs
before choosing. Do not infer fleet savings from large JSON documents alone.

## What the measurements decide

Start offline with a synthetic 1.2 MiB fleet matching the observed mix of
477 seats, 391 completed seats and 322 completed effects. Compare current
JSON, pruned JSON and a disposable SQLite prototype at fixed live work.
Measure lock wait separately from time inside the writer. Repeat after growth.

| Decision | Provisional test | When required |
|---|---|---|
| Which rules and fields must move together? | Account for every safety-critical writer in the map or mark its coverage unknown and retain it. | Before the implementation spec narrows scope |
| Can live capture be considered? | Target under 5 ms added p95. Report slower cases and their impact when requesting trial approval. Require unchanged behavior and no private payloads | Before requesting a live run |
| Is the write path viable? | Meet the lock and growth budgets above. Preserve atomic wakes through every injected crash. | Before committing to the storage implementation |
| Is blocking wait affordable? | Meet idle CPU and local delivery budgets together under slow forge reads. Otherwise test a different wake transport. | Before selecting the transport |
| Can a route go? | Zero unresolved consumers in prose, code, configuration, migration and external contracts. Missing observations alone never qualify. | Before removal |
| Can the fleet cut over? | Zero unexplained differences in authority, pending work and controls across the covered upgrade fixtures. | Before release |

The implementation spec can start after design approval and the offline scope
check. It need not wait for a live measurement window. Report unmeasured
budgets as open gates.
