# Read-only pr-telemetry integration

## Scoped monitoring with API 2

Run the packaged adapter from the checkout root. Register the primary clone
and approved transcript roots in the companion. No fleet enrollment or
seat binding is needed. Enable collection with `AOS_TELEMETRY="shadow"`
in `.aos-pr-skills/config/pr-skills.local.env`. Give each experiment an
`AOS_EVENT_TAG` there. Restart long-running sessions after a runtime upgrade.

```sh
adapter=.aos-pr-skills/pr-telemetry-fleet.py
python3 -B -E -s -S "$adapter" status --api 2
```

Status reports the primary checkout and linked worktrees. Each store has
its own source, generation, observation time, latest change time, retention
floor and high-water mark. Either store can be unavailable. A local store
says nothing about whether the companion is running. A state write can
survive a missed trace. The adapter makes no network calls and never
initializes a missing database.

### Collecting changes

Read the source and generation for each store from status. For example,
with the event store's values in `source` and `generation`, run

```sh
python3 -B -E -s -S "$adapter" events --api 2 --source "$source" \
  --generation "$generation" --after 0 --limit 256 --max-bytes 524288
```

Use `state` with its own values for the other feed. The row limit is
1–256. Each page carries a fixed `through` sequence. Repeat with the
returned `--after` and `--through` while `has_more` is true. Drop
`--through` for the next poll. Persist each cursor in the same transaction
as the rows. Upsert by store, source, generation, entity and key. A row
is the current snapshot at read time and can already include later changes.
Replay is safe. Delete on `deleted`. A trace deletion also drops its
spans, events, log references and work links. A work row replaces all
links for that trace. Malformed report or receipt data leaves its key visible with
`coverage=unavailable`. Keep the feed private. Event rows can contain a
session ID, an absolute worktree path and a machine alias. The feed
excludes log contents, mail bodies and private receipt details.

An explicit `AOS_SESSION_ID` takes precedence. Otherwise the local trace
uses a single compatible Claude Code or Codex session identifier. A T3
thread alone cannot identify a session. Review commands record the
validated reviewer alias and role. These hints are private diagnostics.
They do not select an account or establish independence. Issue links
seen in PR summaries count as observations only.

On `resync_required`, mark coverage partial. Refresh status and rebuild
only that store into a fresh projection with `--scan 1 --after 0`.
Continue with the returned `--scan`, `--after` and original `--through`.
In scan mode the cursor is an entity and its last key. After the final
page, replay ordinary changes starting at the original `through` to catch
concurrent writes. Never advance a cursor after an error. If one row is
too large, increase the byte allowance or report incomplete coverage.

During a full pause, inventory pending receipts, private messages, holds
and routing before archiving the old stores with their SQLite sidecars.
Recreate unresolved work deliberately. Do not delete `state.sqlite` to
clear an observation. That file also contains private delivery state.
Use `aos events status` and `aos events trace <alias>` locally while the
companion lacks API 2 support.

## Historical managed enrollment with API 1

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
```

This reads one SQLite snapshot. The API 1 adapter still reports
`outbox=false`. API 1 evidence ingestion requires an append-only sequence
of verified payloads. Scoped diagnostics do not establish commit, landing or review evidence.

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
