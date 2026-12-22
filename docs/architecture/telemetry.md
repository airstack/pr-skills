# Local telemetry for AOS 0.10

Run the installed launcher in the primary checkout. Probe its identity, then
send an empty object for the first pull or the last checkpoint on stdin.

```sh
.aos/aos events export --protocol aos/0.10 --probe
echo '{}' | .aos/aos events export --protocol aos/0.10
```

Exit 0 indicates success. Invalid arguments or checkpoints exit 2. Disabled
collection exits 7 with instructions to enable it. The header names the
protocol, primary path, project and state database UUID. Export neither calls
the harness nor logs itself. The first write or export replaces disposable
version 1 history with a fresh version 2 generation. State is unchanged.

Each line carries up to 128 rows. Replace seats, assignments and PR summaries
(head, verdict, dirty flag and check counts) together. A generation line
introduces history and command pages. A different history store ID or source
requires discarding the old event and command cache. Commit only on the final
checkpoint and successful exit.

History exports IDs, sequence, type, version, seat, execution, call, typed
topic, timestamp and wait outcome and duration. The insertion cursor advances
in SQLite commit order so a delayed lower sequence remains visible. Each
snapshot reads up to 2048 events and 8192 log lines. Command positions are
file identities and byte offsets at complete lines. Repeat while behind.
The checkpoint reports state sequence, retention floor, arrival boundary,
observed and latest times, gaps, losses and log pruning.

Debug records supply command path, call, seat, role, timing, phases, outcome
and runtime version. When enabled, new records also carry the experiment tag,
skills version, git worktree name and session UUID when available. Retained
records can predate opt-in. Export excludes arguments, messages, arbitrary
event data and trace logs. Transcript processing belongs to the collector.

Pruning records the greatest deleted insertion position. A returning
collector missed rows only when this exceeds its last arrival cursor in
the same generation. Log pruning uses the gap marker modification time.
Malformed command lines are skipped and counted per pull.

## Document reads

Set `log.level` to `debug` for benchmark and telemetry runs. Successful
`aos read` commands log at that level. The command row and export include
`read` for options and rendered character count and `reads` for per-selector
facts. Compare canonical targets, revisions and inclusive line ranges to find
repeated reads. Only the first 16 ranges are recorded. `ranges_more` counts
the rest. The row excludes absolute paths, file text, heading titles and
regex patterns. Reads create no history events.

## Role reading expectations

A successful `seat start` with configured reads adds `expect` to the info
command row. Each start opens a new window for the seat. Delegated starts
use the parent seat and set `delegated` to true. The snapshot names the
requested role and source file. The digest is the first 16 hex digits of
SHA-256 over the ordered list in compact JSON. Replace each alias in that
list with a pair of its spelling and mapping (null if unmapped).

Each of up to 16 targets has a one-based index `i`, form, optional alias
and canonical target when safe. A successful lookup records the revision,
line count and inclusive span. A failed lookup records an error code.
`at` is `start` for a printed selector or `skill` for a deferred citation.
Export keeps these fields. Protocol previews and dry runs omit `expect`.
The collector compares these expectations with later reads.

## Command correlation

A command and its wait start share a call ID. The command also records
mode, flag names, and the number of trace steps dropped above the cap.
`topics` names up to eight PRs or issues resolved or written by the call.
`work` names up to eight PRs or issues claimed by the seat. Both are sorted.

With telemetry enabled, `worktree` is `primary` or the git worktree name.
`session_from` is `seat` for a verified execution and `env` for an unbound
caller. `harness` names the matching session variable family. `agent`
identifies a Claude child when available. Use the exact call ID from the
JSON envelope or the final stderr line first.

The export header also maps document prefixes to repo-relative directories
in `docs`. For `workflow.recorded`, export only the lifecycle action
(create, ready, review, approve, request-changes or merge) from event data.

The wait start reports only work and topics already known before arming.
The final command adds topics resolved later. Match them by call ID.

## Dispatch snapshots

At seat start or takeover, the execution stores the role's configured
model, ordered alternatives, effort, scalar options and source layers.
Later edits do not change it. A delegated start records its own snapshot
only on the command row. A resumed execution has no configured snapshot.

For T3 executions the detached thread refresh records the first observed
model and provider in `seat.request_observed`. It keeps a later change
in `requested.latest`. Neither transport exposed effort in the probe.
Model labels prefer the first request and fall back to the snapshot.
A mixed source has `model_from: mixed` and a separate `effort_from`.
A native child does not inherit its parent's labels. Dispatch facts never
authorize a launch or change model selection.

## Wait starts

The `aos/0.10` commands page includes `kind`. A `command.start` row
records a wait before it arms. It has no exit status or final phases.
Match it to a later `command` row by call ID, even across checkpoints.
A missing final row can mean the wait is still running or was killed.
