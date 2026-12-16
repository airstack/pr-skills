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

Prefer the checkout shim and a single local opt-in capture channel in the
patch line. Keep the observer script and candidate state projector outside
the distribution. If the patch rules preclude a launcher, direct observation
still works. Keep the shim separately testable. Resolve version policy before
publishing. No new dependency on the observer, no general plugin system and
no mandatory config change in 0.8.x.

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
token savings, collector takeover, new storage performance or rollback. Verify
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
| Idle fleet | One shared collector at most. No seat polling the database or forge. No model turns before an event or configured safety timeout |

Tune budgets from measured distributions. A failed budget must not disable
controls or make a live command depend on successful diagnostics.
