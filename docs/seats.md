# Seats and assignments

A **seat** is the identity of one agent session. It has a permanent ID, an alias such as `@owner-417`
and an inbox. You do not enroll anyone. The first write or wait creates a seat if the session has none.
Reads and previews never create one.

## Start

```sh
aos seat start owner --assignment a81
```

Start prints the alias, the shared rules, the role guide and the inbox. The role is a name such as
`owner`, not a skill name such as `pr-owner`. A plain `aos seat start <role>` works without an assignment.

Run the same command again after compaction or a restart. It resumes the same seat with its
assignments, follows and open mail. Numbers are never reused.

### Child sessions

| Child | Command | Result |
|---|---|---|
| Its own session | `aos seat start reviewer --return-to @owner-417` | A separate seat that reports to its parent. |
| A subagent in the parent's session | `aos seat start implementer --delegated` | Guidance only. It shares the parent's seat and must not retire it. |

Reviewers and security reviewers always need their own session, so that their evidence is independent.
AOS refuses `--delegated` for these roles.

## How AOS recognizes a session

AOS uses the machine ID, boot ID, process ID and process start time, plus the session and thread IDs
that the harness supplies. It ignores `AOS_*` variables for identity.

- **The old process is gone.** A new process on the same thread or session resumes the seat.
- **The old process is alive, or AOS cannot tell.** AOS treats the new session as a duplicate.
  It moves the seat to the new session and notifies the supervisor once.
- **No harness is found.** AOS uses the parent shell. Repeated calls from one shell share a seat.

Age alone never proves that a session ended.

### A fresh session in the same thread

T3 can start a new session with empty context in an existing child thread. The new session gets its own seat, but the old
seat keeps the thread link. AOS cannot know that one session replaced the other, so it does not move the link.
`aos seat start` names the old seat and its claims. If your session replaced it,
run `aos seat retire @owner-417`. This releases its claims and gives your seat the link. A subagent, or a session that is
not sure, leaves the link alone and asks its parent.

If someone in another thread retired the old seat, run your `aos seat start` command again to take the free link.

Until then, `aos seat list` and `aos report` show `no thread link · thread held by @owner-417` for the new seat.

## Take over a seat

```sh
aos seat takeover @owner-417
```

The caller becomes the current session of that seat. Takeover needs no permission and always works for
an existing seat. The old session gets `FENCED` on its next command. It should send a handoff note to
its parent and stop.

Takeover cannot stop the other process or cancel a request that is already on its way to GitHub.
Check `aos report @owner-417` for uncertain attempts before the next write.

## Assignments

| Command | Effect |
|---|---|
| `aos board assign pr:214 --role owner` | Create a pending assignment. Pass its ID to the new session. |
| `aos seat start owner --assignment a81` | Claim it. A second claimant gets an error. |
| `aos board assign pr:214 --role owner --from @owner-417` | Move the work and its open mail to a new claimant. |
| `aos board release a81` | Return it to pending. |
| `aos board complete a81` | Finish it. Use this for lane work or work that ends before the PR closes. |
| `aos board withdraw a81 --reason "<text>"` | End a pending assignment that nobody will do. |

One assignment can cover several PRs and issues, or one lane.

AOS completes an assignment by itself when all its PRs and issues have merged or closed after the
assignment was created. A reviewer's assignment ends earlier, at its confirmed approval.
If a PR or issue reopens, AOS restores the assignment. `board complete` and `board withdraw` are final.

`board withdraw` returns `CONFLICT` and names the seat when a seat holds the assignment. That seat must release
it first. Reports show `withdrawn` with the reason.

The creator sees a claim at the next wake or inbox view. The claim alone does not wake the creator.

## Seat status

`aos seat list` shows active and parked seats with their roles, threads and states.
It counts retired seats separately unless they still have work or need attention.
Open mail, claims, uncertain writes and wake errors keep a retired seat visible.
Use `aos seat list --verbose` for all seats. `--json` always includes every seat.

| State | Meaning |
|---|---|
| `listening` | A background wait is live. |
| `working` | The session is active now, or was a short time ago. |
| `paused` | The thread waits for a background task or another thread, or was interrupted, failed or snoozed. AOS leaves it alone. |
| `idle-unsettled` | The turn is finished, but the thread is not settled. |
| `wakeable-unsettled` | The same, and the harness process has exited. AOS can wake it for mail. |
| `cancelled` | T3 cancelled the turn, for example at a restart. AOS alerts the supervisor and does not wake it. |
| `waiting` | The harness asked a question. An operator must answer it. |
| `dormant` | The session ended or its thread settled. |
| `parked · …` | The seat follows another active owner’s work or waits up to one hour for a requested fix. The owner asks for a recheck. A new execution, direct message or PR message ends the reviewer’s wait. |
| `archived`, `missing` | The thread cannot continue. Reassign the work. |
| `unknown` | AOS has no clear evidence. |

`aos seat list` reads saved evidence. `aos seat list --refresh` asks for new thread evidence in the
background. Run `aos seat list` again after a few seconds.

`aos seat trace @owner-417` shows what the seat's newest session read and ran. It needs `pr-telemetry`. See
[Trace a session](commands.md#trace-a-session).

When a receipt says AOS will wake an idle thread, the message can trigger that wake only during its first 24 hours.

A `STRANDED` line means that a seat has open work but cannot react. Wake its thread or reassign the work.

`aos ack` of a `STRANDED … dormant` line also stops its repetition for two hours. AOS repeats it earlier if the seat gets a
new assignment or question, its last turn failed, a wake failed, or the seat has a new supervisor. If the seat took
a turn after the first line and is idle with open work when the two hours end, AOS sends the line again. A seat that takes
no turn gets one line only.

## Retire

**Automatic.** AOS retires an idle seat when its thread settles (never while it is unsettled), or when its process has exited and the
grace period is over. It keeps a seat that has claims, open mail, follows, uncertain attempts, a live wait
or an active child. An automatically retired seat resumes at its next turn and still receives mail.

**Explicit.** `aos seat retire` ends your own role. It returns `CONFLICT` while you hold an assignment.
A supervisor can run `aos seat retire @owner-417` after the seat's wait has ended. This releases its
unfinished assignments and fences the old session. Only a new `aos seat start <role>` continues managed work.

## Public identity

AOS adds a hidden marker to each GitHub comment it sends. The marker has the project ID, seat alias and
machine alias. It shows who wrote the comment. It is not an access check.
