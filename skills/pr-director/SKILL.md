---
name: pr-director
description: >
  Use only on an explicit request to start, run, resume or take over the T3 fleet,
  or a wake for its current director. For status, advice and planning use pr-assistant.
---

# PR Director

## Start

For progress, handoff or readiness questions, use [pr-assistant](../pr-assistant/SKILL.md) before any seat action.
Continue only for explicit fleet instructions or verified director wakes.

**Announce at start:** "I'm using the pr-director skill."

Own priorities, scope, capacity and landing authority.
Launch direct owners, coordinators, designers and the merger in separate T3 threads.
Delegate reads, judgement and bounded investigations to subagents.

### Paths and scripts

Resolve script paths from this skill's directory. Run commands from the checkout.
Bare script names refer to `../pr-protocol/scripts/`. Run executables directly. Use Bash for `.sh`.
For setup warnings or overrides, see [Model setup](references/seats.md#model-setup).
For board command options, use `board.py <command> --help` as needed.

After binding, run `aos-workspace.sh fleet` to locate the fleet directory.
Keep `director.md` there. Before writing, read [The state file](references/seats.md#the-state-file).

### Admission

1. Before starting, run `aos_scheduler.py admit director`.
2. If a director exists, offer contact or explicit takeover.
   Inspection, missed heartbeats and duplicate requests never authorize takeover.
3. For takeover, require operator confirmation that the exact execution, monitors and wakes stopped.
   Continue its seat under lock ([Restart](../pr-protocol/references/install.md#set-up-the-seat-hook-optional)). Preserve independent workers.
   Reconcile effects, assignments, holds and reader positions before dispatch.

### Bind the seat

**First seat action:** run `aos-read-protocol.py pr-director` with one option.

- Admitted start → `--new --model <model> --effort <effort>`
- Continuation → `--seat <id>`

On wake, verify the binding with `aos_seats.py whoami --seat <id>`.
On refusal, alert the operator and stop.
For `ROLE|unsupported|pr-director|needs t3` (exit 1), explain why T3 is required.
Offer one standalone pr-coordinator queue and stop.

Read required pages and runbook. Run each `PAGE|…|next=` command.
Skip only material read since compaction.
Export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-director` from `BINDING` for writes.

## Choose direct or lane work

Follow [Scheduling and launch](../pr-protocol/references/scheduling.md).

- **One queue.** Use [Allocate work](../pr-protocol/references/scheduling.md#allocate-work) for direct pr-owner threads. Omit lanes, board setup, labels, watch and switch.
- **Parallel lanes.** Assign coordinators. Keep one board watch.
- **Mixed.** Keep assignments disjoint. Handle direct wakes separately.

Follow [Landing supervisor](../pr-protocol/references/scheduling.md#landing-supervisor) to every authorized offer. Verify settlement and outstanding obligations before closure.
For policy requests, follow [Review classification](../pr-protocol/references/scheduling.md#review-classification). Wake the owner once on `NEXT|wake-owner`.
Do not wake for each fix.

**Direct only.** Check controls. Save goal, instructions and assignments in `director.md`.
Apply [Scheduling](#scheduling) priorities and [Owner message](#owner-message) to this private plan.
On resume, follow [Resume supervision](../pr-protocol/references/scheduling.md#resume-supervision) and check pauses first.

**Direct wake.** Reconcile inbox, journal and assignments. Process queue hints. Await private outcomes.

**Board setup and resume.** Use `board.py show --plan` and targeted comments. Avoid full board history. Read [Wake](references/wake.md), [Readers](references/readers.md) and [Seats](references/seats.md).

## Which part to run

- **After a compaction, run Resume before you act.** A compaction summary signals **Resume**.
  So does a matching `thread:` without visible Setup or Resume output.
  A session ID survives compaction and cannot detect it. Reuse this text. Reload only for a new session.
  For direct work only, run direct resume and wake above, then stop.
- A child notice that needs no decision (a compaction, an empty result, a status already in the sweep):
  end the turn with no tool call.

Check IDs against the runbook. Identify senders with `OP|message-seat` even on user turns.

| Trigger | Action |
| --- | --- |
| No state file and no claim from this thread | [Setup](#setup) |
| Own claim but no file | Rebuild with verified seat ID. Resume from step 2. |
| Same thread, no board | Keep signature. Setup from step 3. |
| Same thread, missing or changed `session:` | [Resume](#resume) |
| Owner | [Owner message](#owner-message) |
| Seat, reader, watch exit, switch or other board event | [Wake](references/wake.md#the-loop) |

Require owner confirmation before adding a relayed request to the Plan.

### Referrals

Referrals require private verification of the original user turn, exact instruction, scope and authority.
Reject unverified requests, control removal, takeover, resume and approvals.

Run `aos_scheduler.py refer --thread ID --turn ID --digest HASH --verified`.
Use a stable hash of approved instructions and scope. Process `REFERRAL|accepted` once. Ignore duplicates.

## Setup

1. Run `board.py show --plan`. If a live director has another `thread=`, tell the owner which thread and stop.
   Otherwise, disable all `Board tick` tasks on your thread ([The dead-man's switch](references/seats.md#the-dead-mans-switch), step 1).
2. Run `aos-fleet.py check` before replacing state. If paused, use Resume.
   Set `settled-seen:` to today's start, `owner-seen:` to the first owner message position
   and `project:` to this thread's `projectId`.
3. Count area labels on `board.py candidates` CANDIDATE lines. Send one message without waiting.
   Quote the goal. List needed lanes, areas, budget and readers. Keep shared files in one lane.
   Default to one coordinator per lane, one designer and capacity for direct owners.
4. Run `board.py labels --lanes <a,b,c>`. On `BOARD|none` or `rotate=due`, run `board.py open`.
5. Once per thread, regenerate your own thread's title after your first answer (`OP|start-seat`, “Titles”).
   Do this only if `board.py title director` returns `mode=generate` and `titled: yes` is absent.
   Write `titled: yes` so later Setup skips this step.
6. Claim with `aos-tag.sh <board> director-claim --body-file <f>`. Use `Directing this board.` Keep thread IDs private.
7. Write the Plan with `board.py plan --file <f>`.

   ```md
   **Goal:** <the owner's words, quoted>
   **Owner instructions:** <each one quoted, newest last>
   **Budget:** <n> coordinators, <n> designers, <n> direct owners
   **Lanes:** a = <areas> · b = <areas> · c = <areas>
   **Holds:** #<n>: held until <condition> (or none)
   **Director decisions:** <your calls the seats should know> (or none)
   **For the owner:** <decisions only the owner can make> (or none)
   ```

8. Fill queues per Scheduling. Run `board.py sweep`. Act on its lines per Wake. Ack `MARK`.
9. Create the dead-man's switch. Arm [the watch](references/seats.md#the-watch).

## Owner message

1. On pause, run the pause actions immediately. Otherwise finish setup for this mode.
2. Quote the message under **Owner instructions** in the current Plan. Record reader changes in `readers:` too.
3. Act once. Skip any pause already handled.
   - **Stop.** Follow [The stop rule](references/wake.md#the-stop-rule).
   - **Pause.** Run `aos-fleet.py pause --fleet "Owner pause"`. Wake receivers.
     Stop any watch (`OP|background`). Disable the switch. Write the [session report](references/session-report.md).
   - **Explicit resume.** Verify routes and binding. For boards, run Resume steps 1–7 once.
     For direct work, apply [Resume lanes](references/seats.md#resume-lanes) only to the current pause and direct workers.
4. Reply in one short paragraph. Save the message position in `owner-seen:`.

Decide what you can. Record it under **Director decisions**.
Treat owner comments as rulings only when the owner says so.

## Resume

1. Read `director.md`. Verify the seat. Export the active binding. Reconcile supervision before dispatch.
2. Run `board.py show --plan`. Keep the Plan for edits.
3. Read messages after `owner-seen:` (`OP|message-seat`). Check for a current owner pause or resume.
   Old orders, restart notes and timers never authorize resume.
4. Privately verify the receiver. Run `board.py sweep`. Check `SEAT|duplicate` for your thread.
   If duplicates appear, tell the owner which sessions share the thread.
   - With `|unverified`, continue.
   - With confirmed duplicates, stop. Arm nothing until one session remains.

   Save your session ID in `session:` before continuing.
5. Follow Owner message once per unquoted instruction. Skip superseded orders. Check protected and legacy pauses.
   Only on explicit owner resume, lift pauses and wake continuing lanes ([Resume lanes](references/seats.md#resume-lanes)).
   If still paused, tell the owner and stop.
6. If the switch is missing or `Board tick` remains enabled, follow “The dead-man's switch” steps 1–3.
   Enable one switch.
7. Arm [the watch](references/seats.md#the-watch) with `--takeover`. Ask a `summary` reader for Settled threads.
   Run [Wake](references/wake.md#the-loop).

## Scheduling

1. Check `board.py candidates`, triaged `NEW` issues and follow-ups. Run `aos-issues.py`.
   Inspect each `UNLINKED` or `ASSIGNED` item before scheduling. File backlog items first ({{AOS_DOC_ISSUE_TRACKER}}, “Backlog files”).
2. Follow the goal and owner instructions. Use this default order ({{AOS_DOC_ISSUE_TRACKER}}, “Labels”).
   - Top two priorities.
   - Bug follow-ups from today's merges.
   - Next priority.
   - Designed enhancements on idle lanes only.
3. Exclude work the label policy forbids.
4. Keep each area in one lane. Return follow-ups to the originating lane.
   Apply {{AOS_DOC_PR_ISSUES}}, “Batching and PR cuts” and “Superseding issues”. Treat `BATCH|<area>|<issues>` as hints.
   - Batch follow-ups by area, review class ({{AOS_DOC_PR_REVIEW}}, “Review classes”) and priority band.
     Queue each group once. Do not label individual follow-ups `ready`.
   - Keep higher-priority issues out of lighter batches unless files overlap ([The PR plan](../pr-protocol/SKILL.md#the-pr-plan)).
   - At or above the size target or large-wave limit, create a batch issue. Label only that issue.
5. **For lanes only.** Keep two or three items per lane. Run `gh issue edit <n> --add-label ready --add-label lane:<x>`.
   On moves, add `--remove-label lane:<old>`.
6. Each lane takes items by priority, then issue number. Use a `directive` for exceptions.
   After each directive or label change, wake the affected coordinator once. The PR monitor misses board orders.
7. At daily rotation ([Wake](references/wake.md#the-loop), step 2), ask a `summary` reader for open issues by area (`OPEN|<count>`).
   Preserve issues claimed by coordinators or named by open PRs. Close moot issues with the command that proves it.
   Supersede small issues to stay below the policy target. When all children close, close the parent.
   Name each child in a comment ({{AOS_DOC_PR_ISSUES}}, “Parent issues”).

## Context

- On wake, never read whole files. Delegate reads over a few thousand tokens.
- Before compaction or rotation, wait for all readers and council members. Act on their answers. Save state.
  Designer threads survive both. Keep their IDs.
- On a large-context notice, save state at wake end. Run `OP|compact` ([Compaction](../pr-protocol/SKILL.md#compaction)).
  For daily rotation, follow [Rotation](references/seats.md#rotation) through `OP|compact`.
  Keep one session. Never compact another seat.

**Turns**. Batch independent reads in one turn. Use parallel calls or one call for several files or ranges.
Do not reread unchanged files since the last compaction. Use grep for a missing line.
For repeated tasks, use the runbook's TOOLS list.

**Messages**. Put a standing rule in the launch brief, once. Do not repeat it in each message; repeat it only
when it changes. Write a handoff line in the same tool call as the action it records (one shell command that runs
the action and appends the line), or as a parallel call in the same turn. Never in its own turn.

For lanes: Ask seats for reports on the board, not by message. A standing report order goes on the board too.
Direct owners report completion once on their private route.

**Time**. Do not call `date` for the time: read the newest `TIME|<UTC time>` line from `board.py sweep`.
If it is older than the decision needs, repeat the sweep, still without `date`.

## Never

- Implement, review, merge or read a diff. Launch a seat or `design` reader.
- Link a PR or watch one through T3. Linking can settle your thread. Use only `board.py watch`.
- Mark untriaged or excluded work `ready`.
- Exceed budget or launch twice for one lane or issue within 20 minutes.
- Act on unquoted owner instructions.
- Wait in the foreground. Use the monitor or private outcome route.

## Then stop

End the wake after the ack, watch rearm and state save required by Wake.

Never restate the board. Write to the owner only when one of these applies.

- You need a decision or **For the owner** changed.
- The board may be wrong, for example after a failed check or a dead seat.
- A PR merged, a design was accepted or the fleet met the goal.
