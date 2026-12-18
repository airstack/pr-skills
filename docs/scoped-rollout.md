# Scoped fleet rollout tracker

Snapshot for v0.9.0-rc.20, 2026-12-18. Update each entry with the candidate, fixture and evidence when it changes. The [design](specs/2026-12-17-scoped-work.md) defines intent and the [implementation plan](specs/2026-12-18-scoped-runtime.md) defines delivery slices. This checklist tracks remaining validation. A successful exercise establishes feasibility only.

## Evidence so far

| Capability | Evidence | Remaining work |
|---|---|---|
| Single owner and independent review | Five of five matched AOS trials landed | Separate role accounts and hosted approval rules |
| Batching | Five of five grouped two closures with one reference | Repeat with real CI costs |
| Corrections and review reuse | One lane recovered an open finding. A guided follow-up reused its original reviewer | Unguided routing and specialist availability |
| Director and lanes | Three PRs under a director, then ten issues across three lanes | Matched throughput trials and injected failures |
| Carry, merge queue and custom policy | Automated coverage | Repeated target movement and overlapping real changes |
| Test-broker | Automated publication and read tests | Confirm real broker evidence and hosted workflow consumption |
| Report and watch | Active observers can reconstruct outstanding work | Independent monitoring, cross-clone delivery and wake recovery |
| Telemetry | Private scoped operation records exist | End-to-end ingestion, attribution, alerts and freshness |

Track scoped storage and telemetry in [#345](https://github.com/airstack/pr-skills/issues/345) and the [observability proposal](specs/2026-12-18-scoped-observability.md).

## Before relying on unattended supervision

Related work includes [supervision #105](https://github.com/airstack/pr-skills/issues/105), [delivery #176](https://github.com/airstack/pr-skills/issues/176), [measurement #174](https://github.com/airstack/pr-skills/issues/174) and [rollout #179](https://github.com/airstack/pr-skills/issues/179). These issues predate scoped work. Recheck each against the new workflow.

### Monitoring and fast diagnosis

- [ ] Expose a bounded, versioned, read-only activity feed through the adapter. Include scoped and wrapped native calls, nested steps and unknown outcomes. Test restart, rotation, missing files, partial writes, duplicate reads and linked worktrees. Register separate clones explicitly. Never require seat binding.
- [ ] Record meaningful outcomes separately from exit codes. Include advice, override, uncertain write, failed publication, stale evidence, queue rejection and incomplete reads. Carry PR, issue, lane, role, release and participant where known. Exclude command arguments, prompts and credentials.
- [ ] Correlate usage where supported. Show missing attribution and coverage by provider. Keep transcript analysis optional for individual investigations.
- [ ] Provide one cached fleet summary, filtered drill-down by PR or lane, and an incremental alert stream. Include source timestamps and missing coverage. Show stalled work, repeated failures, review rounds, queue age, usage and request rates. Never make a monitoring outage stop delivery.
- [ ] Prove the observation path on the test repo with no managed seats and no transcript inspection. Proposed targets are 60 seconds for local failures and two minutes for stalled-work alerts after the threshold. Measure event-to-visible delay and cached query latency. Halt the collector, distinguish stale coverage from quiet work, restart and verify no lost or duplicate alerts.

### Reviewer routing

- [ ] Populate availability and area expertise in production. Reuse a qualified reader across related PRs and after compaction. Route a fix to its original specialist, including the required policy. Use a fresh session for a new cold read.
- [ ] Exercise an unavailable specialist and prove fallback without indefinite waiting. Measure reassignments, repeated cold starts, review rounds and cache usage where available.

### GitHub API consumption

- [ ] Separate monitoring traffic from publication, inspection and landing. Include failed attempts, pagination and plugin calls. Report missing counters.
- [ ] Reproduce the design budgets with three lanes and ten PRs. Measure at most 500 monitoring requests per idle hour and 1,000 per active hour with one update per PR every five minutes. Compare one observer with ten on the same scope. Require no increase in requests.
- [ ] Verify dashboard reads add no GitHub traffic. Measure independent clones separately.

### Failure recovery at scale

- [ ] Drop a wake, interrupt a reviewer, restart the supervisor and check that overdue work retains its original age. Repeat across clones and with no active agent watching.
- [ ] Fail a hosted check on the first PR. Verify independent work lands, the owner gets a specific action and no paid retry starts automatically.
- [ ] Advance the target outside and inside review boundaries, resolve a conflict and merge outside the queue. Check carried verdicts, stale test evidence, pinned submissions and duplicate CI runs.
- [ ] Repeat matched director and lane trials. Record unresolved work, issues per hour, cost per resolution and maximum stalled age.

## Current operator checks

From the consumer root, use the installed scoped commands after cutover.

```sh
.aos-pr-skills/aos report --fleet
.aos-pr-skills/aos board reviews
.aos-pr-skills/aos board landing
.aos-pr-skills/aos watch --fleet
```

These commands can read the forge. Avoid frequent independent refreshes. On the collector host use the registered primary checkout for the companion health query.

```sh
pr-telemetry --config .aos-pr-skills/config/pr-telemetry.json health
```

Check source ages and coverage separately. The managed adapter can show historical seats even while scoped work is active. A successful collection does not establish scoped ingestion.
