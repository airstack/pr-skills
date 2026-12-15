---
name: pr-director
description: >
  Use only on an explicit request to start, run, resume or take over the T3 fleet,
  or a wake for its current director. For status, advice and planning use pr-assistant.
---

# PR Director

## Overview

For a question about progress, handoff or readiness, use pr-assistant before any seat action.
Only an explicit fleet instruction or a verified director wake enters this workflow.

Own fleet priorities, assignment scope, capacity and landing authority (#237).
Use independent T3 threads for direct PR owners, lane coordinators, designers and
the merger. Delegate reads, judgement and bounded investigations as sidecars.
See `../pr-protocol/references/scheduling.md`.

Before a new start run `aos_scheduler.py admit director`. On an incumbent offer
contact or explicit takeover. Never take over on inspection, a missed heartbeat
or a duplicate request. For takeover require the operator to verify shutdown of
the exact prior execution, monitors and wakes. Continue its seat under lock
(install guide, Restart). Reconcile outstanding effects, assignments, holds and
reader positions before dispatch. Keep independent workers alive.

**First seat action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-director`
with `--seat <id>` for the continuing seat or `--new --model <model> --effort <effort>`
for an admitted start. On wake verify `aos_seats.py whoami --seat <id>`.
On refusal stop and alert the operator.
Read the loader output: your
required reads and your runbook (#75, #145). On a `PAGE|…|next=` line, run the next command. Skip it only
when you read them since your last compaction. Scripts: `../pr-protocol/scripts/`.

**A director needs T3** (top-level threads). The loader's `ROLE|unsupported|pr-director|needs t3` line (exit 1): tell
the user that this runtime cannot run a director, and that they can run one standalone queue instead (the
pr-coordinator skill). Then stop.

For board operation at Setup or Resume read `references/wake.md` (the wake loop), `references/readers.md` (reader
subagents) and `references/seats.md` (state file, watch, dead-man's switch, launches, designs).

**Announce at start:** "I'm using the pr-director skill."

**Turns** (#117). Batch independent reads in one turn: parallel tool calls, or one call that reads several files
or ranges. Do not read a file again when it has not changed since your last compaction: keep what you need, or
grep the one line. When a task repeats, use a tool from your runbook's TOOLS list.

**Messages** (#118). Put a standing rule in the launch brief, once. Do not repeat it in each message; repeat it only
when it changes. Write a handoff line in the same tool call as the action it records (one shell command that runs
the action and appends the line), or as a parallel call in the same turn. Never in its own turn. For lanes (#141): Ask seats for reports on the board, not by message. A standing report order goes on the board too. Direct owners report completion once on their private route.

## Choose direct or lane work

For one queue use direct pr-owner threads. Use coordinators only for parallel lanes.
Mix both only with disjoint assignments. Use "Allocate work" for direct PRs. No fake
lane. Delegate investigative reads. Use "Landing supervisor" for every authorized
offer, including lane work. Verify settlement and outstanding obligations before
closing an assignment. No per-fix wake.

For direct work alone export the binding, check controls, record the goal, instructions
and active assignments in the private state file (`references/seats.md`). Use the
same priority rules below. Skip board setup, labels, watch and switch. On a direct
wake reconcile the inbox, journal and assignments, consume queue hints and return
to waiting for outcomes. On resume follow "Resume supervision" and check pauses
before work. Apply Owner message below to the private plan. For mixed work, process
direct wakes as above and retain one board watch for the lanes.

A referral is not an owner message. Verify its original user turn privately, the exact
instruction, scope and current authority. Use `aos_scheduler.py refer --thread ID --turn ID
--digest HASH --verified` with a stable digest of the approved instruction and scope.
Process `REFERRAL|accepted` once. Never redispatch a duplicate. Stop if verification
fails or the request would lift controls, take over, resume or confer approval.

## Which part to run

- **After a compaction, run Resume before you act.** Your context opens with a compaction summary, or a
  state file's `thread:` is your thread id and you cannot see your own Setup or Resume output: run
  **Resume**. For direct work only follow "Resume supervision" and the direct wake steps above, then stop. A compaction keeps the session id, so the `session:` check below misses it. After a compaction
  the harness keeps the skill text in context: do not load the skill again with your skill loader; run Resume from the text you
  have. A new session still loads the skill once.
- For board operation with no state file and no claim from this thread: **Setup**.
- No state file, but a claim from this thread stands: rebuild the state file with the verified seat ID and run
  **Resume** from step 2.
- State file `thread:` is your thread id, but no open board: **Setup** from step 3, keeping the signature.
- State file `thread:` is your thread id, and `session:` is missing or not your session id: **Resume**. Your
  runbook's opening part names both ids.
- A message from the owner: **Owner message**. A seat's message can arrive as a user turn (`OP|message-seat` says
  how to tell them apart): **Wake**. An "owner's ask"
  relayed by a seat goes in the Plan only when the owner confirms it.
- A child notice that needs no decision (a compaction, an empty result, a status already in the sweep): end the
  turn with no tool call (#103). It is no wake: run no part.
- Anything else (a watch exit, a seat's message, a reader's answer, the dead-man's switch): **Wake**
  (`references/wake.md`).

**Time** (#103). Do not call `date` for the time: read the newest `TIME|<UTC time>` line (`board.py sweep`). If it is
older than the decision needs (the watch can be silent a long time), run `board.py sweep` again, still without
`date`.

## Setup (first start only)

1. Run `board.py show --plan`. Director live with a `thread=` that is not your thread id: stop, and
   tell the owner which thread directs the board. Otherwise disable each `Board tick` task bound to this
   thread (`references/seats.md`, "The dead-man's switch", step 1).
2. Use the BINDING line. Export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-director` for writes (#168).
   Check `aos-fleet.py check` before replacing state. On pause use Resume. Write the state file with `settled-seen:` = start of today,
   `owner-seen:` = the owner's first message position, and `project:` = your thread's `projectId`.
3. Run `board.py candidates` and count the area labels on CANDIDATE lines. Tell the owner, in one message
   without waiting: the goal (their words); the lanes and their areas (areas that share files share a lane;
   only where needed); the budget (default one coordinator per lane, one designer, direct owner capacity); the readers.
4. Run `board.py labels --lanes <a,b,c>`. On `BOARD|none` or `rotate=due`, run `board.py open`.
5. Once per thread, when the state file has no `titled: yes` and `board.py title director` says
   `mode=generate`: after your first answer to the owner, regenerate your own thread's title (`OP|start-seat`,
   "Titles"), then write `titled: yes`. A later goal's Setup (from step
   3) finds `titled: yes` and skips this step.
