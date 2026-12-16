# The wake

Contents: The loop · What woke you · The sweep table · Settled threads · Seats and designs · The stop rule.

## The loop

Before every wake, including a server restart, verify `whoami --seat` with the active execution. On a refusal
stop owned tasks and alert the owner privately. If paused, do not dispatch, enable a switch or rearm a watch.
Check `aos fleet check` before arming. A protected pause also counts as paused everywhere below.
Only a current owner resume can lift the pause.

Every wake: at most one sweep and one round of acts, never a foreground wait.

1. Handle landing offers per [Landing supervisor](../../pr-protocol/references/scheduling.md#landing-supervisor). Read what "What woke you" (below) names. Most wakes then run `aos board sweep`. Add one to `wakes:`.
   `settled-checked:` 45+ minutes old: also ask a `summary` reader for Settled threads.
2. Read the sweep's BOARD line:
   - A newer claim than yours, from a thread that is not yours: post `stand-down`, stop the
     watch, disable the dead-man's switch, tell the owner, stop.
   - No claim from you on the board: post your `director-claim`.
   - `rotate=due`: do steps 3 to 5 on this board first, then queue hygiene ([Scheduling](../SKILL.md#scheduling), step 7).
     Then run `aos board open`, post your claim on the new board, set `board:`, and move the Log
     ([Seats](seats.md#the-state-file)). Wake each lane: `Board rotated to #<new>.` Then rotate ([Rotation](seats.md#rotation)).
   - `open_boards=` lists more than one board: `aos board close <n>` each one that is not current.
3. Act on each sweep line (The sweep table). Exit 2: act on the lines that printed only.
4. Seats and designs (below). Regenerate the title of each `regen` seat that has answered once
   ([Launch templates](seats.md#launch-templates)).
5. Update the Plan if anything moved. Rewrite the state block and append to the log as you act, not at the
   end.
6. Run `aos board ack <id>` with the sweep's `MARK` id, if any.
7. Unless this wake stopped you, paused you or ended the goal, run `aos board watch --rebase`
   ([The watch](seats.md#the-watch)). `WATCH-REBASED`: done. `WATCH-NONE`: arm it.
8. Write to the owner only as [Then stop](../SKILL.md#then-stop) says.

## What woke you

Key on the watch's exit code and its last `WATCH-` header line. Exit 3 means an instrument failed: two failed polls
in a row, or a command not found (`WATCH-EXIT|instrument`). A `WATCH-ERROR` above a `WATCH-CHANGE` is a read
that failed once, then held. `WATCH-ERROR|board-sync` (the project board's sync, `AOS_PROJECT`) never wakes you; seen at
two wakes in a row, put it under **For the owner**. `--status` shows it as `last_sync_error=`, which is no fault.

| wake | read | then |
| :--- | :--- | :--- |
| `WATCH-CHANGE` | its lines: `EVENT` acts, `+` new lines, `-` lines gone | the loop |
| `WATCH-HEARTBEAT` | nothing | `aos board heartbeat`, then the loop |
| `WATCH-ERROR`, exit 3 | its lines | `aos board sweep` once. Fails too: **For the owner**, re-arm. Two such wakes in a row: tell the owner |
| `WATCH-EXIT\|instrument`, exit 3 | the command it names | a command is not on the watch's `PATH`. A re-arm in the same `PATH` fails at once. Fix the `PATH`, then arm. You cannot: tell the owner |
| `WATCH-CLAIM` | the thread it names | as for a newer claim (the loop, step 2) |
| `WATCH-BUSY`, exit 4 | its `session=` | yours: nothing. Not yours: arm with `--takeover` |
| `WATCH-STOPPED` | nothing | `paused: yes`: nothing. Else `aos board watch --status`: `WATCH-NONE`, arm it; `WATCH-RUNNING` (any session), nothing. No `--takeover` here: Resume takes a watch back |
| a seat's message | the message | act on it (`design-done`: [Designs](seats.md#designs)), then the loop |
| a kept reader's answer, or a designer's answer | the answer | act on it (designer: [Designs](seats.md#designs)), then the loop |
| the dead-man's switch | nothing | `paused: yes`: end. Else `aos board watch --status`: `WATCH-RUNNING` of any session (also another session of this thread) with no `last_error=` less than 10 minutes old, end, with no takeover; `WATCH-NONE`, arm it, then the loop. A `last_error=` less than 10 minutes old is a fault: the watch runs, but its reads fail. `aos board sweep` once. Fails too: **For the owner**. Then arm with `--takeover`, and the loop. Its prompt runs these checks before it loads the skill ([The dead-man's switch](seats.md#the-dead-mans-switch), step 3) |
| the owner | the message | [Owner message](../SKILL.md#owner-message) |

**A rule with a time in it** (a STALL wake 20 minutes ago): arm with `--max-m` = the smaller of 45 and the
fewest minutes left on any such rule (`--takeover` to change it). The watch wakes on a line change, not on
a line that stays.

**A seat's liveness** without a fresh reader answer: read its thread (`OP|message-seat`, "Read a seat").

## The sweep table

| line | action |
| :--- | :--- |
| `EVENT register`, `EVENT directive` | none |
| `EVENT lane-report` | triage each new `followups:` issue, then group and queue them as batches ([Scheduling](../SKILL.md#scheduling), step 4). A decision the lane needs: a `directive` (yours, or the owner's answer via **For the owner**) |
| `EVENT lane-report` naming a red gate, or a red CI run on main | `aos board main-red set --note "<run or gate commit>" [--issue <n>]` (`--issue`: the issue that tracks the red; a land run of a PR that closes it goes on as the fix) ([Main is red](../../pr-protocol/references/active-board.md)). Only you set and clear it. Then as for `MAIN-RED\|set` |
| `EVENT design-done` | review the design ([Designs](seats.md#designs)) |
| `EVENT stand-down` | none; the next sweep shows the lane |
| `NEW` | triage now ({{AOS_DOC_ISSUE_TRACKER}}), then schedule or leave it. Owner keeps it off the board: `aos board offboard <n>` |
| `UNLANED` | add the `lane:<x>` label of its area |
| `LANE … IDLE` | schedule work for the lane, if any serves the goal |
| `LANE … WAITING` | thread settled, failed or cancelled: reconcile its children and continue its seat before dispatch. Idle and no wake in `woken:` in the last hour: wake it. Running: none |
| `LANE … UNSEATED` | verify no incumbent in fleet state before launch ([Launch templates](seats.md#launch-templates)) |
| `LANE … BUSY` | none, unless its thread is dead: as for WAITING |
| `SEAT\|duplicate` | tell the owner which sessions share the thread; the owner ends the extra one. With no `\|unverified`: arm nothing until one remains |
| `QUEUE-LOW` | queue the lane's next items ([Scheduling](../SKILL.md#scheduling), step 5), if any serves the goal |
| `FLAG … SPLIT-ASK` | route to the authorized decision maker. A ruling that files or frees an issue: triage and schedule it |
| `STALL … SPLIT-ASK` | as for other `STALL`. Only a tagged ruling clears it: ask the lane to post it tagged |
| `FLAG` | none |
| `FLAG … REVIEW … stack_top=<p>` | none; act on the top PR `#<p>`'s own `REVIEW` line |
| `STALL … NOSTART` | wake the lane once, naming the PR. Still stalled 15+ minutes after: **For the owner** |
| `STALL … REVIEW … lane_busy=yes` | none. At 90 minutes, wake the lane, at most once an hour |
| `STALL … REVIEW … lane_busy=no` | wake the responsible supervisor once and record its route. On confirmed loss reconcile the owner before replacement. Never dispatch a competing owner |
| other `STALL` | wake the lane once, arm with `--max-m 15`. Still stalled 15+ minutes after: **For the owner**. Never adopt a PR that is merging |
| Landing stall or lost receiver | inspect `aos board landing show`. Follow "Landing supervisor". Never force a release or let a lane take a turn |
| `MAIN-RED\|set` | confirm main green before `aos board main-red clear`. Otherwise verify a named fix is assigned. Only its owner queues it with `--main-red-fix` |
| `COLLIDE` | one `directive` per lane (`--lane <x>`): the PR with more files merges first, the other waits. Or add `held`, with its release under **Holds** |
| `ORPHAN … age_m≥30` | check active reservations and route unowned work to a direct owner or its lane once authorized. Owner keeps it off: `aos board offboard <p>`. Otherwise **For the owner** once, recorded in the state file |
| `INSTRUMENT` | run the sweep again once. Still failing: tell the owner |

"Wake" = `OP|message-seat` to the lane's `thread=`, in its default form. Post each order that changes lane work
as a `directive` before you wake the lane. For a hold, set the control first. Wake each affected
lane once with the board and comment ID. Keep the order on the board. For other wakes, name the
board and the change you posted.

Post a directive with `aos tag <board> directive --lane <x> --body-file <f>`, or `--lane all`.

## Settled threads

On a `WATCH-HEARTBEAT` wake and at Resume, brief a `summary` reader ([Readers](readers.md)) with `settled-seen:`, your
own thread id, and this list:

1. The steps from your runbook's `OP|settle`, "Settled threads", copied: list each thread settled after
   `settled-seen:`, and read its last answer.
2. Answer one line per thread: `<threadId> <settledAt> done` or
   `<threadId> <settledAt> followups: <one line each>`, or `question: <the priority or scheduling question>`.
   Then the newest `settledAt` read.
3. Liveness: the status of each `thread=` you name (live `launched:` seats and LANE lines).

On the answer:

- Follow-ups: find or file each issue ({{AOS_DOC_ISSUE_TRACKER}}), and triage it. Then group and queue
  them as batches ([Scheduling](../SKILL.md#scheduling), step 4). Post them once:
  `lane-report --lane director`, with the thread's link and a last line `followups: #n, #m`.
- A question: answer in a `directive`, or under **For the owner**.
- See [Dead seats](seats.md#dead-seats).
- Then set `settled-seen:` to the newest `settledAt` read, and `settled-checked:` to now. An answer you have
  not acted on leaves both unchanged.

## Seats and designs

A seat is live when its `launched:` entry is not `done` and its thread is not dead. Live seats and
`designers:` entries count against the budget. Seat each `UNSEATED` lane. Budget room left: launch a
designer for the best `DESIGN` line from `aos board candidates` with `taken_by=none` and no
`designers:` entry for it ([Designs](seats.md#designs)).

## The stop rule

When nothing is queued, no lane PR is open, `designers:` and `security:` are empty, no direct assignment, grant, merger or unresolved effect remains, and no candidate serves the goal:

1. Post a `directive --lane all` to stand down, and wake each lane.
2. On later wakes, clear each dead seat (`stand-down --lane <x>`).
3. When every LANE line shows `coordinator=none`: write your session report (pr-session-report, with
   [session report](session-report.md)), run `aos board close`, stop the watch, disable the dead-man's switch, and
   tell the owner the goal is met.

You stay the repo's director: the owner's next message starts the next goal.
