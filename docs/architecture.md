# Architecture

This page is for contributors. Read [Concepts](concepts.md) first.

## Principles

- **GitHub and the repository are the lasting record.** AOS holds work in flight and lets it expire.
- **One writer machine, no daemon for local work.** Commands and waits do the background work. All state is local SQLite.
  Only a fleet on [several machines](multi-machine.md) runs a server. Local commands never use it.
- **No authority gates.** AOS gives advice and names conflicts. It does not block work that an agent can do without it.
- **Intent first.** AOS saves what it will send before it sends it. It never repeats an uncertain write.
- **Native tools always work.** `aos git` and `aos gh` start before AOS opens its state.

## Parts

```mermaid
flowchart LR
    CLI[Launcher] --> Host[Host: settings, dispatch, waits]
    Host --> Plugin[Plugin: one command]
    Plugin --> Core[Core: transaction and routing]
    Core <--> State[(state.sqlite)]
    Core -. after commit .-> History[(events.sqlite)]
    Host --> Adapter[Adapter: GitHub, harness]
    Adapter --> Core
    Host -. background .-> Workers[Polls, sync helper, cleanup]
    Workers --> Adapter
```

| Directory | Holds |
|---|---|
| `aos/entry.py`, `aos/__init__.py` | Start, version and the native `git` and `gh` path |
| `aos/host/` | Settings, projects, installation, dispatch, waits, background jobs, wakes |
| `aos/core/` | Schema, transactions, routing, seats, mail, attempts, retention, backup. It imports no plugin or adapter. |
| `aos/plugins/` | Commands and report sections |
| `aos/adapters/` | GitHub, comments, test evidence, harness identity and offline fakes |
| `aos/integrations/` | T3 Code and the telemetry export |
| `aos/net/` | The server, the link and the workers for other machines. Local commands never load it. |
| `aos/docs/` | `aos read`, document checks and role reading |
| `aos/memory/` | Seat notes |
| `aos/observe/` | History and command logs |
| `guides/`, `skills/` | Documents that ship with each version |

A command loads only the modules it needs. Keep imports lazy and registration modules free of imports.
Test files check this for the hot paths.

## One write

1. Parse the arguments. Read any external facts that the command needs.
2. Write message files to disk and sync them.
3. Open one short SQLite transaction. Check the seat's generation, revisions and claims again.
   Run the handler. Route the events and open obligations. Save any attempt. Commit.
4. After the commit, write history. A history failure never changes the result.
5. Send a started attempt once, outside the transaction. Save the result in a new transaction.
6. If a comment remains unsent, start the sync helper.

The transaction has no network, file or history work. A handler can run up to five times after a busy rollback, so
it must have no side effects outside the transaction. Memory commands are the exception: they change the file once. Limits: 3 s to get the write lock, 10 ms of processor time and
250 ms of elapsed time before the commit, 32 observations and 256 recipients per transaction. Over a limit, AOS returns
`STATE_BUSY` or `BUDGET` and does not change the database.

An event is one committed fact with an ID, a type and a sequence number. History stores a copy. Order events by
sequence, not by time. A gap in the sequence is normal.

## Who may write

| Number | What it rejects |
|---|---|
| Seat generation | A session that another session replaced |
| Wait generation | An older wait on the same seat |
| Lease generation | An older background worker |
| Claim generation | A late sender of an attempt |
| Merge lock generation | A late release of a newer lock |
| Revision, such as `d14@3` | A command that used an old version |

Process identity is the boot ID, process ID and process start time. A lease uses the monotonic clock, so a clock
change cannot extend it. Age alone never proves that a process is gone.

## Attempts

An attempt is one numbered try to change GitHub.

| Status | Meaning | Next |
|---|---|---|
| `started` | The request may be on its way. | A result, or `uncertain` after a timeout. |
| `uncertain` | The result is unknown. | Inspection only. |
| `confirmed` | GitHub shows the exact result. | Final. |
| `rejected` | GitHub refused. | Final for this request. |
| `absent` | Proof that nothing arrived. | A comment can try again. Any other action needs a new command. |

- Only comments and chat posts can enter the sync backlog. The registry refuses other queued work.
- Absence needs proof: the sender process is gone **and** a complete listing does not have the object.
- Each comment has a hidden marker with project, seat, machine and sync ID. AOS uses it to match a comment that
  comes back in a poll, and to confirm a send whose response was lost.
- A merge sends the exact head SHA. GitHub has no such check for the target branch, so AOS reports a change.

## Background work

No process has to stay alive. A wait, and each write, gives one due job a turn: a GitHub poll, an inspection, thread
evidence, cleanup, a backup or a checkpoint. Each job runs in a separate process under a lease. If the process dies,
the lease ends and another turn continues from the saved cursor. Waits never send messages.

SQLite's own checkpoint is off, because it would run inside an agent's command. The checkpoint job is due when the
main database file is older than `checkpoint_seconds`; only this job writes or touches that file. It does not block writers.
If the log is larger than 16 MB after that, the job also shrinks it, which holds the write lock for a moment.

## Other machines

`aos serve` opens no project database. For each remote command it starts a worker, which runs the normal code on the hub. Because
of that, hub processes and the server exchange facts in small files in `serve/<series>/`:

| File | Written by | Read for |
|---|---|---|
| `machines/<id>.json` | Server | Last contact, ended processes and void copies of a machine |
| `server.json`, `pins.json` | Server | Whether the server runs, and projects that left the series |
| `threads-<project>.json` | Hub waits | Threads of leads and parents, which the heartbeat gives to the links |

A hub wait turns these facts into notices, and a job of the wait makes the T3 attempts, each under a lease.
`aos/core/machines.py` and `aos/core/fallback.py` load only if `serve/<series>/` exists.
The [spec](specs/aos-serve.md) has the protocol and the rules for repeats.

## State schema

`aos/core/schema.sql` is the schema. `user_version` holds its number. AOS refuses a database with another number and
does not change it. A schema change needs an explicit migration step in [migrations](../migrations/README.md) and a new
minor version.

Two versions with the same `0.x` minor share one machine home. The shared files, such as `machine.json` and
`projects.json`, only gain fields within `0.x`. Readers ignore unknown fields and writers keep them.

## Versions

Each version is a directory, `cli/<version>/`, extracted from its Git tag. It is never changed after installation.
The checkout launcher `.aos/aos` uses the exact pin in `project.jsonc` or reads `cli/selected-<series>` once.
It starts Python in the exact release directory. Running commands keep that directory locked for lazy imports.
Setup replaces the selection atomically under the registration lock. A series accepts only its own major and minor.
An exact pin warns on a compatible mismatch and stops on an incompatible one.