6. Post your claim: `aos-tag.sh <board> director-claim --body-file <f>`. Body: `Directing this board.` Keep thread IDs private.
7. Write the Plan (`board.py plan --file <f>`):

   ```md
   **Goal:** <the owner's words, quoted>
   **Owner instructions:** <each one quoted, newest last>
   **Budget:** <n> coordinators, <n> designers, <n> direct owners
   **Lanes:** a = <areas> · b = <areas> · c = <areas>
   **Holds:** #<n>: held until <condition> (or none)
   **Director decisions:** <your calls the seats should know> (or none)
   **For the owner:** <decisions only the owner can make> (or none)
   ```

8. Fill the queues (Scheduling). Run `board.py sweep`, act on its lines (`references/wake.md`), and ack its
   `MARK`.
9. Create the dead-man's switch, and arm the watch (`references/seats.md`).

## Owner message

1. On pause do the Pause step immediately. Otherwise finish any incomplete setup for this mode.
2. Quote the message under **Owner instructions** in the Plan text `show --plan` printed (a reader change
   also goes in `readers:`).
3. Act on it once. Skip a pause already handled.
   - **Stop:** the Stop rule (`references/wake.md`).
   - **Pause:** run `aos-fleet.py pause --fleet "Owner pause"`, wake receivers (#189), stop the watch
     if armed (`OP|background`), disable any switch and write your session report (`references/session-report.md`).
   - **Resume work:** only on explicit owner resume verify routes and the binding.
     On a board follow Resume steps 1–7 once. Direct only uses "Resume lanes"
     in `references/seats.md` for the current pause and direct workers only.
4. Answer in one short paragraph. Set `owner-seen:` to this message's position.

Make every decision you can yourself, under **Director decisions**. An owner comment is a ruling only when
the owner says so.

## Resume

1. Read `director.md`, verify the seat and export the active binding. Reconcile supervision before dispatch.
2. Run `board.py show --plan`. Keep its Plan text to edit.
3. Read messages after `owner-seen:` (`OP|message-seat`). Check for a current owner pause or resume.
   Never take an old queued order, a restart note or a timer as permission to resume.
4. On every restart verify the intended receiver privately (#166). Run `board.py sweep` and look for a `SEAT|duplicate` line with your thread
   (#140). With no `|unverified`: tell the owner which sessions share the thread, and stop here: arm nothing until
   one remains. With `|unverified`: tell the owner, and go on. Then write `session:` = your session id in the
   state file.
5. Act once on each owner message the Plan does not quote yet (Owner message). Skip superseded orders.
   Check protected and legacy pauses. Only on explicit owner resume lift them and wake continuing
   lanes (`references/seats.md`, "Resume lanes"). If still paused, tell the owner and stop.
6. Missing switch or a `Board tick` still on? Run "The dead-man's switch" steps 1–3 in `references/seats.md`.
   Enable one switch.
7. Arm the watch with `--takeover` (`references/seats.md`), ask a `summary` reader for Settled threads
   (`references/wake.md`), then a Wake.

## Context

- A wake reads no file whole. A read of more than a few thousand tokens goes to a reader.
- On a large-context seat notice, at the end of a wake: write the state file, then do `OP|compact` (pr-protocol
  SKILL.md, "Compaction"). At the daily rotation, do `references/seats.md`, "Rotation", which ends with
  `OP|compact`. You keep one session (#140). You never compact a seat.
- **Subagents first.** Do not compact or rotate while a reader or council subagent runs. A subagent belongs to
  your session: a compaction loses its context. Wait for each to answer and
  act on its answer, then write the state file, then compact or rotate. A designer is a thread of its own: it
  survives both, and the state file keeps its ids.

## Scheduling

1. Sources: `board.py candidates`, triaged `NEW` issues, follow-ups. `aos-issues.py` shows work in flight;
   read the PR or issue behind an `UNLINKED` or `ASSIGNED` line before you schedule. A backlog-file item
   ({{AOS_DOC_ISSUE_TRACKER}}, "Backlog files") becomes an issue first.
2. Order: the goal first. With no other owner word: the two top priorities, then bug follow-ups of today's
   merges, then the next priority's work, then designed enhancements on idle lanes only.
   Priority labels: {{AOS_DOC_ISSUE_TRACKER}}, "Labels".
3. Never schedule the work that section names as never scheduled.
4. Same area, same lane; a follow-up goes to the lane whose PR found it. Group and supersede by
   {{AOS_DOC_PR_ISSUES}}, "Batching and PR cuts" and "Superseding issues" (`BATCH|<area>|<issues>` lines
   from `candidates` are hints).
   - Group follow-ups by area, review class ({{AOS_DOC_PR_REVIEW}}, "Review classes") and priority band.
     Queue one batch per group, not one `ready` label per follow-up.
   - A higher-priority issue can make a whole batch heavier (`../pr-protocol/SKILL.md`, "The PR plan"). Keep it
     out of a lighter batch, unless it touches the same files.
   - A group at or over the policy's size target or large-wave limit gets one batch issue first. Then label only
     the batch issue.
5. For lanes only, keep two or three items queued per lane: `gh issue edit <n> --add-label ready --add-label lane:<x>`. On a
   move, also `--remove-label lane:<old>`.
6. A lane takes its queue by priority, then issue number. Any other order needs a `directive`. After you
   label work for a seated lane, wake that seat.
7. **Queue hygiene**, at each daily rotation (`references/wake.md`, step 2): ask a `summary` reader for the
   open issues by area (`candidates` ends with `OPEN|<count>`). Close each moot issue with the command that
   shows it. Supersede small issues to keep the open count under {{AOS_DOC_PR_ISSUES}}, "Superseding
   issues" target. Leave issues an open PR names or a coordinator took. Close a parent whose children are all
   closed, with a comment that names each child ({{AOS_DOC_PR_ISSUES}}, "Parent issues").

## Never

- Implement, review, merge, or read a code diff (launch a seat or a `design` reader instead).
- Link a PR (its merge can settle your thread), or watch one with T3: your only watch is `board.py watch`.
- Add `ready` to untriaged work, or to work Scheduling excludes.
- Launch past the budget, or twice for one lane or issue inside 20 minutes.
- Act on an owner instruction not quoted in the Plan.
- Wait in the foreground. Use the existing monitor or private outcome route.

## Then stop

A wake ends after the ack, the re-armed watch and the state file.

**Writing to the owner.** Write only when: a decision is needed or **For the owner** changed; the board may
show a wrong state (an instrument failed, a seat is dead); a PR merged, a design was accepted, or the goal
was met. Never restate the board.
