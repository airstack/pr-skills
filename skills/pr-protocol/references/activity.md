# Fleet activity

Optional activity adds no wakes. Keep all handoffs, messages, controls and board posts.
An event reports a past observation. Verify the current head, authority, inbox and holds before acting.
Silence proves nothing. A blocked seat still escalates directly.

## Read on an existing wake

Use this only when the loader prints `ACTIVITY|capture`. Keep your binding exports. Examples below use this shell function from the checkout.

```sh
activity() { .aos-pr-skills/aos activity "$@"; }
activity read --compact
```

The director sees the fleet. A coordinator sees its lane, including directives to all lanes.
For an ordinary PR event, use the acting seat’s lane even if another lane owns the PR.
A turn or directive uses the affected lane. For cross-lane work, keep explicit handoffs.
A standalone coordinator sees itself and its descendants. The first read registers a reader at
the retention floor. After a replacement or gap, reconcile current assignments, board, inbox
and open work before relying on history. Check `health`, `floor` and `new` in the header.

1. Process events in sequence. Treat repeats as possible after interruption. Do not repeat a
   successful Git or GitHub action. On a gap, check the source and alert the operator.
2. Run `activity ack MARK` with the exact mark printed after the page. A mark can cover only
   out-of-scope rows. Acknowledge that empty page too. No mark means nothing to acknowledge.
3. When `more=1`, continue reading. Each page scans at most 500 rows. The default returns up
   to ten matching events. Use `--limit N` for 1–100. A different page supersedes the old mark.
   Continuation keeps the seat cursor but requires a fresh mark. Never forward marks.
4. Exit 1 means refusal. Check binding, capture and cursor before retry. Exit 2 means the
   instrument failed. Alert the operator and use existing sources. Preserve normal delivery.

Any active seat can report a material status change with
`activity emit waiting --pr 7 --key review-7-round-2`. Use working, waiting, blocked or done.
Supply at most one assigned PR or issue. Reuse the same key for retries in this execution.
Use a new key for a new fact. Avoid secrets and free text. Progress is self-reported and can
be stale. It never takes the place of a ruling, public report or request for help.

## Operate on the primary checkout

The local OS user controls the fleet. Keep the state directory private on local storage.
Operator commands trust that user. They provide no isolation between processes sharing a UID.
Use the same fleet authority in all linked checkouts. Upgrade all writers before starting.
Capture does not depend on shadow telemetry. No setting overrides the mode in fleet.json.

- Run `activity status` then `activity start`. Refresh participating seats through the loader.
  Start creates a private activity.sqlite beside fleet.json. Existing work is not backfilled.
  Check a full day of coverage against GitHub and active seats before using comparisons.
- `activity status` shows generation, health, high sequence, last deleted sequence (floor),
  file bytes, deduplication keys and readers. It also shows the last mode change and the
  count and latest time of prune and retirement operations. Follow nextReaderOffset with `--offset N`.
  Lag counts sequence positions including unrelated work. A late acknowledgment does not
  prove the seat is idle. Check routing and outstanding work with the supervisor.
- `activity stop` leaves the database and operator reports available. A restart records a gap.
  The gap count covers detected failures and interruptions only. A separate activity.gap
  marker means the database could not record a failure. A crash can lose both signals.
  With writers stopped, reconcile the missing observations and archive activity.gap with the
  backup before recovery. Recovery checks for a new database and records a gap of its own.
  Expect `gapMarker=false` after archiving. `health=gap` persists when the generation contains
  a historical gap. Track changes in gaps and lastGap to detect further interruptions.
- To retire a reader, first disable dispatch to the old seat, reconcile outstanding work,
  and confirm the handoff. Copy exact values from status into
  `activity retire --generation G --seat ID --scope S --cursor N --confirm-handoff`.
  This removes retention protection for that reader. Never retire it based on age.

## Measure and compare

Commands return schema 1 JSON by default. Observation times are UTC Unix seconds. Use the
same filters and comparable workloads in each window. Include generation, requested and
observed range, gaps, exclusions and counts. For example, compare web lane activity before
and after an intervention. Substitute real dates and the actual lane.

```sh
activity summary --lane web --since 2026-12-13T00:00:00Z --until 2026-12-14T00:00:00Z
activity summary --lane web --since 2026-12-14T00:00:00Z --until 2026-12-15T00:00:00Z
activity export --kind landing --lane web --limit 100
```

Use `activity export --kind decision` to pair transitions by the generation-specific
`decision` digest. Match the PR head or issue, revision and authority. Measure elapsed
time from `pending` to `answered` or `abstained`. Count escalations and superseded
requests separately. Record missing starts and ends as incomplete.
Activity omits questions, private references and replies. A recorded transition proves
neither wake delivery nor approval. Verify the answer with [Decisions](decisions.md).

Both reports accept `--after` (exclusive), `--through` (inclusive), `--since` (inclusive),
`--until` (exclusive), `--kind`, `--seat`, `--lane`, `--pr` and `--issue`. Seat means actor.
Lane uses the affected turn or directive lane before the actor lane. PR includes turn members.
Issue numbers stay distinct. Summary covers the last 10,000 sequence positions in the range
before filtering. Follow previousThrough with `--through` for older windows. It shows up to
100 lanes. Readers reflect current backlog. Durations use exact pairs within the window.
Report incomplete pairs and sample sizes. Never average page percentiles.

| Kind | Evidence |
| --- | --- |
| started, ended | Saved execution transition |
| tag | Verified comment, including board acts |
| landing | Successful merge command and confirmed merge SHA |
| turn-acquired, turn-released | First take and explicit release of a turn |
| turn-invalidated | Observed expiry or displacement, with no inferred end time |
| progress | Last reported status, with age in summary |

For downstream analysis, stream export pages into a private store. Repeat filters and pass
`--cursor TOKEN` from next until null, even after empty pages. Each call scans up to 4,096 rows
and returns at most 500. The high sequence stays fixed. Restart on generation or floor change.
Deduplicate by fleet, generation and event ID. Join to optional telemetry by fleet, epoch and
execution. For example, count distinct landed PRs by lane and compare with confirmed sends in
the same cohort. Keep missing usage and transport counts unknown. Count neither renewals nor
unclaimed passes as acquisitions. Check pruned history and coverage before drawing conclusions.

## Retain and recover

Back up before pruning. Preview `activity prune --days 30`. Inspect count, through, generation
and blocker. To confirm the eligible prefix, use `activity prune --days 30 --apply --generation G --through N`.
Every call rechecks age and all registered readers, including paused seats. It stops at the first
recent row or unread boundary and deletes at most 1,000 rows. Preview each further batch.
SQLite reuses pages. Key digests survive pruning and grow for the life of the generation.
No scheduled deletion runs. The shadow outbox events.sqlite remains independent.

Stop writers before maintenance. Back up the matching fleet authority, board and inbox together
with activity.sqlite using SQLite backup for databases. Preserve private permissions and keep
the generation with the backup. Never copy an open database as a plain file. On interruption,
orphan, corruption, rollback or loss, stop writers and reconcile against the authoritative sources.
Preserve old history separately. For a rollback restore matching fleet state with its controls,
then archive the old activity database and any sidecars outside the active path. Never remove
the shadow outbox. Run `activity recover --generation G --reconciled` with the generation in
fleet.json (use `unbound` only for interrupted first setup without a binding). Recovery requires
an absent database. It explicitly starts a new generation with a gap. Refresh all readers,
discard previous marks and export cursors, and verify status before resuming.
