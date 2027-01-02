# Spec: one background worker for all waits

Status: proposed, not planned now. It is a starting point, and the [open points](#open-points) come before a build.
[Issue #573](https://github.com/airstack/pr-skills/issues/573) says what restarts the work. It extends [`aos serve`](aos-serve.md).

## Open points

Two reviews found that the text below is not ready. It still has the first version of these parts.

| Part | What to solve |
|---|---|
| Fresh owner file | It proves that a turn ended, not that work was done. Hung jobs, full slots, a failed start or a repeated error must end the ownership. |
| Clock | A file time can lie after a clock change. Use the boot ID and a monotonic time. Bound `counter_ms`, or the takeover can need more than 15 s. |
| Job slots | One runner with two slots replaces many waits with two each. It needs about six slots, with a limit for polls. |
| Wakes | They run inside a turn and can take longer than the owner limit. Run them as a job. |
| Account and environment | A token that exists can still fail. T3 needs `T3CODE_HOME` and `t3` in `PATH`. Check `gh` and T3 before ownership, and report a lost login before a shared backoff. |
| `sync` helper | A stopped helper blocks the runner. Check its lease again, as other waits do today. |
| Hung or old runner | The server must kill it. A runner that ends releases its lock before it waits for its jobs. |
| Switch | Older releases refuse an unknown machine setting. Put it in `serve/<series>/settings.json`. |
| Fork parent | The process that starts a job must also stop and reap it. First measure a runner with the present way to start jobs, then the fork server in `aos/host/processes.py`. |
| Start locks and the release lock | Jobs inherit them today. "Close all files" would drop them. |
| Logs | Job records need the log context of a command. The runner needs its own. |
| Cost targets | Say whether `gh` and log processes count. |
| Tests | Make the times and the clock parameters, so that each test ends in a few seconds. |

## Goal

Each `aos inbox --wait` also does background work for the whole project: it polls GitHub, checks the other seats, sends
wakes and cleans up. With many waits, each one looks for the same work and starts its own Python processes for it.

With `aos serve` enabled, one **runner** for each project does this work. The waits only watch for their own mail.

### Measured on `server1`, v0.10.41, 12 cores

| What | Value |
|---|---|
| All AOS processes, 60 s | About 0.7 of a core |
| Job processes (`aos.host.duties`), three samples of 40 to 60 s | 0.3 to 0.8 of a core, 1.6 to 4.8 starts per second |
| Repeated starts of the same job within 30 s | 139 of 171, with 21.1 of 26.9 CPU seconds |
| CPU of a new Python with the job modules | 138 ms |
| CPU of a fork from a process that has them loaded | 2 ms |
| Real memory (PSS) of one wait and its log process | About 16 MB + 8 MB |

### What changed since then

Two fixes removed most of this cost, also on machines without a server. In v0.10.43 a wait reserves a job before it starts
the worker. Since v0.10.44 a poll job reads GitHub over one direct connection and no longer starts `gh` for each request.
Mean of six samples of 50 s on the same project:

| Share of one core | v0.10.43 | v0.10.44 |
|---|---|---|
| `gh` started by poll jobs | 0.67 | 0.02 |
| Python of the jobs | 0.20 | 0.23 |
| Waits | 0.11 | 0.10 |
| Commands | 0.20 | 0.26 |
| All AOS processes | 1.21 | 0.70 |

This design could save an estimated 0.15 to 0.2 of a core of the rest. It adds up to 45 MB of memory for each project. That is
not enough for its parts at the present number of agents.

### Rules

1. **The server stays optional.** Without it, the waits do the work as now. No command needs the server to succeed.
2. **The owner file only saves work. It is not a lock for correctness.** Database leases still decide who does a job. Two
   workers at the same time cost CPU and cause no double effect.
3. **No silent gap.** If the runner stops or hangs, the waits take over in at most 15 s.
4. **Same code.** The runner and the waits use the same `Duties` class. There is no second scheduler.
5. **Same conditions.** Background work happens only while the project has a live wait, as now.
6. No change of the schema or of commands.

### Not in this version

- Local commands through the server. A server failure would then stop all agents.
- A smaller wait process, or a push from the server to a wait. Measure again after this step first.
- The log process of each command.

## Parts

```mermaid
flowchart LR
    W[aos inbox --wait] -->|own counter| DB[(state.sqlite)]
    W -->|"project needs a runner"| S[aos serve]
    S -->|one for each project| R[Runner]
    R -->|scans, wakes| DB
    R -->|asks for a job| F[Fork parent]
    F -->|one fork for each job| J[Job]
    J --> DB
```

| Part | Job |
|---|---|
| `aos serve` | Starts at most one runner for each project and restarts it. It still opens no project database. |
| Runner | One process for each active project. It runs the turns of `Duties`, holds the owner file and stops a job that is over its time. |
| Fork parent | A child of the runner with the job modules loaded. It has one thread and never opens a database. It forks one process for each job. |
| Job | Runs `duties.run(spec)` as now, in its own process |

**Why a fork parent.** A SQLite connection must not cross a fork. So the process that forks never has one. A job is still a
separate process: it has its own lease holder, it can be killed, and a crash affects nothing else. The fork parent
starts before the runner opens the database. It closes all files that the job does not need.

**Jobs that stay as they are.** `sync` has its own process and start marker. The runner starts it as a wait does.

## Who does the work

The runner owns `state/duty.owner`:

1. It takes an exclusive `flock` on the file and keeps it. So a project has at most one runner.
2. It sets the file time after each completed turn, at most once per second. The turn itself does this, not a separate thread. So a
   runner that hangs looks dead.
3. On a clean stop it sets the file time to 0. The waits then take over at once.

The file is **fresh** if it is a regular file of the same user with one link, and its time is less than 15 s old and not
in the future. This is the test that `duty.scan` uses today.

| Process | Owner file is fresh | Not fresh |
|---|---|---|
| Wait, each turn | Checks its own process and counter. No scan, no directives, no job. | Full turn as now |
| Command that writes | Sends its own wakes. No other background work. | One turn as now |
| `--refresh-threads`, and the thread read after `seat start` | Starts the job itself, as now | As now |
| Wait of an older 0.10 version | Does not know the file and works as now | As now |

The check costs one `stat` for each turn.

A wait that finds the file fresh stops no job that it already started. It still reaps these jobs and enforces their time limit.

The waits take over without coordination. They share `duty.scan` and the job reservation, so one scan runs every 5 s for
all of them, as now.

## Start and end of a runner

1. A wait whose owner file is not fresh sends the project ID and its checkout to the server's Unix socket. It does this at
   most once every 10 s, with a limit of 50 ms for the connection, and ignores each error. Without a socket file it does nothing.
2. The server resolves the project in its **primary checkout**. It refuses an exact pin, a fork and another series, as for
   remote calls. The waits of such a project work as now.
3. The server starts the runner with its own version and with the environment that it uses for remote workers.
4. The runner checks its [account](#account). Then it takes the lock, does a first turn and sets the file time. Until
   then the waits work.
5. The runner ends when the project has had no live wait for 60 s.

After a failed start or a crash, the server waits 1, 2, 4 and at most 60 s before the next start of that project.

**Settings.** The runner uses the project and machine settings of the primary checkout. Every 10 s it compares the
files that these settings came from. If one changed, it finishes its jobs, ends cleanly and is started again.

**Update.** When another version is selected, the server tells its runners to end. They start no new job, set the file time to 0
and end when their jobs are done. The new server starts new runners. During this time the waits do the work.

**Server crash.** The runner holds one end of a pipe to the server. If the server dies, the runner ends cleanly. Jobs that
run finish by themselves, as jobs of a dead wait do now.

## Account

Today a job uses the environment of a wait. The runner uses that of the service. If the service cannot log in to GitHub, all polls
would fail while all waits rely on the runner. So:

- Before the runner becomes owner, each source provider confirms that it has a usable login, without a network request.
- If not, the runner does not start, and `aos serve status` shows the reason. The waits keep the work.
- If polls of the runner fail for lack of a login later, it gives up ownership and the same rule applies.
- A GitHub limit or a network failure is not such a case. It would hit the waits too.

If the GitHub account of the service differs from the one in the project settings, this counts as no usable login.

## Wakes

A wake from a wait depends on that wait's own thread and environment only to exclude itself. The runner has no
thread, so it passes an empty sender, as jobs do now.

## Load on the service

The service has `CPUWeight=10` today. Under load the runner could then get too little time and lose ownership again and again.
The unit gets the default weight. `aos serve enable` writes it. Until then, the old unit still works: the 15 s limit protects it.
`aos serve status` says when the unit file is out of date.

## What an operator sees

- `aos serve status` lists for each project: runner process, start time, last turn, running jobs, and why a project has none.
- `aos doctor` shows who does the background work: `runner` or `waits`.
- The server log gets one line for each start, end and failure of a runner. There is no notice to agents, because nothing
  is broken for them.

## Cost

Targets. The PR reports values before and after, with 12 waits and 130 active sources.

| What | Target |
|---|---|
| Wait with a fresh owner | At most 0.5 % of one CPU |
| Runner and fork parent, without jobs | At most 2 % of one CPU and 45 MB PSS for each project |
| Start of a job | At most 15 ms of CPU before its own work |
| All background work | At most half of its CPU on v0.10.44 |
| Local command without a server | One `stat`. No new import. |

If the last but one target is missed, the change is not worth its parts, and we do not merge it.

## Tests

All offline, with temporary homes.

1. 12 waits and a runner: each due job starts once, and no wait starts one.
2. Stop the runner with SIGSTOP. The waits take over in 15 s. After SIGCONT, both run and no effect happens twice.
3. Kill the runner, the fork parent, a job and the server, each at each step. No source stays blocked longer than its lease.
4. Two servers or two runners start at the same time. One gets the lock.
5. No server, a dead socket, a socket that never answers: a wait behaves as now and loses at most 50 ms every 10 s.
6. A job over its time limit is killed. A job sees no file of the runner.
7. An exact pin, a fork, a missing login, a login that ends later, a changed setting.
8. An update while jobs run. An older wait next to a runner.
9. Owner file: a symlink, a second link, another user, a future time, a clock that jumps.
10. Mail, a board notice, a wake and a dead seat take no longer to arrive than without a runner.

## Rollout

1. Measure again. The fix of the repeated starts is in v0.10.43.
2. Release this. The runner is off by default. Turn it on for one busy project and measure for one day.
3. Make it the default. Keep the setting.

## Alternatives that we did not choose

| Idea | Why not |
|---|---|
| Waits start the server if it is down | systemd restarts it. Many waits that start it at once would compete. |
| Run the jobs as threads in the runner | A hung request could not be stopped, and a crash would end all jobs |
| The server does the scans itself | One slow or damaged project would stop all projects and all remote calls |
| One wait becomes the owner, without a server | It saves the repeated scans, but each job still needs a new Python, and ownership moves each time a wait ends |
| A database lease instead of the file | Each renewal is a write, and the waits would read the database to check it |
