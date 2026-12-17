# Delivery and progress supervision

The watcher checks unacknowledged work every five seconds. An independent
switch reads the same obligations directly from state, even when the watcher
has exited. Neither path reads diagnostic history.

## Check a fleet independently

Use an independent operator schedule, or run from a bound director or queue
root. The switch does not need a running wait, a seat's environment variables
or a GitHub session.

```sh
aos --repo-root . --operator watch overdue
aos --repo-root . --as director run-1 watch overdue
```

The switch opens the existing state database read-only. It probes the
watcher's status socket with a half-second timeout. It never starts the
service, acknowledges a delivery or appends to history. It checks generation,
source health and overdue work even when the service responds normally.

| Exit | Meaning |
| --- | --- |
| 0 | No current alarm, or deliberate manual mode. Check `state`. |
| 1 | Check `alerts` and `next`. A dead service, wrong generation, degraded or stalled source, or overdue root work needs attention. |
| 2 | State could not be checked. Verify enrollment, role and configuration. |

`overdue` counts scopes waiting at least one grace period. `operator_due`
counts those that passed every supervisor's grace. `oldest` lists up to 16
scopes with operator attention first. The report returns reason codes, ages
and scopes. It excludes tokens, message text and PR bodies. The equivalent
read operation for SDK clients is `supervision.health`. It reports durable
work only. The CLI adds the service probe.

## When a seat misses a wake

At 120 seconds an unacknowledged reviewer wake alerts its owner. The
coordinator becomes eligible at 240 seconds and the director at 360.
After another 120 seconds the operator switch reports `overdue-root`.
An unacknowledged directive follows its coordinator's chain. A lane
between coordinators goes to the director or queue root. Work addressed
to a root reaches the independent switch at 120 seconds.

Supervisors receive `supervision.overdue` with a subject of the form
`supervision/alert/seat/CHILD/PARENT` or `supervision/alert/lane/LANE/PARENT`.
Check the recipient and original source. If needed contact the receiver
directly. Acknowledging the reminder clears only that supervisor's copy.
The original recipient still needs to process and acknowledge its work.

The oldest eligible delivery represents each scope. A single pending
reminder at each level keeps its token. Reminder delays double from four
minutes up to one day. The original recipient's acknowledgment, source
replacement or resolution clears obsolete reminders at the next tick.
The authority checks the pending snapshot on commit so a concurrent
acknowledgment cannot create a stale alert. Reminders never trigger more
reminders in their own right.

A fleet, lane or receiver pause, a handoff freeze or manual mode suspends
relay. Recognized PR and issue subjects also respect their scoped holds.
A pause observed by the worker gives the receiver a fresh grace period
when it resumes. Pending work remains intact. A hold created and released
between two ticks is invisible to the timer. An ordinary delivery handled
within its grace period needs no extra timer write.

## When work stops after a wake

Stall timers measure runnable work even after a seat acknowledges every
delivery. Each seat starts with a 30-minute interval. A director, queue
root or operator can choose a different interval (5 to 1440 minutes) and
enable a fleet quiet alert.

```sh
aos --repo-root . --operator quiet on --minutes 15
aos --repo-root . --operator quiet status
aos --repo-root . --operator quiet off
```

The worker starts a timer on the first tick with runnable work. After one
interval it alerts the closest active supervisor with `supervision.stall`.
An owner in a lane reaches its coordinator after one interval, the director
after two and the independent switch (`stalled-root`) after three.
At the final supervisor, reminders back off to at most one per day.
The switch checks existing timers even when the worker has stopped.

A bundled projection marks real progress in the same transaction as a
changed PR head, review result, decision transition, completed work effect,
board read or assignment release. The first observed head is a baseline.
Polling, delivery receipts, heartbeats and alerts never reset a work clock.
Progress by a different seat can reset the fleet quiet clock while an
individual stall continues.

| Current work | Whose timer runs |
| --- | --- |
| Unread board order or open external effect | Responsible seat |
| Reserved assignment | Dispatching supervisor |
| Open, dispatched assignment | Owner, or active implementer while building |
| Pending ruling with a current receiver | Ruler until the deadline, then requester |
| Active review of the same head | Pending readers, or owner if a reader vanished |
| Completed review or queued landing with pending CI | Nobody for that PR while the observation is fresh (under 120 seconds) |
| Eligible queued landing | Landing root if the queue has no current grant |
| Current landing grant | Merger, or root if the grant is uncertain or expired |

A seat may have more than one reason to run. Idle seats do not accrue
time. Observed pauses, freezes and manual mode suspend the applicable
timers. Work that resumes gets a fresh interval. Activity outside AOS,
such as an uncommitted edit, is invisible.

With quiet alerts enabled, an interval with runnable work and no progress
raises `supervision.quiet` for the director or queue root. A simultaneous
stall to that root covers both alerts. Reminders double their delay up to
one day. Turning quiet alerts off restores the default individual interval.

`quiet status` and `supervision.health` report `runnable`, `deferred`,
`stalled`, `operator_stalls`, up to 16 `stalls`, `quiet_minutes` and
`quiet_due`. A quiet alert remains due until progress or an idle period.
Alerts grant no authority to mutate work or replace a receiver.

## Record an external dependency

A bound seat can defer its own stall timer for 1 to 1440 minutes while
waiting on `approval`, a `dependency` or an `external` action. Reuse the
same request on retries. Only one wait may be active per execution.

```sh
aos --repo-root . --as owner run-1 call supervision.defer '{"request":"approval-42","reason":"approval","minutes":30}'
aos --repo-root . --as owner run-1 call supervision.resume '{"request":"approval-42"}'
```

Expiry, verified progress or replacement of that execution also ends the
deferral. This wait never acknowledges or suppresses deliveries. Keep the
ordinary watch armed. A late delivery still escalates after 120 seconds.

## Local contention

A revision conflict means a concurrent update won. The source reports
`contended` and retries at its normal interval. The last complete
observation keeps its original timestamp. Real source errors use bounded
exponential backoff. A disconnected client attempts to reconnect within
its original deadline plus startup allowance. Explicit shutdown returns
exit 2 to a blocked background client with a manual check instruction.

## Repair a stopped watcher

Run `aos --operator service watcher repair` to inspect the registration.
If the process has stopped and the marker remains, repeat with
`--generation ID --revision N --force` using the values just returned.
Repair requires the owner lock to be free and the registration to be
unchanged. It preserves pending deliveries. The next watch can start a
fresh service.
