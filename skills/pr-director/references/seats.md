# Seats, designs, the state file, the watch

Contents: The state file · The watch · The dead-man's switch · Rotation · Launch templates · Dead
seats · Designs · Security review.

## The state file

`director.md`, in the directory `aos-workspace.sh fleet` prints. Rewrite the State block on every wake; only
append to the Log.

```md
## State
seat: <your seat ID>
thread: <your thread id>
session: <your session id>
project: <the T3 projectId of your thread>
switch: <scheduledTaskId of the dead-man's switch>
board: #<n>
settled-seen: <ISO time>
owner-seen: <position of the newest owner message you acted on>
settled-checked: <ISO time of the last settled-threads answer you acted on>
paused: no
titled: <yes once your own thread's title was regenerated (Setup, step 5)>
wakes: <wakes in this session>
readers: <the profiles: readers.md, "The profiles">
kept: <profile> <agentId> <ISO time of last use> <uses>; ...
designers: #<issue> <task id> <thread id> <ISO time> <drafting|council|folding>; ...
security: #<issue> <task id> <thread id> <ISO time>; ...
launched: <title> <thread id> <ISO time> [regen] [done]; ...
woken: <lane or #pr> <ISO time>; ...
adopted: #<pr> <thread id> <ISO time>; ...
orphans-reported: #<pr>; ...

## Log
<ISO time> <what you did, and why>
```

At rotation, move the Log to `director-<old board>.md` and keep the State block.

## The watch

`board.py watch` exits when something you act on changes, and beats the board for you. Its lines:
`../pr-protocol/scripts/board_watch.py` header. Arm it with `OP|background`, at a 55-minute timeout (3300000 ms):

```sh
S=.agents/skills/pr-protocol/scripts
AOS_AGENT='<seat>' AOS_EXECUTION='<execution>' AOS_SKILL=pr-director $S/board.py watch --max-m 45
```

- Never wait on it in the foreground: the watch is your clock. To keep your thread working on it, or to check it
  still runs: `OP|wait`.
- One watch at a time: a second exits `WATCH-BUSY`. At Resume, arm with `--takeover`.
- Stop the background task (`OP|background`). A paused director cannot take over the watch.
- It never acks.

## Resume lanes

