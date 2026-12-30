# Spec: one fleet on several machines

Status: draft for review. Nothing here is built yet.

## Goal

Agents on a second machine (a **spoke**) work in the same fleet as agents on the main machine (the **hub**).
They use the same `aos` commands. The hub has the only database.

In the examples the hub is `devops1` and the spoke is `devops3`.

### Rules

1. **A hub without spokes does not change.** Local commands never use the server. They open SQLite as they do now.
2. **One path.** A spoke reaches the hub through `aos link` and `aos serve` over Tailscale. There is no SSH path.
3. **One writer machine.** Only processes on the hub open the database. Nothing replicates it.
4. **No false success.** A command that did not reach the hub never prints the output of a command that did.
5. **Silence is not death.** A lost link never retires a seat, frees its work or reports its process as gone.
6. **No schema change.** State schema 13 stays, so every 0.10 release can still open the database.

### Not in this version

- A second hub, failover, or a writable copy of the database
- Spokes without Tailscale. Seats on a spoke that have no T3 thread work, but AOS cannot wake them.
- One lane on several machines. It is possible, but the guide recommends one machine for each lane.
- pr-telemetry collection from a spoke

## Parts

```mermaid
flowchart LR
    subgraph spoke [Spoke: devops3]
        A[aos command] -->|Unix socket| L[aos link]
        L --> T3S[Local T3]
    end
    subgraph hub [Hub: devops1]
        S[aos serve] -->|one process per command| W[Worker]
        W --> DB[(state.sqlite)]
        C[Local aos command] --> DB
        C -->|thread jobs| S
    end
    L -->|HTTP over Tailscale| S
```

| Part | Runs on | Job |
|---|---|---|
| `aos serve` | Hub, one per machine and version series | Check the token, start workers, keep results, pass thread jobs to links |
| Worker | Hub, one per remote command | Run the command with the normal AOS code |
| `aos link` | Spoke, one per machine | Hold connections, send commands, report processes, run T3 jobs, keep the queue and saved answers |

One server serves all projects of the machine home. It opens no project database itself, so an idle server costs one
Python process.

## Commands

| Command | Machine | Effect |
|---|---|---|
| `aos serve run` | Hub | Run in the foreground. The service uses this. |
| `aos serve install` · `uninstall` | Hub | Add or remove the systemd user service |
| `aos serve status` | Hub | Version, address, machines, last contact, running and waiting commands |
| `aos serve add <machine> --project <id>…` | Hub | Allow a machine. Print its token once. |
| `aos serve remove <machine>` | Hub | Revoke the token and stop its commands |
| `aos link enable <url> --token -` | Spoke | Read the token on standard input, check the hub, install the service |
| `aos link disable` | Spoke | Stop the service and delete the token. It refuses while the queue has items, unless `--discard`. |
| `aos link status` | Spoke | Link state, last contact, queue |
| `aos link drop <q-id>` | Spoke | Delete one queued item |

`run` is the only one that a service needs. `--dry-run` works on `install`, `add` and `enable`.

## One remote command

1. `aos` on the spoke sees that the project belongs to a link. It does not look for a database.
2. It parses the words with the normal parsers, so usage errors appear at once and without the network.
3. It collects **facts** (below) and gives the call to `aos link` on a Unix socket (mode 0600).
4. `aos link` sends `POST /v1/calls` with a new 128-bit call ID.
5. The server checks the token, the protocol, the series and the project. It records the call as `accepted`, then starts
   a worker in the hub's primary checkout of that project.
6. The worker runs the command. The server records exit code, standard output and standard error as `done`.
7. The spoke prints the same bytes and exits with the same code.

A command that runs longer than 20 s, such as a wait, returns `202`. The link then asks
`GET /v1/calls/<id>?wait=20` until the result is there. So no request is ever silent for more than 20 s, and a dead
connection shows up quickly.

### Where each command runs

| Commands | Where |
|---|---|
| `git`, `gh`, `read`, `config`, `setup`, `doctor`, `t3`, `link` | Spoke |
| `events export`, `seat trace`, `report session`, `project` | Refused on a spoke, with the reason |
| All others | Hub, in a worker |

`aos doctor` on a spoke also reports the link. A new command must state its place. A test fails if one does not.

### Facts

Code on the hub cannot see the agent's process, files or Git objects. The spoke sends them.

| Fact | Now read from | Use |
|---|---|---|
| Instance: process, session, thread, child, agent | `/proc` and the environment (`Harness.identify`) | Seat identity |
| Allowlisted session variables (`SESSION_KEYS`, `AGENT_KEY`, T3 thread ID and relation) | Environment | `aos:when` parts and labels |
| Contents of `--body-file` or standard input | Disk | Messages and memory |
| Full SHA and tree for each short or full `--head` | `git` | Reviews and test evidence |
| test-broker records for that head | `test-broker` | `pr tests publish --verified` and the follow-up after `pr create` |
| `AGENTS.local.md` of the spoke, at most 64 KB | Disk | The `@machine` text in `seat start` |

