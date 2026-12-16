# Local CLI shadow observations

Use this experiment for #294 in a disposable checkout. Airship and any live capture require
separate approval. Fleet files, SQLite and verified forge reads remain authoritative. No fleet
decision reads a record. No config key, migration, daemon, plugin or telemetry setting is needed.

## Start, stop and remove

On Linux or macOS, use a short path on a **local** filesystem. Keep the directory private
and outside the checkout. Use a reliable local disk. Nonblocking sends protect against a slow
receiver. Directory checks and socket path lookup can still block a command on a hung network
or FUSE mount. Run the foreground recorder from the upstream checkout in one terminal.

```sh
capture=$(mktemp -d /tmp/aos.XXXXXXXX)
printf '%s\n' "$capture"
python3 benchmarks/cli_shadow.py record "$capture"
```

In a second terminal at a disposable consumer root, set the value to the printed absolute path.
Use a fresh shell for each sample. The example reads the pause bit of an initialized fixture.

```sh
export AOS_CLI_SHADOW=/tmp/aos.REPLACE_ME
.aos-pr-skills/aos fleet paused
.agents/skills/pr-protocol/scripts/aos-fleet.py paused
unset AOS_CLI_SHADOW
```

Stop participating commands before ending the sample. Already running commands keep their
inherited environment. Press Ctrl-C in the recorder terminal, then inspect and remove its files.

```sh
python3 benchmarks/cli_shadow.py report "$capture"
rm -f -- "$capture/current.jsonl" "$capture/previous.jsonl" "$capture/cli.sock"
rmdir -- "$capture"
unset capture
```

The sender makes one nonblocking local datagram attempt per record, at most 2,048 bytes, with
no retries. It buffers at most 32 changes per outer lock per thread. It sends after releasing
the outermost in-process fleet or board lock, even when a later operation fails. The separate
fd 9 run lock in `pr-merge-land.sh` spans child commands, including their sends and forge calls.
The sender creates no capture files. Only a private directory owned
by the caller with a socket path under 104 bytes works. Windows and unsupported sockets drop
observations. The recorder requires an empty directory. It rotates at 4 MiB, retains the current
and previous segment only, and removes the socket on normal stop. Remove a stale socket with
the other files after a crash. A full disk can stop recording. The report skips
undecodable lines and counts them in `invalid_lines`. Restart in a fresh directory.

## Coverage matrix

| Boundary | Evidence | Limits |
| --- | --- | --- |
| Checkout launcher | One start per dispatch, help or invalid route. Help and lookup failures have results. | Launcher replaces itself. Only instrumented workers can supply completion. A start alone leaves the exit unknown. |
| Python entry points | Starts and results for 23 routes in pr-protocol, including board, seats, protocol, message, fleet, review, scheduler and skills update. | Direct pr known-red, read-files, report and session tools are absent. No lifecycle for libraries, hooks, adapters, import failures or process kills. |
| Shell entry points | Launcher starts. The verified tag bridge can report direct calls. A verified merge requires `AOS_EXECUTION` and a zero exit from `gh pr merge`. | Direct shell starts, early refusals and shell exits are absent. A Python child of an unobserved shell may appear as a root. |
| Verified tags | Forge change with target number, comment ID, allowlisted action, head, hashed `target_lane` and numeric `related_pr` where supplied. | The target is the board, issue or PR number. Only issue claims supply a related PR. No body, directive text or delivery confirmation. |
| Review results | One `review` change per committed `attest`, with PR, head, hashed plan and reviewer IDs, stored verdict and `changed`. | Count only `changed: true` as a new result. An identical retry is false. A refusal or rollback has no review change. No findings or package text. |
| Fleet | Successful atomic replacements, file bytes, fleet and internal machine ID hashes, before/after counts and landing summary. | Initialization and saves outside transactions have no before image. Equal counts can hide edits. A repeat can rewrite identical state. |
| Inbox | Committed SQLite row changes, up to eight message IDs, operation, prior ID, scope, hashed target and body byte total. | Payload bytes exclude SQLite pages. No text, audience list, cache hints or unchanged receipts. Initial schema creation has no message event. |
| Board | Atomic pointer, heartbeat, per-seat state, clocks, merge turn, queue, red mark, land and landed replacements and successful removals. Issue create, edit, comment and close on forge success. | State keys are hashed. Counts and land exit are sampled only through 8,192 characters. No watch process files, label operations, issue bodies or complete external history. |
| Landing | Fleet summary with queue depth, revision, lease phase, PR and head. Accepted operation with observed outcome for done or confirm when available. The bound merge bridge above supplies head and merge SHA. | The landing operation describes the same transaction as the fleet row. An idempotent retry can succeed without advancing the revision. No inference of an external merge from an enqueue. |

## Interpret a capture

[Example records](cli-shadow-sample.jsonl) are synthetic. Schema 1 records use these rules.

- Join `start` and `end` by `id`. Count distinct starts, grouping children by `parent`. Across
  exec the worker reuses the launcher's ID. A separate child gets its own ID. Count root and
  child routes separately. A missing parent record leaves an incomplete chain.
- `at_ns` is wall time. Durations use the monotonic clock. Direct timing starts after imports.
  `op` uses an allowlist. Scope flags are hints, never authority. Version uses the default installed
  lock header. A custom lock or an unbound invocation can leave fields null.
- Starts hash the process environment’s `AOS_MACHINE_ALIAS` as `machine_alias`. Fleet changes
  hash the internal machine ID as `machine_id`. These identifiers cannot be joined to each other.
  Machine, seat, execution, fleet, message target, lane, plan and reviewer IDs use the first 16
  hex digits of unsalted SHA-256. Empty identifiers and those over 128 characters yield null.
  A dictionary of likely seat names or machine aliases can identify them. Treat captures
  as linkable and keep them local and private. No argument list, raw environment, paths, transcripts or output streams.
- Apply each command's exit contract. On fleet and message, 1 indicates refusal and 2 a usage
  or instrument error. A nonzero exit can follow a committed change. Count only `change` rows
  as write evidence. A missing invocation ID means the writer ran outside an observed call.
- Sort changes by `order_ns` on one machine within one boot. Locked writes stamp the monotonic
  clock after commit. A review result describes the same transaction as its fleet row and is
  stamped after unlock. Join them by invocation ID. Arrival can be reordered. Ties, unlocked
  writers and separate machines have no guaranteed total order. `locks` gives approximate wait and hold times in nanoseconds.
  A board lock can enclose a fleet lock. Do not sum overlapping times.
- `partial` marks abbreviated summaries. `lost` counts failed sends or queue drops reported
  on the next successful send in that thread. Treat it as a lower bound. Final drops, rotation,
  unsupported platforms, unknown exits and an absent recorder can leave invisible gaps.

For an offline comparison, save independent fixture snapshots and verified forge results before
and after each operation. Compare only captured counts, IDs, revisions, byte volume and lock
timings. Check hypothetical wake recipients against the independent timeline of subsequent
seat actions. Record ambiguous cases as unknown. These summaries cannot reconstruct state,
prove missed wakes, or predict another storage engine's performance or token savings.
