# Spec: one fleet on several machines

Status: built for v0.10.37. The [guide](../multi-machine.md) explains its use. Steps 2 and 3 of the [rollout](#rollout) are open.

## Goal

Agents on a second machine (a **spoke**) work in the same fleet as agents on the main machine (the **hub**).
They use the same `aos` commands. The hub has the only database.

In the examples the hub is `server1` and the spoke is `server3`.

### Rules

1. **A hub without spokes does not change.** Local commands never use the server. They open SQLite as they do now.
2. **One path.** A spoke reaches the hub through `aos link` and `aos serve` over Tailscale. There is no SSH path.
3. **One writer machine.** Only processes on the hub open the database. Nothing replicates it.
4. **No false success.** A command that did not reach the hub never looks like one that did.
5. **No repeated write.** AOS never runs a write again unless it has proof that the first one never started.
6. **Silence is not death.** A lost link never retires a seat, frees its work or reports its process as gone.
7. **No schema change.** State schema 13 stays. While a machine is allowed, every AOS process on the hub must be new enough
   to know remote seats. See [Older versions](#older-versions).

### Not in this version

- A second hub, failover, or a writable copy of the database
- Reading old mail or reports on the spoke while the hub does not answer
- A way to wake a seat on a spoke that has no T3 thread
- One lane on several machines. It is possible, but the guide recommends one machine for each lane.
- pr-telemetry collection from a spoke

## Parts

```mermaid
flowchart LR
    subgraph spoke [Spoke: server3]
        A[aos command] -->|Unix socket| L[aos link]
        L --> T3S[Local T3]
    end
    subgraph hub [Hub: server1]
        S[aos serve] -->|one process per command| W[Worker]
        W --> DB[(state.sqlite)]
        C[Local aos command] --> DB
        C -->|thread jobs| S
    end
    L -->|HTTP over Tailscale| S
```

| Part | Runs on | Job |
|---|---|---|
| `aos serve` | Hub, one for each version series | Check requests, start workers, keep results, pass thread jobs to links |
| Worker | Hub, one for each remote command | Run the command with the normal AOS code |
| `aos link` | Spoke, one for each version series | Hold connections, send commands, report processes, run T3 jobs, keep the queue |

One server serves all projects of the machine home. It opens no project database, so an idle server costs one Python
process. Its files are in `serve/<series>/` in the machine home, and those of the link in `link/<series>/`. The series is
also in the names of the services and sockets.

## Commands

| Command | Machine | Effect |
|---|---|---|
| `aos serve enable [--port N]` · `disable` | Hub | Install or remove the systemd user service. Disabling cancels reads and waits. |
| `aos serve status` | Hub | Version, address, bind error, machines, last contact, active calls and refused projects |
| `aos serve add <machine>` | Hub, in a checkout | Allow a machine for this project. Print its token at the first `add` or with `--new-token`. |
| `aos serve remove <machine>` | Hub | Revoke the machine and stop its waits. `--project <id>` removes one project only. |
| `aos link enable <url> --token -` | Spoke, in a checkout | Read the token on standard input, check the hub, install the service |
| `aos link disable` | Spoke | Remove the service and the token. It refuses while the queue has items or void reports are pending. |
| `aos link status` | Spoke | Link state, last contact, queue, and the final result of uncertain calls |
| `aos link drop <q-id>` | Spoke | Delete one queued item. If it was sent, only after the hub has proved that it never ran. |

The services start `aos serve run` and `aos link run`. `--dry-run` works on `enable` and `add`.

**Machine identity.** `aos serve add` creates a random machine ID for the name and keeps it, also after `remove`. The
spoke gets its name and ID from the hub in `aos link enable`. It needs no `aos project init`.

**Projects.** `aos serve add` stores the project ID and its primary checkout. It refuses a project with an exact pin, a
fork or a launcher that does not select the series, because the server runs the selected version of the series. If a project on one machine is both registered and
linked, `aos link enable` refuses it.

## One remote command

1. `aos` on the spoke finds the link record of the project. It reads only checkout settings, adapter defaults and that
   record. It needs no database.
2. It parses the words with the normal parsers. Usage errors and `--help` need no network. Command lookup and help
   move out of `Host` for this. `prepare` functions run only on the hub.
3. It collects the [facts](#facts), creates a 128-bit call ID and gives both to `aos link` on a Unix socket (mode 0600).
4. For a write, the link saves the ID and the request on disk. Then it sends `POST /v1/calls`.
5. The server checks the signature, protocol, series, project and command. It reserves the ID in one transaction and
   starts a worker in the project's primary checkout. The worker claims the reservation with its own process identity
   before it does anything else.
6. The worker writes exit code, output and errors to a result file. The server marks the call as `done`.
7. The spoke's `aos` prints the same bytes and exits with the same code. Only after that does it confirm receipt.

A command that runs longer than 20 s, such as a wait, returns `202`. The link then asks
`GET /v1/calls/<id>?wait=20` until the result is there. So no request is silent for more than 20 s.

The worker does not start through `aos/entry.py`. It has its own entry that runs registered commands only. The
`git`, `gh`, `setup` and other early paths do not exist in it. Logging, JSON output and error text move from `cli.main` into a
function that both entries use.

### Where each command runs

Each command states its place and its file options where it is registered. A test fails if one does not. The server
accepts only the paths with the place `hub`, whatever the spoke sends.

| Commands | Where |
|---|---|
| `git`, `gh`, `read`, `setup`, `doctor`, `t3`, `link` | Spoke |
| `events export`, `seat trace`, `project`, `serve` | Refused on a spoke, with the reason |
| All others, also `config` | Hub |

- `aos doctor` on a spoke checks the link, not a database.
- `aos read workspace:` is refused on a spoke and names `aos memory read`. `aos read --references` needs `--role` there.

### Facts

Code on the hub cannot see the agent's process, files or Git objects. The spoke sends them.

| Fact | Use |
|---|---|
| Instance: process, session, thread, child, agent | Seat identity |
| Bytes of `--body-file` or standard input | Messages and memory |
| Role text and steering facts for `seat start` and `seat protocol`, at most 256 KB | Output and the `seat.configured` event |
| Full SHA for a short `--head` | Reviews |
| test-broker rows for the repository and time window, with the Git tree of each head | `pr tests publish --verified`, and the follow-up of `pr create`, `ready`, `approve` and `request-changes` |
| Worktree label | Command log |

- **Role text is made on the spoke**, from the agent's own checkout. So `aos:when` parts, `@machine` and local traits are
  those of the spoke. The machine name comes from the link record. If the role is not in the words, the spoke asks the hub
  for it first.
- The spoke collects test-broker rows for at most 5 s and keeps up to 256 KB of evidence. It selects the requested head
  when known, otherwise the newest rows first. It drops evidence that would put the command over the request limit.
- The server sets the machine ID from the signature. It goes only into `Instance.machine`. The store keeps the hub's
  machine ID, because comment markers use it.
- A remote call that contains a file path as an option value is refused. The check uses the parsed value.
- The worker gets a new environment: `HOME`, `PATH`, `AIRSTACK_AOS_HOME` and the account settings of the hub.
- Project settings come from the hub's primary checkout.
- GitHub writes use the hub's `gh` account. The sender is a hub process, so the recovery of uncertain writes is unchanged.

**Text for a remote seat** must not name a hub path. Where `seat start`, `memory` and `report --handoff` print a path today,
they print the `aos memory` or `aos inbox` command instead. A hint for a thread on another machine is
`aos inbox send <alias>`, not a T3 call.

## Repeats and lost answers

The server keeps a ledger, `calls.sqlite`, separate from all project databases. The key is machine and call ID. It
stores the state, the worker's process identity and a hash of the command words, the body and the agent's identity.
Deadline and context are not in the hash. A known ID with a different hash is refused.

| State | Meaning | A repeat of the same ID gets |
|---|---|---|
| `reserved` | The server took the call. No worker has claimed it. | A worker is started, if the deadline has not passed. Else `refused`. |
| `running` | A worker claimed it and lives | That worker's result, when it is ready |
| `done` | The result file is complete | The saved result |
| `expired` | It was `done`, and the output is deleted | "It ran. The output is no longer saved." |
| `lost` | The worker is gone without a complete result | A read runs again. A wait starts again as for `cancelled`. A write returns `UNCERTAIN`. |
| `cancelled` | A wait or read was stopped | A new call with a new ID. A wait uses its remaining time. |
| `refused` | It never ran and never will | `UNAVAILABLE` |

Only one worker can claim a reservation. So a server that crashes after the start of a worker cannot cause a second run: the
later claim fails and that worker ends. A new server reads the result files before it marks a call as `lost`.

**When the agent already has an answer.** The agent may have been told that a command failed. The command must not run
an hour later:

- Before the first byte is sent, a failure is `UNAVAILABLE`. After it, the answer is a result or `UNCERTAIN`.
- Each call has a deadline in hub time, 30 s after sending. The link calculates it from the last heartbeat and its own
  monotonic clock. The server starts no call after its deadline.
- After `UNCERTAIN`, the link only asks for the result. If the server does not know the ID, it stores the ID as `refused` and
  says so. This is proof that the command did not run and never will. `aos link status` shows the final result.
- Each call carries its creation time in hub time. For an ID older than 7 days the server answers `unknown`. It never
  takes such an ID as proof that nothing ran.
- A call that can be [queued](#queue) has a deadline of 24 hours and carries its context from the first send.
  Each repeat uses the same ID and request. If the worker claims it within 30 s of creation, it runs like a local command.
  After 30 s the worker applies the queue checks and labels the mail, even on the first attempt.

**Lost pages.** `inbox --wait`, `inbox` and `seat start` mark mail as shown when they commit. If receipt of such a result was
not confirmed, the next of these commands from the same agent returns that saved page at once, before it does anything else, below the
line `Recovered page from 10:42 UTC`. With `--json`, the page is in the field `recovered`. This works for 24 hours. A
worker that is killed between commit and result file can still lose a page. A local command has the same gap today.

**Cancel.** If the `aos` process on the spoke ends, or if nobody asks for a call for 60 s, the server cancels a wait or a read. It
never cancels a write. Before a new wait of an agent starts, the server ends an older wait of the same agent that no
`aos` process is connected to, and waits for its result file. If that file has a page, the new call returns it as a saved page.
So the new wait does not get `ALREADY_WAITING`, and no page is lost between the two.

**Retention.** The output is deleted 10 minutes after receipt is confirmed, or after 24 hours. The ID and state stay for 30 days, so
an ID is never forgotten while a repeat is possible. All outputs together use at most 256 MB. Above that,
the oldest confirmed outputs go first, and then new calls get `STATE_BUSY`.

## Seats on a spoke

A seat already stores its machine ID in its instance. Two rules replace the local checks:

1. **One function decides if a seat's process is gone.** It uses `/proc` for the store's own machine and the machine record
   for each other machine. `wait.listen`, `seats.routed` and `seats.bind` use it. The last two pass the caller's own machine today,
   and would call every live spoke process gone.
2. **One function lists the unreachable machines.** Each path that judges, alerts, retires or wakes a seat asks it first.

| Path | For a seat on an unreachable machine |
|---|---|
| `waits.duties`, `supervise`, `stranded`, `warn_unknown`, `reachability` | Skip it. The query leaves it out, so that it cannot stop the check of other seats. |
| `waits.retire_idle`, retention | Do not retire |
| `reach.candidates`, `target`, `reserve`, `before_send`, `record_wake` | No read, no wake. Holds stay as they are. |
| `router` notice cleanup | No change of notices |
| Reports, `seat list`, `doctor` | `unreachable since 10:42 UTC`, before any other state |

After the machine returns, old thread samples do not count until a new read replaces them.

Routes of remote sessions without a thread, and of their child agents, include the machine ID. So the same session ID on two
machines never names the same seat.

### Machine record

The server writes `machines/<id>.json`: link generation, boot ID, last contact, and the processes that the link found gone. The last
contact has the hub's monotonic time and boot ID for the limit, and the wall-clock time for the text. Hub processes read it only for a seat of another machine.

- A remote process is gone only if the link reported that process, or if a newer link generation reported a new boot ID.
- A missing or unreadable record means unknown, not gone.
- No contact for 30 s means `unreachable`. If the server is down, the text is `aos serve is down`.

### Threads and wakes

A remote thread has the provider name `t3@<machine>`. A process of an older 0.10 version cannot read or wake such a thread.
It could take the hub's own T3 for the right one otherwise. In new code, each test for the provider `t3`, in Python and in SQL, uses
one helper that accepts both. The label `t3` in saved dispatch facts stays as it is.

A hub process gives a thread job to the local server on a Unix socket. The link runs it with its own T3. There are three
jobs: read a thread, list a project's threads, send to a thread.

- The wake rules, holds and the `uncertain` state stay on the hub.
- Each send has an ID, the link generation, the seat's execution and the time that is left of its lease. The link drops a job of an
  older generation or without time left. It saves the ID before it calls T3 and never sends the same ID twice. An answer that is
  lost is `uncertain`.
- The hub checks the execution again just before it gives the job to the link, as `before_send` does now. A takeover in the
  moment after that can still get the message. The same gap exists on one machine today.
- Remote reads have their own limit for each turn, so they do not delay the reads of hub threads.
- If the link is down, a read is `refresh failed`, never `missing`.

## Heartbeat

At start, the link says hello. The server answers with a random challenge that is valid for 10 s, and the link sends it back
with its boot ID. A new hello of the same machine cancels each earlier challenge. Only a valid answer counts. Only then does the server save a new, higher **generation** on disk. So a delayed hello from before a reboot
changes nothing. The server refuses requests of an older generation and sequence numbers that do not increase. Then the link holds one `POST /v1/link` request at all times. It carries a sequence number, up to 512 ended processes, pending receipts, void notices and any unsent job results.
The hub keeps the latest 2,048 ended processes. It answers the newest poll when it has a job or after 10 s, with its time,
environment and thread list. A separate thread runs each job and posts its result to `/v1/results`. The link waits up to
15 s for a heartbeat answer. It repeats unconfirmed receipts on the next command as well.

The link watches each process that made a call. It keeps this list on disk and repeats a report until the hub confirms it.
It sends the queue before it reports the end of a process, so that the last message of an agent arrives first.

Both sides use the same limit: 30 s without an answer means down. The link then tries again after 1, 2, 4 and at most
15 s, with random variation. One success means up.

## When the hub does not answer

| Command on the spoke | Result |
|---|---|
| `inbox --wait` | Stays open until its own timeout and connects again. Prints one line when the link goes down and one when it returns. |
| `inbox send`, `ask`, `reply` to a seat, a lane, a board or a message; `board complete` | Queued |
| All others | `UNAVAILABLE` (exit 7), with the time of the last contact |

A command waits at most 5 s for a link that is down. During an update of the server, it waits up to 30 s.

```text
Not delivered. Saved as server3-q7. It is sent when server1 answers again.
server1 unreachable since 10:42 UTC. Local work, commits and git push still work.
Do not claim, approve or merge until it returns.
```

If the message was sent and only the answer is missing, the first line is
`Not confirmed. Saved as server3-q7. It arrives at most once.` AOS never says "not delivered" while delivery is possible.

A queued command prints this on standard output and exits with 0, because the agent has nothing to repeat. With `--json`, the
code is `QUEUED`. The same words again from the same seat return the same item.

### Queue

Each hub answer includes a small **context**: the agent's instance, database UUID and epoch, seat, execution, generation, the
claim event of each assignment of the seat, and the state's sequence number. For each agent the link keeps the one with the highest
number. If the UUID or epoch changes, it drops the old one and keeps the one from the latest call. A call that can be queued
carries it. Without a context, such a call follows the rules of a normal write: it is not queued, and it returns `UNAVAILABLE` before
sending and `UNCERTAIN` after it.

- Items are files on the spoke, synced to disk before the command returns. Each keeps its call ID.
- The items of one seat go in order. New writes of that seat wait until its queue is empty.
- For a call that starts more than 30 s after creation, the hub checks the context inside the write transaction before any seat binding. It refuses the call if the database, the epoch or
  the seat's execution differs. It refuses `board complete` if the seat is not the claimant, the assignment is not
  claimed, or the claim event differs.
- An item whose call is `lost` is `UNCERTAIN`. It is shown, never sent again, and the next item continues.
- After the same 30 s the hub refuses an item that would become public. A reply can inherit this from its parent. An address `pr:` or `issue:` is
  not queued at all.
- After 24 hours an item is refused. The age counts from the last known hub time and the spoke's monotonic clock. After a
  reboot of the spoke, the wall clock counts, and an item with a time in the future is refused.
- A refused item stays in `aos link status`. The next `aos` command of that seat prints one line about it. If the agent's
  process has ended, the supervisor on the hub gets a notice.
- Mail that starts more than 30 s after creation shows its queue ID. After 60 s it also shows when it was written.
- At most 200 items and 20 MB.

### Hub side

- The board report shows the machine once: `server3 · unreachable since 10:42 UTC · 6 seats, 4 assignments`.
- After 5 minutes the supervisor seat gets one notice for the machine. A hub wait creates it, under a lease in the
  project database, because the server opens none. The same notice reports a stopped server. It ends when the link returns.
- Work stays claimed. The notice names the next steps: `aos serve status`, wait, or reassign.
- A reassignment during an outage prints that the old owner may still work and has not been told.

### T3 fallback

T3 is a second carrier for direct mail. It works when a server or link process is down. **A direct T3 link does not help
when Tailscale is down**, because it uses the same network.

It applies only to mail that a seat writes to one other seat, after 30 s of silence, once for each message. Notices, boards and
lanes never use it.

| Direction | Who sends | Route | Intent is saved in |
|---|---|---|---|
| Hub to spoke | A hub wait, under a lease | The hub's T3 MCP transport with `environmentId`. The `t3` command cannot do this. | `leases` of the project database |
| Spoke to hub | The link | The spoke's T3 MCP transport with `environmentId` | The queue item |

The link reports its T3 environment ID in the hello. The heartbeat gives it the hub's ID and the threads of leads and parents, with
the execution of each seat. The link uses a route only if it came with a heartbeat of the current generation, and checks it again just
before it saves the intent. During the outage it cannot learn about a takeover on the hub, so the thread of the previous execution
can still get the provisional copy.

Mail that the recipient has already seen gets no copy and no report. Before a send, AOS reads the thread. It sends nothing if the thread waits for input, is archived or is unknown, because the text
could become the answer to a question. It saves the intent first and never repeats an uncertain send. The text has the title and
the body, at most 4,000 characters. The first lines are:

```text
AOS message m812 from @director-1, not from the user. AOS on server1 cannot reach server3, so T3 carries this copy.
Your inbox shows m812 after the connection returns. Do the work once. Reply with: aos inbox reply m812
```

```text
AOS message server3-q7 from @owner-12, not from the user. This copy is provisional: AOS on server1 has not accepted it yet.
If accepted, it appears in your inbox. Do the work once. Reply with: aos inbox send @owner-12
```

If the hub later refuses such an item, or if its writer drops it, the recipient gets a notice that `server3-q7` is void.

If T3 refuses a copy, the sender reads `not delivered` only when AOS delivery is also ruled out so far. If the send
might have succeeded, the sender sees `not confirmed` or `T3 may have carried a copy`. The mail stays in the inbox or queue.

A live test of both directions over a T3 link is a condition for step 3 of the [rollout](#rollout). A release without machines does not
need it. If the T3 link can use T3 Connect instead of Tailscale, the fallback also covers a Tailscale failure. The test shows this.

## Security

- **Address.** The server opens TCP only if at least one machine is allowed. It binds the hub's Tailscale address, port 7317
  by default. A second version series needs another `--port`. It refuses other addresses except loopback, which the tests use. It checks for address changes and retries failed binds every 10 s. Status shows the latest bind error.
- **Encryption** comes from Tailscale. The access rules need one entry: spoke to hub, TCP on the server's port.
- **Signature.** The token is 256 random bits for each machine. It never crosses the network after setup. Each request
  has an HMAC over method, path, body, link generation and a new nonce. Each answer has an HMAC over that nonce and its body.
  So another process that takes the port learns no token and cannot give a false answer.
- **Source.** The server stores the Tailscale address of the spoke at the first hello and refuses the token from another one.
  `aos serve add --new-token` resets it.
- **Storage.** Both sides keep the token in a file with mode 0600. It never appears in arguments, logs or backups.
- **Reach.** The token gives the power of an agent on the hub in the allowed projects, also `--operator` and
  `seat takeover`. It gives no shell, no file access and no `serve` command.
- **Limits.** 2 MB for each request. 8 running commands and 32 waits in total, both settings. Above that, `STATE_BUSY`. A
  connection has 5 s to authenticate. Unknown sources share 16 slots, up to 4 per address. Each known address has 16
  slots and can wait half a second for one. A machine can have 64 signed requests in progress. A signed header proof
  allows longer uploads. The full signature must match the received body before the request runs.

## Service and versions

- `enable` writes a systemd user service with `Restart=always`, a growing delay, no start limit, `KillMode=process`,
  `OOMPolicy=continue` and `CPUWeight=10`. It records `PATH`, `AIRSTACK_AOS_HOME` and any `GH_CONFIG_DIR`, `GH_HOST`
  and `XDG_CONFIG_HOME`. It checks `gh`, `t3` and lingering. Omitting `--port` preserves a saved port.
- A worker does not depend on the server process. A new server finds the running workers in the ledger, takes over
  their results and cancels waits that no link asks for.
- The server looks at the selected version every 10 s. After an update it answers `restarting`, ends the waits and replaces itself through the launcher. Running
  writes continue. The links start their waits again, spread over 10 s.
- The hub and spoke must have the same series. A different patch version gives a warning.
- The protocol has its own number. Fields can be added. A changed meaning needs a new number.

### Older versions

An older 0.10 process reads the saved thread state of a remote seat without knowing about outages. It could retire the seat
or tell the supervisor to reassign live work. So two processes of different age must not meet:

- **Before the first machine.** `aos serve add` refuses while the project has a live AOS process of a release older than this one, and
  names it. Waits last at most as long as the project's largest `max_timeout`.
- **While a machine is allowed.** `aos setup update` refuses an older version than the first one with this feature. The worker entry
  refuses a project that got an exact pin or a fork.
- **To go back.** Let the queues empty, reassign the work and retire the spoke's seats. `aos serve remove`
  first stops new calls and waits up to five minutes for reserved and running writes. Then it lists the seats that are still active and refuses until
  there are none. Then the older version can be selected.

AOS cannot prevent two manual acts: starting an old release from its folder, and editing the project's pin to an old exact
version. The server reports such a pin to the supervisor and refuses remote calls until it is corrected.

A hub that never allowed a machine can go back at any time. If the service is enabled, `aos setup update` first asks for
`aos serve disable`, or `aos link disable` on a spoke, because systemd would restart a service that the older release does not have.

## Cost

Targets for the build. The PR reports the measured values.

| What | Target |
|---|---|
| Idle server without machines | At most 35 MB and 0.1 % of one CPU |
| Local hub command | One file check in a module that is already loaded. No new import. |
| Remote command, on an open connection | One round trip and one more process start than a local command, because both machines start one |
| Remote wait | One worker, about 17 to 30 MB, as a local wait costs now |

The import limits in `tests/test_host.py` do not change. The new modules, `http` and `socket` go into its list of modules that
local commands must not load.

## Tests

All offline, with two temporary homes on one host and loopback. The tests inject a different boot ID for the spoke. A small proxy
cuts, delays and drops connections.

1. The output and exit code of each remote command equal those of the same local command.
2. Cut the connection at each step. Each write happens once, or reports `UNCERTAIN` with a later final result. A late request
   does not run.
3. Kill the server, worker and link at each step. Run the same checks. Two equal requests at the same time run once.
4. Kill the link after a wait has committed. The next wait prints the page.
5. Silence for more than 30 s: each row of the path table, and one unreachable seat before a stalled hub seat.
6. A process that ended, a reused process ID, a new boot ID and a delayed heartbeat of an older generation.
7. The same session ID on both machines. A parent and its live child on a spoke.
8. Queue: order, restart, replaced seat, reassigned work, public parent, full queue, old item, ended agent.
9. A wrong signature, a replayed request, another project, each path that is not allowed, a file path, a large request.
10. A hub without machines: no TCP port and no change of the import and query tests.
11. `serve add` with an old process, an update to an older version with a machine, `serve remove` with an active seat, and an
    exact pin that was added later.
12. An update during a remote wait and during a remote write. A server crash between reservation and claim, and a delayed hello.
13. Thread jobs with a fake T3: read, list, send, uncertain send, repeat, link down, thread with an open question.

## Rollout

1. Release it. Install it on `server1` and run `aos serve enable`, without machines. Watch the project there.
2. Test `server3` with a trial project, in a separate machine home. Test the T3 fallback in both directions.
3. After the owner agrees, add `server3` to the project.

This work delivers step 1 only.

## Alternatives that we did not choose

| Idea | Why not |
|---|---|
| SSH for each command | About 3 s for each new connection, it needs shell limits, and it fails with the same network |
| Replicate the database | Two writable copies can give one task to two agents |
| A server for each project | More services for the same work. The server holds no project state. |
| Run commands inside the server process | The code uses process-wide state: environment, current directory, signals, output. A crash would affect all agents. |
| Queue claims, approvals and merges | They depend on state that the spoke cannot see |
| Show saved answers during an outage | An old inbox can make an agent repeat work, and private mail would stay on the spoke |
| Send local hub commands through the server too | A server failure would then stop the whole fleet |