- The server sets the machine ID from the token. It ignores the one in the request.
- The server refuses a file path in a remote call. Otherwise a spoke could read files of the hub.
- The worker gets a new, small environment: the hub's `HOME`, `PATH` and account settings, plus the allowlisted
  variables. No word of a call reaches a shell.
- Project settings come from the hub's primary checkout. The project ID must match.
- GitHub writes use the hub's `gh` account. The sender process is therefore a hub process, and the existing recovery of
  uncertain writes works without a change.

### Repeats

The server keeps a ledger, `serve/calls.sqlite`, separate from all project databases. Results stay for 24 hours.

| The link sends an ID again, and the call is | Answer |
|---|---|
| Not known | Run it |
| Still running | Wait for the same worker |
| Done | The saved result |
| `accepted`, but the worker and the server that started it are gone | A read runs again. A write returns `UNCERTAIN`: "This command may have run. Check before you repeat it." |

The last row follows the rule for attempts: AOS never repeats an uncertain write.

If the spoke's `aos` process ends, the link cancels the call. The server sends SIGTERM to the worker, as Ctrl-C does
locally. If a link does not ask for a call for 60 s, the server cancels a wait. It lets other commands finish, because
they are short and their result is in the ledger.

## Seats on a spoke

Seats already store a machine ID in their instance, and `seats.gone` already returns "not gone" for another machine.
These points change:

| Code | Now | New |
|---|---|---|
| `wait.listen` | `claims.gone(instance.process)`. Another boot ID counts as gone, so a remote wait would end at once. | Ask the machine record for a remote instance |
| `waits.reachability` and its callers | A seat is `deaf`, `stalled` or `gone` | New state `unreachable`. It creates no stranded alert, no retirement and no wake attempt over the link. |
| Threads | One T3 server | A remote thread and project are stored as `<machine>~<id>` with provider `t3` |

**Machine record.** The server writes `serve/machines/<id>.json`: boot ID, last contact and the seat processes that
the link found gone. Hub processes read it only for a seat of another machine.

A remote process is gone only if:

- the link reported that exact process as gone, or
- the link reported a new boot ID for the machine.

Without contact for 30 s, the machine is `unreachable`. If the server itself is down, hub commands say
`aos serve is down`, because the state of the spoke is then unknown.

### Threads and wakes

A hub process that needs a remote thread gives a job to the local server on a Unix socket. The server passes it to the
link, and the link asks its own T3. Three jobs exist: read one thread, list a project's threads, send to a thread.
The existing wake rules, holds and `uncertain` state stay as they are.

