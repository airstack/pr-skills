# Logs, history and telemetry

AOS keeps two local records. Neither leaves the machine by itself.

| Record | Holds | Default | Command |
|---|---|---|---|
| History | State changes: claims, messages, reviews, merges | On, 30 days | `aos events read` |
| Command logs | Each command: time, exit code and duration | Off, 1 day | `aos events log` |

History is best effort. A busy disk can lose a record without an effect on the work itself.
`aos events status` shows gaps and losses. Check it before you count anything.
`aos doctor` ignores those with a time more than 24 hours ago, because lost events cannot be recovered.

## Command logs

Turn logs on for one machine in `.aos/config/runtime.local.jsonc`:

```json
{"log": {"level": "debug"}}
```

| Level | Adds |
|---|---|
| `off` | Nothing. This is the default. |
| `error` | Failures. |
| `warn` | Refusals, such as conflicts. |
| `info` | Successful writes, finished waits and `--help` calls. |
| `debug` | Reads, previews and the start of waits. |
| `trace` | Steps inside commands and background jobs. |

`aos events summary` counts only logged commands, so it needs at least `info`. `pr-session-analyze` needs `debug`.
`aos report session` uses the event history and works with logs off.

Set `roles.<role>.log.level` for one role. Logs contain no message text, arguments, URLs or credentials.

A logged command prints its call ID, as `[aos:call:ID]` on stderr or as `call` in JSON output.
Set `log.show_call` to `false` to hide it.

## Find out what happened

```sh
aos events log --level error
aos events log --call <ID>
aos events read --topic pr:12 --since 6h
aos events summary --by command --since 24h
```

- `events log` shows the newest rows first. With `--call` it joins one command with its steps and events.
- `events read` pages through history. Filter with `--seat` (`@owner-417` or the seat ID), `--topic`, `--type`, `--since` and `--until`.
- `events summary` groups commands by `command`, `seat`, `role`, `lane`, `pr`, `issue`, `hour` or `day`.
  One command can count in several groups. It also counts `--help` calls per command. The duration of a wait includes the time it waited.
- Times are Unix seconds or a duration such as `30m`, `6h` or `2d`.

A wait that started but has no end can still be running, or was killed.

For one session, including tool calls outside AOS, use [`aos seat trace`](commands.md#trace-a-session). It needs `pr-telemetry`.

## Event types

| Prefix | Examples |
|---|---|
| `seat.` | `seat.started`, `seat.configured`, `seat.taken_over`, `seat.auto_retired`, `seat.retired` |
| `assignment.` | `assignment.created`, `assignment.claimed`, `assignment.done`, `assignment.withdrawn` |
| `inbox.` | `inbox.sent`, `inbox.opened`, `inbox.acked`, `inbox.closed` |
| `wait.` | `wait.started`, `wait.ended` |
| `attempt.`, `sync.` | `attempt.started`, `attempt.confirmed`, `attempt.uncertain`, `sync.stuck` |
| `board.`, `control.` | `board.directed`, `board.resumed`, `control.overridden` |
| `workflow.recorded` | One confirmed PR step. `data.kind_name` names the command and `data.verdict` a review result. See [Merges](#merges). |

## Merges

Each merged PR has one `workflow.recorded` event with `data.kind_name` `pr merge` and the merged `data.head`. Its
`recorded_at` is the time when AOS recorded it.

- A merge with `aos pr merge` belongs to the seat that ran it.
- A merge that AOS only saw on GitHub has `data.observed: true` and the seat `system`. This is a merge with `gh`, on
  the GitHub page or through another PR, such as a merge train. `data.merged_at` is GitHub's time in Unix seconds.
- `data.train` is the PR whose merge brought this head into the target. AOS leaves it out if GitHub gives no
  clear answer or the request fails three times more.

A PR that had already merged when AOS first read it has no event. The telemetry export has the same fields as `action`
(`merge`), `head`, `observed`, `merged_at` and `train`.

## Settings of a session

Each `aos seat start`, restart and takeover writes a `seat.configured` event. A restart in the same session writes one too.
It holds the role, a hash of the effective settings and the names of the settings that `runtime.local.jsonc` sets, without
the names of single provider options. A start
with configured steering also has the digest of the steering text. A delegated start has no event. Its command row holds the
same fact, only while `telemetry` is on.

`~/.airstack/aos/projects/<id>/config-snapshots/<hash>.json` holds the settings behind each hash. AOS deletes a file
that was not used for `event_days`. Settings above 128 KiB get a hash but no file. The event and the file are written also when `telemetry` is off. While it is on, each command row that
loads the machine settings holds the hash, so a change during a session shows. Dry runs and `aos seat protocol` record nothing.

- Numbers, choices, model names and document selectors stay readable.
- Instruction text and other free text become a digest and a size. Values under secret-like names become `[redacted]`.
- Project ID, accounts, bots, boards, lanes, labels, the version pin, the telemetry tag and machine paths are left out.
- Comments, key order and `5` or `5.0` do not change the hash. The order of a list does. A new AOS version can change it.
- The hash is the first 16 hex digits of the SHA-256 of the file. The file is JSON in UTF-8 with sorted keys and no spaces.

While `telemetry` is on, a start command row also has `context`, for example `{"memory": "delivered"}`. The other values are
`failed` and `disabled`.

## Export

A local collector can read AOS data. Turn it on in `runtime.local.jsonc`. Use `debug` logs for complete
command data:

```json
{"telemetry": {"enabled": true, "tag": "baseline"}, "log": {"level": "debug"}}
```

`tag` is an optional label for comparisons.

```sh
aos events export --protocol aos/0.10 --probe
echo '{}' | aos events export --protocol aos/0.10
```

- `--probe` prints the project identity only.
- The export writes JSON lines to standard output. It starts from the checkpoint on standard input.
  `{}` means the beginning.
- The last line is the next checkpoint. Save it only if the command exits 0. Repeat while
  its `behind` field is `true`.
- If the history `generation` changes, discard the data you cached from the old one.
- Exit 7 means that telemetry is off. Exit 2 means invalid arguments or an invalid checkpoint.

The export includes seats, assignments, PR summaries, event types, timing, model names, worktree names and
session IDs, and the settings record described above. The first row with a hash in each export also carries its settings
as `config_def`. The export has no message text, arguments or event payloads. Treat it as private.

## Session analysis

[pr-session-analyze](../skills/pr-session-analyze/SKILL.md) and [pr-skills-improve](../skills/pr-skills-improve/SKILL.md)
use this export through a separate collector, `pr-telemetry`. The collector is not part of pr-skills and is not
published yet. Without it, these two skills stop at their first check. All other skills work without it.

`pr-telemetry` is also the only reader of session transcripts. AOS runs its `transcript` commands for
[`aos seat trace`](commands.md#trace-a-session) and for `model` conditions in
[startup documents](../guides/setup.md#parts-for-one-setup). These work with the export turned off.
