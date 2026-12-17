# Read-only pr-telemetry integration

The [offline package](packaging.md) includes a standard-library adapter for
pr-telemetry's fleet API 1. Set `fleet_adapter` in the companion's committed
repo configuration to `.aos-pr-skills/pr-telemetry-fleet.py`. Registration
and collection remain separate operator actions.

Before enrolling the fleet, set `AOS_MACHINE_ALIAS` to a stable public alias
in `.aos-pr-skills/config/pr-skills.local.env`. If collection is wanted,
set `AOS_TELEMETRY="shadow"` there. The file overrides `pr-skills.env`.
The adapter ignores process environment overrides. It reports the current
settings and the alias pinned at enrollment separately, allowing the
companion to refuse a mismatch. An enrollment without a pinned alias
reports unknown coverage and cannot establish a primary alias match.

## What the adapter can attribute

A verified direct route such as `claude:SESSION` or `codex:THREAD` supplies
the native identifier for one execution. A T3 delivery address alone only
identifies a destination. When a native ID has also been verified, set
`--harness claude --native SESSION` or `--harness codex --native THREAD`
on `seat bind`. A new execution never inherits an old native ID. The
companion determines exact matches using the native ID and execution
interval. Overlapping intervals can still produce ambiguous results.

`coverage.native_known` and `coverage.native_unknown` count retained
executions with and without usable identifiers. Missing worktree, version
or other metadata stays null. A retained seat and its receiver fences are
current state. No transcript data enters AOS. Status contains private IDs
and paths, so keep it local.

```sh
.aos-pr-skills/aos --operator telemetry status
.aos-pr-skills/aos --operator telemetry events
.aos-pr-skills/aos --operator events read --limit 25
```

The first command reads one SQLite snapshot. The second reports
`outbox=false`. API 1 evidence ingestion requires an append-only sequence
of verified payloads. The third command pages optional, prunable AOS
diagnostics. These do not establish commit, landing or review evidence.

## Companion calls

The companion runs from the checkout root. Its adapter performs no Git,
network, host enrollment, provider or transcript operations.

```sh
python3 -B -E -s .aos-pr-skills/pr-telemetry-fleet.py status --api 1
python3 -B -E -s .aos-pr-skills/pr-telemetry-fleet.py events --api 1 --after 0 --limit 256 --max-bytes 524288
```

Status supports `--ended-after UNIX`. A closed database is read without
creating WAL sidecars. A live database uses a read-only transaction.
A transition during a closed-file read asks the collector to retry. Missing
enrollment returns no fleet. A previous fleet awaiting migration returns
`pending_migration`. The adapter never initializes a missing store.

## Check registration after a checkout

Run `aos --operator setup doctor` in the installed checkout. A group-writable
adapter or directory can prevent registration even when runtime bytes match.
Review the warning, then run `aos --operator setup repair-adapter` and repeat
the check. Repair verifies the running package, refuses unexpected Python
siblings, ownership mismatches and links, and removes only group and other
write bits. It never edits the repository tools or registers the adapter.
