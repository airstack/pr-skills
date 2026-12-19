# Diagnostic history

For scoped work, run `aos events status` in the clone to see coverage. Use
`aos events trace K7m2X9qa` for the eight-character alias in a command's
`[aos:trace:K7m2X9qa]` footer or its JSON `trace` field. Native Git and gh
streams have no marker. An absent marker can also mean contention, a storage
problem or a command that ended before capture. Inspect only in the original
clone. An incomplete trace cannot establish that no write occurred.

Linked worktrees use the Git common directory's private `aos/events.sqlite`.
Set `telemetry.eventTag` to `"review-v2"` in the primary checkout's
`.aos/config/config.local.jsonc` to group observations. Optional private logs
under `aos/logs/` default to off. Set `telemetry.logLevel` to `"debug"`
or `telemetry.components.forge` to `"trace"` to add diagnostic fields. Read retained log
entries locally with `aos events trace K7m2X9qa --logs`. Arbitrary request
bodies, command text and native streams are excluded. The session transcript
remains the source for agent-visible input and output.

## Archived managed installations

The rest of this page describes the earlier database. Use its matching
release on an isolated archive.

History is optional and disposable. It lives in `events.sqlite` in the
workspace. Delivery never reads it. A missing event never proves that an
action did not happen. Code: [history.py](../aos/core/history.py).

## Write

The engine calls `History.append(events)` after the state commit. The call
never raises. It returns the number of stored rows. Each failed or refused
event increments `dropped`. The next successful append records those losses
as a gap.

Each event is a wire dictionary:

```json
{"aos": 1, "v": 1, "id": "UUID", "root": "UUID", "parent": null, "depth": 0,
 "type": "board.directive.created", "at_ms": 1765864900000,
 "fleet": "UUID", "epoch": 3, "producer": "UUID",
 "actor": {"seat": "s-1", "execution": "e-1"}, "scope": "lane/deploy",
 "data": {"op": "create", "rev": 12, "outcome": "created"}}
```

- A root has no parent, depth 0 and its own ID as `root`. Depth is at most 32.
- `data` keeps only `op`, `code`, `rev`, `elapsed_us`, `writes`, `wakes`,
  `outcome` and `key`. Values are integers or strings of at most 64
  characters. Other keys are discarded. History never stores raw payloads.
- `key` is a hashed operation key. A value that is not a hex digest is hashed
  before storage.
- A repeated event ID is ignored.
- `History.record(event, outcome)` still works. It writes one root event with
  nil fleet and producer IDs.

Storage is compact. UUIDs are 16-byte blobs. Types, scopes, seats and
executions are stored once and referenced by integer.

## Bounds

`History(path, *, max_bytes=134217728, retention_hours=24, reserve_bytes=536870912)`.
`History(None)` disables recording.

- Each append deletes at most one batch of rows older than `retention_hours`.
- If the file is larger than `max_bytes`, each append deletes up to four
  batches of the oldest rows. Free pages go back to the file system.
- If free disk space is below `reserve_bytes`, appends stop and count as
  dropped. Recording resumes when space returns.
- Rows use `synchronous=OFF`. A crash can lose recent rows.

## Read

`read(after, limit, fleet, epoch, producer)` returns events in append order
with known gaps and a cursor. The cursor holds the generation, the last
sequence and the filter scope. A read with the cursor fails as stale when:

- `clear` ran or the file was replaced (new generation),
- a prune deleted rows after the cursor, or
- the filter scope is different.

After a stale cursor, read again without `--after`. Gap kinds are `invalid`,
`reserve`, `error`, `pruned` and `cleared`. Gaps apply to every scope.

`trace(id)` returns the retained events that share the root of the event.
`missing` lists parent IDs that history no longer holds.

## Commands

The `events` group opens `events.sqlite` directly. It does not need
`--history`.

```sh
aos events read --limit 50
aos events read --after CURSOR
aos events trace EVENT_ID
aos events prune --older-than-hours 6 --max-bytes 1000000
aos events clear --yes
```

`prune` and `clear` also remove the pre-0.9 `event` table.

## Read one bounded export

The first page fixes a high-water mark. Follow `cursor` while `more` is
true. Save the final cursor for the next export. Concurrent appends appear
in the next export, so readers can finish even under continuous writes.
Pages use `aos: 1` and include each event's local sequence. A missing store
invalidates an existing cursor. Pruning releases interned names after
their last retained use.

With `--history` or an exported `AOS_HISTORY=yes`, an ordinary command records its registered name, caller,
completion code and elapsed time. Operation traces point back to the command.
No arguments, environment values, transcript text or output are recorded.
The reader, switch and schema commands do not record themselves. An interrupted
command or a process replaced by the idle watch client can lack its completion
record. Use the operation trace and current state to investigate missing outcomes.

Use `--history` for a single command or export `AOS_HISTORY=yes` for a
shell. In managed mode set `"AOS_HISTORY": "yes"` under `managed.environment` in the primary checkout's
`.aos/config/config.local.jsonc` to enable local recording
across processes. This file overrides `config.jsonc`. An exported
`AOS_HISTORY=no` overrides file defaults for that CLI. The detached
watcher reads the files at startup. Restart it to change recording.
It logs changes and failures and skips routine unchanged observations.

Inspection and distribution tools skip command tracing. When a waiting
process replaces itself with the small socket client, it records
`watch.requested`. That event proves neither receipt nor a model turn.

## Summarize command activity

Run `aos --operator activity --hours 6` to summarize one retained window.
The report separates CLI completions from operations, since a single
command may call several operations. Each group includes outcome counts,
the number of timings and the 95th percentile in microseconds for that
page. Check `gaps` and `more`. Use `--after CURSOR` to continue a large
window. Percentiles from separate pages cannot be averaged. An empty
window gives no evidence that a seat is inactive. Use `aos switch` to
check current obligations.