Check `aos-message.py list --fleet` and legacy `paused: yes` (#189). On current owner resume only,
verify routing, reconcile the legacy flag to `paused: no` and lift the current fleet pause with
`aos-fleet.py resume --fleet --id ID --owner-confirmed`. Check again. Preserve narrower stops.
Run `aos_seats.py inventory` before broad wakes. Follow pr-protocol/references/inbox.md,
"Reconcile receivers" (#192). Verify each continuing receiver and its original seat (#166). Leave stood-down lanes parked.
When you stand a lane down, record it with `aos-fleet.py pause --lane LANE "Stood down"`, so inventory shows
`paused=ID` (#234). Keep an existing lane pause on resume. A second pause on the same lane is refused.
Message each coordinator to resume, reconcile the inbox and arm one monitor. Re-brief a stopped lane on the
same assignment. Check for acknowledgment. Stop on duplicate or ambiguous delivery.

## The dead-man's switch

One scheduled task checks that the watch still runs (`OP|schedule`):

1. List the scheduled tasks. Disable each `Board tick` task bound to this thread.
2. A `Director switch` task bound to this thread exists: write its id as `switch:`. One bound to another
   thread: disable it.
3. None: create one every 50 minutes (3000000 ms), bound to this thread, not a fresh session, title
   `Director switch`, with this prompt. Replace <pr-protocol scripts> with the absolute scripts path.
   Run from the primary checkout (#194). The prompt loads no skill unless the watch is dead:

   ```text
   Director dead-man's switch. Do not load a skill first. Run: `python3 <pr-protocol scripts>/aos-fleet.py paused && python3 <pr-protocol scripts>/board.py watch --status; date -u +%FT%TZ`. If PAUSED|yes, stop. Without PAUSED|no, report the fault and stop. If the status is WATCH-RUNNING (any session) with no last_error= field, or with a last_error= time 10 minutes or more before the date line, reply in one line and stop. A WATCH-RUNNING line with a last_error= time less than 10 minutes old is a fault: load the pr-director skill and follow references/wake.md, the dead-man's switch row. A last_sync_error= field is no fault. Only if the status is WATCH-NONE and the fleet is not paused: load the pr-director skill and follow references/wake.md, the dead-man's switch row. Any other output: load the pr-director skill and follow wake.md.
   ```

   Write the returned id as `switch:`.

To disable it, disable the task whose id is in `switch:`. Never create a second one.

## Rotation

You keep one session (#140). T3 sends each thread message to the thread's own session, so a second session gets
no messages, and a `/compact` it sends runs in the first one. First wait for each running reader or council
subagent to answer, and act on its answer (SKILL.md, "Context").

1. Write the state file and the Log, with `wakes: 0`.
2. Run `../pr-protocol/scripts/aos-prune.py` and put its `PRUNE|summary` line in the Log. Exit 2: put the
   `PRUNE-ERROR` line there and go on.
3. Write your session report (pr-session-report, with `references/session-report.md`). It covers the time since
   the last rotation.
4. Do `OP|compact`.

## Launch templates

Launch every thread seat as a top-level seat (`OP|start-seat`). Its model: run
`../pr-protocol/scripts/aos-models.py pick coordinator` (an adopter too). Start one agent per `PICK|` line, with
its fields: `pick` gives the default (`../pr-protocol/references/models.md`, "The one rule"). Name the model and
effort in the message too. Record it under `launched:`.

Take each title from `board.py title` (`TITLE|mode=<m>|<title>`: everything after the second `|`). With
`mode=generate`, add `regen` to the entry; once that seat has answered, regenerate its title (`OP|start-seat`,
"Titles"), then drop `regen`.

Every seat brief opens with `Use the <role> skill.`, a one-off run or probe seat too (pr-protocol SKILL.md, "Seat
briefs").

For new assignments run `aos_seats.py assign` first (pr-protocol, Identity). Add the returned seat ID to
every brief. At upgrade, reuse the verified assignment in the handoff. Do not assign a second seat or use
`--new`. Confirm the old receiver is disabled before handing over. An imported assignment with an ended
execution binds via the loader. An active execution requires verified continuation (install.md, Restart).
Check the picked model and effort against the assignment before launch.

- **Coordinator**, title from `board.py title coordinator --lane <x>`:

  > Use the pr-coordinator skill with `--seat <id>` in board mode. Lane: <x>. Board: #<b>.
  > Director thread: <your thread id>. Model: <model>, effort <effort>.
  > Budget: one review owner per PR flagged REVIEW (pr-coordinator Setup step 4). Standing orders: <the lane's
  > adopted PRs, holds and ordering directives from the state file and the
  > Plan, or none>.

  Include standing orders. New seats start at now. Reconcile imported orders against both boards and the cut
  handoff with the coordinator before any dispatch. Send a fleet-wide pause as `lane=all` even if one lane reports it.

- **Adopter**, title from `board.py title adopter --pr <p>`:

  > Use the pr-coordinator skill with `--seat <id>` in board mode as an adopter. Lane: <x>.
  > Board: #<b>. Director thread: <your thread id>. Model: <model>,
  > effort <effort>. Adopt PR #<p>: it has shown <FLAG> for <m> minutes.
  > Do not register, and take no queue work. Post your `lane-report`,
  > and write your session report, before you dispatch the merger: the
  > merge can settle your thread.

- **Ruling seat** (#119): a seat that only rules on asks from other seats, for example security passes on a large
  change. Model from `pick ruler`, never `pick coordinator`: the `ruler` role has its own effort; its compact point is the `"*"` one unless the repo sets one.
  Title: your own, naming the lane and what it rules on.

  > Use the pr-ruler skill. Rule on: <what>. Pass history file: <path>.
  > Post each ruling: <where>. Started by: <your thread id>. Model: <model>, effort <effort>.

## Dead seats

Dead = its thread is settled, failed or cancelled (`OP|message-seat`, "Read a seat"). Clear it: `aos-tag.sh <board> stand-down --lane <x> --body-file <f>` under your own
signature, naming the dead thread. This does not retire its seat row (pr-protocol `references/inbox.md`,
"Retire receivers").

## Designs

A designer is your child seat (`OP|start-seat`): no launch template, no
`launched:` entry, no settle. The budget counts each `designers:` entry. Each answer arrives as a wake. It posts
`design-done` on the board and also returns it: act on the first, and ignore the second.

1. **Launch** a child seat (`OP|start-seat`): role design, in a worktree of its own, on the route
   `../pr-protocol/scripts/aos-models.py pick designer` prints (one seat per `PICK|` line; `NOTE|` and `GAP|` as the
   runbook says), title from `board.py title designer --issue <n>` (everything after the second `|`). Brief: "Use the pr-designer
   skill on issue #<n> as the director's child seat. Board: #<b>. Model: <model>, effort <effort>. Return the draft
   and stop." Record its task id and thread id under `designers:` as `drafting`.
2. **Council or not.** On the draft, decide the gate size:
   - None: a small change, or one the record already settled. Review the draft yourself.
   - One member: one contract or gate.
   - Three members: a new surface, a contract change, a security gate, or a spec PR.
3. **Council.** Run `../pr-protocol/scripts/aos-models.py pick council`: the policy sets the models, never the size.
   `pick` gives the default (`../pr-protocol/references/models.md`, "The one rule").
   - **Size** = the gate size or the number of `PICK|` lines, whichever is larger. Members take the `PICK|` lines in
     order; with fewer lines than the size, start again at the first line. A line used twice is a second,
     independent read on that route. A `GAP|` line is held ("Gaps"): the council is done only when it has run, or
     the owner approved a change.
   - Send the draft to each member, a read-only council read (`OP|start-read`), all at once, with its
     line's fields (the built-in council effort is `medium`; a repo raises it in its `config.json`). Same brief
     for each: "Read-only: change no files, post
     nothing."; the draft; the gates and contracts it crosses; "grep each new name across the source and the contracts for meanings it already has"; and
     "accept, change, or reject the recommendation, and why? Could any name or shape change meaning later?".
     Record `council`.
   - **Vote.** One member: its answer is the review. Three: two that agree are the decision. More than three: a
     majority decides. No decision: send the designer back to revise once, and rerun. Still none: **For the
     owner**.
4. **Fold in.** Send the votes (or your review) to the designer: "Fold these in, post the decision, and post
   `design-done`." (`OP|message-seat`). Record `folding`, and the new task id when the send returns one (a send to a finished child does).
5. **Review the record.** On `design-done`, give the record to a `check` reader, or read it yourself when
   short (never a code diff). It must name the problem, the decision, the rejected options, and the review
   (the council's vote, `reviewed by director`, or "settled by <source>"). Then:
   - **Accept, spec PR:** remove `design-wanted` from the issue. Label the spec PR `lane:<x>`, and post a
     `directive`: "land spec PR #<m>: mark it ready, one docs round." Schedule the build issues when it merges.
   - **Accept, decision comment:** remove `design-wanted`, then schedule.
   - **Send back:** send the designer what is missing, as in step 4.

   On accept, drop its `designers:` entry. A dead designer ("Dead seats"): drop the entry and launch a new one
   with the record so far.

Settling seats (`OP|settle`, another seat's thread):

- When an adopter's PR merges, mark it `done`, and settle once its session report is written:
  `aos-reports.py has --thread <id>`. Exit 1, and `aos-reports.py required --role pr-coordinator` says
  `yes`: wake the seat to write it, and settle on a later wake.
- A coordinator stays up while its lane has work; the stop rule clears it.
- A settle the T3 settings refuse: leave the thread, note it in the Log.

## Security review

A security review issue (the owner asks for one, or it is due) gets one security lead (#91). It is your child
seat, like a designer: no `launched:` entry, no settle.

1. **Launch** a child seat (`OP|start-seat`): role review, in a worktree of its own, on the route
   `../pr-protocol/scripts/aos-models.py pick security-lead` prints (the seat on its `PICK|` line; `NOTE|` and
   `GAP|` as the runbook says), title from `board.py title security --issue <n>` (everything after the second `|`).
   Brief: `../pr-security-review/references/reviewer-briefs.md`, "The lead". Record its task id and thread id
   under `security:`.
2. **Gaps.** The lead sends a `GAP|` line as `needs-owner`: ask the owner when the owner is here
   (`../pr-protocol/references/models.md`, "Gaps"), and send the lead the answer (`OP|message-seat`).
3. **Done.** Its answer arrives as a wake: `SECURITY REVIEW DONE: PR #<m>, …`. Drop its `security:` entry. The
   report PR is a docs PR: label it `lane:<x>` and post a `directive` to land it. Its fix issues wait for you to
   schedule them.

A dead lead ("Dead seats"): drop the entry and launch a new one on the same issue.