If the link is down, a read reports `refresh failed`, never `missing`. For a send, see [T3 fallback](#t3-fallback).

## Heartbeat

The link holds one `POST /v1/link` request at all times. It carries the boot ID, ended seat processes and job results.
The server answers when it has a job, or after 10 s. So each side hears from the other at least every 10 s.

Both sides use the same limit: 30 s without an answer means down. The link then tries again after 1, 2, 4 and at most
15 s, with random variation. One success means up.

## When the hub does not answer

| Command on the spoke | Result |
|---|---|
| `inbox --wait` | Stays open and connects again. Prints one line when the link goes down and one when it returns. |
| `inbox send`, `ask`, `reply` to a seat, lane or board; `ack`; `board complete` | Queued |
| `inbox`, `inbox read`, `seat protocol`, `report`, `issue view`, `pr diff` | The last saved answer for the same seat and words, with its time |
| Everything else, also anything `--public`, a claim, a review, an approval or a merge | Fails with `UNAVAILABLE` (exit 7) |

A command waits at most 5 s for a link that is down. A write that was sent and has no answer is not "down". It is
`UNCERTAIN`, and the link keeps asking for its result.

Example output:

```text
Not delivered. Saved as q7. It is sent when devops1 answers again.
hub: devops1 unreachable since 10:42 UTC. Local work, commits and git push still work.
Do not claim, approve or merge until it returns.
```

```text
Saved copy from 10:39 UTC. devops1 does not answer. Newer mail can exist.
```

Exit code for a queued command: 0, because the agent has nothing to repeat. The first line of the output must make
clear that nothing was delivered. With `--json`, the code is `QUEUED`.

### Queue

- The items are files in `link/queue/` on the spoke, synced to disk before the command returns.
- After the link returns, the items of one seat go in order. Items of different seats do not wait for each other.
- Each item keeps its call ID, so a repeat is safe.
- The hub checks an item like a new command. If the seat was replaced or the assignment moved, the hub refuses it.
- A refused item, and one older than 24 hours, stays in `aos link status`. The next `aos` command of that seat prints
  one line about it. AOS never drops an item without a word.
- Delivered mail says when it was written, if that was more than 60 s before.
- At most 200 items and 20 MB. After that, commands fail with `UNAVAILABLE`.

### Hub side

- `seat list` and board reports show `unreachable since 10:42 UTC` for the machine, once, and for each of its seats.
- After 5 minutes the supervisor seat gets one notice for the machine, not one per seat. It ends when the link returns.
- Work stays claimed. A lead can still reassign it. The old owner gets a normal fence message when the link returns.
  Both may have worked on it. AOS says so in the output of the reassignment.

### T3 fallback

T3 is a second carrier for messages, not a second way to run commands. It works when a server or link process is
down. It does not help when Tailscale is down, because a direct T3 link uses the same network.

- **Hub to spoke.** For mail to a seat on an unreachable machine, AOS sends the text to its thread through the hub's T3
  link, with `environmentId`.
- **Spoke to hub.** When a message is queued, the link also sends the text to the recipient's thread, if the spoke's T3
  has a link to the hub. The heartbeat gives the link a small list for this: alias, thread and environment of leads and
  parents.

Each such text has the message ID or queue ID and says that the same message also arrives in the inbox. AOS sends it once.
If T3 fails too, the sender reads `not delivered`. The mail stays in the inbox or queue in every case.

This section depends on a live test of the T3 link. If the test shows that a direction does not work, the build
leaves that direction out, and the output says `not delivered`.

## Security

- **Address.** The server listens on TCP only if at least one machine is allowed. It binds only the hub's Tailscale
  address, port 7317. It refuses any other address except loopback, which the tests use.
- **Encryption** comes from Tailscale. The access rules need one entry: spoke to hub, TCP 7317.
- **Token.** 256 random bits for each machine. The hub stores a SHA-256 hash. The spoke stores the token in a file with
  mode 0600. It never appears in arguments, logs or backups.
- **Reach of a token.** It gives the same power as an agent on the hub, in the projects given to `aos serve add`. It gives
  no shell, no file access and no server commands.
- **Limits.** 2 MB for each request, 32 running commands and 128 waits for each machine. Above that, `STATE_BUSY`.

## Service and versions

- `aos serve install` writes a systemd user service that starts through the machine's selected version.
- The server looks at the selection every 10 s. After an update it takes no new calls, lets short commands finish within
  10 s, ends the waits and exits. systemd starts the new version. Links connect again and start their waits again.
- The hub and spoke must have the same series. A different patch version gives a warning on both sides.
- The protocol has its own number. Fields can be added. A changed meaning needs a new number.
- After a crash, systemd starts the server again after 1 s. Workers run in their own process group and can finish.

**Before the first machine is added**, no process older than this release may run in the project: an old wait does not
know remote seats. `aos serve add` checks this and names the processes. Waits last at most one hour.

**Rollback.** Remove all machines, uninstall the service and select the older version. No state needs a change. Seats of a
spoke then look like seats with an unknown process and can be retired.

## Cost

Targets for the build. The PR reports the measured values.

| What | Target |
|---|---|
| Idle server without machines | At most 35 MB and 0.1 % of one CPU |
| Added time for a local hub command | None that can be measured. No new import on the hot paths. |
| Added time for a remote command, on an open connection | One round trip plus at most 50 ms |
| One remote wait | One worker, as a local wait costs now |

## Tests

All offline, with two temporary homes on one host and loopback. A small proxy in the test cuts, delays and drops
connections.

1. The output and exit code of each remote command equal those of the same local command.
2. Cut the connection before the request, after the request, and before the answer. Each write happens exactly once or
   reports `UNCERTAIN`.
3. Kill the server, a worker and the link at each step of a call. Run the same checks.
4. Silence for more than 30 s: no seat is retired, no alert says stranded, no work is freed. Then the state returns.
5. A process that ended on the spoke, and a new boot ID, do count as gone.
6. Queue: order, restart of the link, a replaced seat, a moved assignment, a full queue, an old item.
7. A wrong token, another project, a file path, a request that is too large, a wrong series.
8. A hub without machines: no TCP port, and the import and query tests of the hot paths stay unchanged.
9. Update during a remote wait.
10. Thread jobs with a fake T3: read, list, send, uncertain send, link down.

## Rollout

1. Release it. Install it on `devops1` and run `aos serve install`, without machines. Watch Airship.
2. Test `devops3` with a trial project, in a separate machine home.
3. After the owner agrees, add `devops3` to Airship.

This work delivers step 1 only.

## Alternatives that we did not choose

| Idea | Why not |
|---|---|
| SSH for each command | About 3 s for each new connection, it needs shell limits, and it fails with the same network |
| Replicate the database | Two writable copies can give one task to two agents |
| A server for each project | More services for the same work. The server holds no project state. |
| Run commands inside the server process | The code uses process-wide state: environment, current directory, signals, output. A crash would affect all agents. |
| Queue claims, approvals and merges | They depend on state that the spoke cannot see |
| Send local hub commands through the server too | A server failure would then stop the whole fleet |
