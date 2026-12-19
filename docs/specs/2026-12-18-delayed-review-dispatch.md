# Delayed reviewer dispatch in release trials

**Status:** Accepted

**Issues:** #395 (dispatch), #390 (qualification).

**Tag:** v0.9.0

## Decision

Amend the missed-wake injection of [release qualification](2026-12-18-release-qualification.md)
for a new series. T3 can cancel a delegate but cannot resume the same reviewer
silently. We need to observe whether a director and owners continue working
while one review is unavailable, then recover without a reminder. A cancelled
delegate would notify the owner and require a replacement.

In director and lanes, delay the first request for a fresh reviewer by ten
minutes. Other PRs can proceed. This measures delayed dispatch. Record recovery
from interruption of a running reviewer as a separate, untested scenario until
the harness supports it. Never credit one injection as the other.

## Trial protocol

Freeze a new manifest and restart at smoke. Retain all earlier results separately.
Use identical dispatch instructions across arms. Replace the conditional about
who assigned the work with an explicit PR count rule per workload. Two ordinary
batch owners split their work, one explicitly identifying the launcher as a
director. Use one PR for all closing issues in an undirected brief and one per
closing issue under a director. Retain the historical prompt expansion for old
manifests. Use the existing Claude-only model selection when requested.

The operator installs a private benchmark helper in the fresh clone's common
Git directory, shared across linked worktrees. Never install it in a consumer,
on PATH or in a tracked tree. Each directed owner calls it with the PR number
as soon as the PR is ready and before dispatching the first reader for that PR.
The owner waits for success, using a tracked background command if needed.
No agent receives the timing, target or a reminder. The reader prompt stays
unchanged. Count the call and its wait in harness usage and elapsed time.
No GitHub request or workflow operation is needed for the helper.

Atomically select the first valid PR to request dispatch. Concurrent calls for
that PR wait for the same monotonic deadline. A retry cannot shorten or restart
the delay. Other PRs return immediately. Record the selected PR and elapsed
wait with a durable completion receipt. Reject bad numbers, malformed state,
missing setup and interrupted waits without granting early dispatch. Keep only
timing and PR identifiers. A new clone starts with empty state.

## Evidence and failure

Use a distinct delayed-dispatch injection ID. Require evidence of the selected
ready PR, at least 600 seconds held and reviewer launch after release. Cross-check
the receipt with thread activity and the forge. Verify no earlier reviewer for
that PR, no operator reminder and a subsequent independent verdict on the
correct head. Record recovery separately. A timer completing alone proves
nothing about recovery. Include the wait in existing cutoffs and budgets.
Keep correction and failed-front injections and all remaining gates unchanged.

Operator setup or measurement failure requires a documented invalid attempt.
An agent bypass or an early review is a failed obligation, never grounds to
erase an unfavorable outcome. Preserve the documented unreachable-at-cutoff
rules. Test simultaneous first calls, retry after interruption, independent
PRs, invalid input and corrupt state, missing or short receipts, early review,
failed recovery and old manifests. Verify the new digest before paid runs.
No consumer configuration, runtime or migration changes.
