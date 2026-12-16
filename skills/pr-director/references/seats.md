# Seats, designs, the state file, the watch

Contents: The state file · The watch · The dead-man's switch · Rotation · Launch templates · Dead
seats · Designs · Security review.

## Model setup

On a clean setup check, skip setup. Keep notes advisory. On a setup stop, block affected dispatch.
For a complex warning, delegate one read-only diagnosis. Request affected roles, checks, gaps and the owner decision only.
Without a reader, use `aos setup check` and `aos models explain <role>` for affected roles only.
Keep catalogs and setup pages out of handoffs. Only the owner runs `pr-setup` or `pr-setup-machine`
in a separate session, including discovery, approvals, tests and changes. Recheck before dispatch.

Directors have no lane. For normal picks use `aos models pick ruler` or `aos models pick merger`
without scope flags. Only with an owner-approved fleet override add `--use`, `--why`, `--source owner`,
`--for sitting --scope fleet`
([Deviations](../../pr-protocol/references/models.md#deviations)).

## The state file

`director.md`, in the directory `aos workspace fleet` prints. Rewrite the State block on every wake; only
append to the Log.

```md
## State
seat: <your seat ID>
thread: <your thread id>
session: <your session id>
project: <the T3 projectId of your thread>
switch: <scheduledTaskId of the dead-man's switch>
board: #<n> or none
settled-seen: <ISO time>
owner-seen: <position of the newest owner message you acted on>
settled-checked: <ISO time of the last settled-threads answer you acted on>
paused: no
titled: <yes once your own thread's title was regenerated (Setup, step 5)>
wakes: <wakes in this session>
readers: <the profiles: readers.md, "The profiles">
kept: <profile> <agentId> <ISO time of last use> <uses>; ...
designers: #<issue> <seat id> <thread id> <ISO time> <drafting|council|folding>; ...
security: #<issue> <task id> <thread id> <ISO time>; ...
merger: <generation> <seat id> <task id> <child thread id> (clear after confirmed shutdown)
launched: <title> <thread id> <ISO time> [regen] [done]; ...
woken: <lane or #pr> <ISO time>; ...
direct: #<pr> <thread id> <ISO time>; ...
orphans-reported: #<pr>; ...

## Log
<ISO time> <what you did, and why>
```

At rotation, move the Log to `director-<old board>.md` and keep the State block.

## The watch

`aos board watch` exits when something you act on changes, and beats the board for you. Its lines:
`board_watch.py` header. Arm it with `OP|background`, at a 55-minute timeout (3300000 ms):

```sh
AOS_AGENT='<seat>' AOS_EXECUTION='<execution>' AOS_SKILL=pr-director .aos-pr-skills/aos board watch --max-m 45
```

- Never wait on it in the foreground: the watch is your clock. To keep your thread working on it, or to check it
  still runs: `OP|wait`.
- One watch at a time: a second exits `WATCH-BUSY`. At Resume, arm with `--takeover`.
- Stop the background task (`OP|background`). A paused director cannot take over the watch.
- It never acks.
- A shadow collector never replaces this watch or the switch ([Unified watch](../../pr-protocol/references/watch.md#run-the-collector)).

## Resume lanes

Run `aos fleet paused --sources` as the bound director. Stop on error.
Only on a current explicit owner resume, verify routing and handle both fields:

- If the State block in `director.md` says `paused: yes`, change only that flag to `paused: no`.
- `fleet=ID`: run `aos fleet resume --fleet --id ID --owner-confirmed`.
  For `fleet=-`, skip this command. Never create a pause to get an ID.

On refusal or a new pause, stop and reconcile. Never reuse approval for a replacement.
Recheck with `aos fleet check` before dispatch or arming monitors. Preserve narrower stops.
Run `aos seats inventory` before broad wakes. Follow [Reconcile receivers](../../pr-protocol/references/inbox.md#reconcile-receivers). Verify each continuing receiver and its original seat. Leave stood-down lanes parked.
When you stand a lane down, record it with `aos fleet pause --lane LANE "Stood down"`, so inventory shows
`paused=ID`. Keep an existing lane pause on resume. A second pause on the same lane is refused.
Message each continuing coordinator and direct owner to resume and reconcile. Rearm only required monitors. Re-brief a stopped lane on the
same assignment. Check for acknowledgment. Stop on duplicate or ambiguous delivery.

## The dead-man's switch

One scheduled task checks that the watch still runs (`OP|schedule`):

1. List the scheduled tasks. Disable each `Board tick` task bound to this thread.
2. A `Director switch` task bound to this thread exists: write its id as `switch:`. One bound to another
   thread: disable it.
3. None: create one every 50 minutes (3000000 ms), bound to this thread, not a fresh session, title
   `Director switch`, with this prompt. Replace `<aos>` with the quoted absolute path to `.aos-pr-skills/aos`.
   Run from the primary checkout. The prompt loads no skill unless the watch is dead:

   ```text
   Director dead-man's switch. Do not load a skill first. Run: `<aos> fleet paused && <aos> board watch --status; date -u +%FT%TZ`. If PAUSED|yes, stop. Without PAUSED|no, report the fault and stop. If the status is WATCH-RUNNING (any session) with no last_error= field, or with a last_error= time 10 minutes or more before the date line, reply in one line and stop. A WATCH-RUNNING line with a last_error= time less than 10 minutes old is a fault: load the pr-director skill and follow references/wake.md, the dead-man's switch row. A last_sync_error= field is no fault. Only if the status is WATCH-NONE and the fleet is not paused: load the pr-director skill and follow references/wake.md, the dead-man's switch row. Any other output: load the pr-director skill and follow wake.md.
   ```

   Write the returned id as `switch:`.

To disable it, disable the task whose id is in `switch:`. Never create a second one.

## Rotation

You keep one session. T3 sends each thread message to the thread's own session, so a second session gets
no messages, and a `/compact` it sends runs in the first one. First wait for each running reader or council
subagent to answer, and act on its answer ([Context](../SKILL.md#context)).

1. Write the state file and the Log, with `wakes: 0`.
2. Run `aos prune` and put its `PRUNE|summary` line in the Log. Exit 2: put the
   `PRUNE-ERROR` line there and go on.
3. Write your session report (pr-session-report, with [session report](session-report.md)). It covers the time since
   the last rotation.
4. Do `OP|compact`.

## Launch templates

Use [Launch](../../pr-protocol/references/scheduling.md#launch). For a lane use
`aos models pick coordinator`. For a direct owner follow "Allocate work".
Delegate the merger only after a successful claim. Follow [Landing supervisor](../../pr-protocol/references/scheduling.md#landing-supervisor).
Record each independent thread and request ID privately.

For supported roles take the title from `aos board title` (`TITLE|mode=<m>|<title>`: everything after the second `|`). With
`mode=generate`, add `regen` to the entry; once that seat has answered, regenerate its title (`OP|start-seat`,
"Titles"), then drop `regen`.

Every seat brief opens with `Use the <role> skill.`, a one-off run or probe seat too ([Seat briefs](../../pr-protocol/SKILL.md#seat-briefs)).

For new assignments other than the already assigned merger run `aos seats assign` first ([Identity](../../pr-protocol/SKILL.md#script-lines)). Add the returned seat ID to
every brief. For a drained role cutover use fresh seats only after the operator verifies
all old receivers disabled. Reauthorize work from the handoff. A routine restart of an
existing assignment uses verified continuation ([Restart](../../pr-protocol/references/install.md#set-up-the-seat-hook-optional)).
Check the picked model and effort against the assignment before launch.

- **Coordinator**, title from `aos board title coordinator --lane <x>`:

  > ```text
  > Use the pr-coordinator skill.
  > Run .aos-pr-skills/aos protocol pr-coordinator --launched-by pr-director --seat <id>.
  > Lane <x>, board #<b>. Model <model>, effort <effort>. Budget <limits>.
  > Priority, holds, active assignments and ordering constraints <references>.
  > Delegate PR ownership within this budget.
  > ```

  Reconcile imported directives with the handoff before dispatch. Wake a lane only
  for a changed order or urgent decision. The director always owns landing.

- **Ruling seat**: a bounded delegated seat that only rules on asks from other seats, for example security passes on a large
  change. Model from `pick ruler`, never `pick coordinator`: the `ruler` role has its own effort; its compact point is the `"*"` one unless the repo sets one.
  Title: your own, naming the lane and what it rules on.

  > ```text
  > Use the pr-ruler skill. Rule on: <what>. Pass history file: <path>.
  > Post each ruling: <where>. Started by: <your thread id>. Model: <model>, effort <effort>.
  > ```

## Dead seats

Dead = its thread is settled, failed or cancelled (`OP|message-seat`, "Read a seat"). Clear it: `aos tag <board> stand-down --lane <x> --body-file <f>` under your own
signature, naming the public seat ID. Keep the thread ID private. This does not retire its seat row ([Retire receivers](../../pr-protocol/references/inbox.md#retire-receivers)).

## Designs

A designer runs in its own top-level thread. Keep its route and issue under
`designers:`. Count it once. Its council reads belong to the designer.

1. Use `aos models pick designer`, `aos board title designer --issue <n>` and
   Launch. Give the assigned seat, issue, optional board, scope and private reply
   route. Tell it to run the council, fold the votes and return the decision once.
2. **Review the record.** On `design-done`, give the record to a `check` reader, or read it yourself when
   short (never a code diff). It must name the problem, the decision, the rejected options, and the review
   (the council's vote, `reviewed by director`, or `settled by <source>`). Then:
   - **Accept, spec PR:** remove `design-wanted` from the issue. For direct work assign a PR owner. For a lane label the spec PR `lane:<x>` and post a
     `directive`: `land spec PR #<m>: mark it ready, one docs round.` Wake its coordinator once. Schedule the build issues when it merges.
   - **Accept, decision comment:** remove `design-wanted`, then schedule.
   - **Send back:** send the designer what is missing, on its recorded route.

   On accept, drop its `designers:` entry. For a lost designer reconcile the existing assignment and record
   before starting any replacement.

Settling seats (`OP|settle`, another seat's thread):

- Verify a direct owner's final report and cleanup before settling its thread.
- A designer stays up through review. Settle it on acceptance after its handoff.
- A coordinator stays up while its lane has work; the stop rule clears it.
- A settle the T3 settings refuse: leave the thread, note it in the Log.

## Security review

A security review issue (the owner asks for one, or it is due) gets one security lead. It is your child
seat for one investigation. Keep its outcome and unresolved decisions in the state file.

1. **Launch** a child seat (`OP|start-seat`): role review, in a worktree of its own, on the route
   `aos models pick security-lead` prints (the seat on its `PICK|` line; `NOTE|` and
   `GAP|` as the runbook says), title from `aos board title security --issue <n>` (everything after the second `|`).
   Brief: [The lead](../../pr-security-review/references/reviewer-briefs.md#the-lead). Record its task id and thread id
   under `security:`.
2. **Gaps.** The lead sends a `GAP|` line as `needs-owner`: ask the owner when the owner is here
   ([Gaps](../../pr-protocol/references/models.md#gaps)), and send the lead the answer (`OP|message-seat`).
3. **Done.** Its answer arrives as a wake: `SECURITY REVIEW DONE: PR #<m>, …`. Drop its `security:` entry. The
   report PR is a docs PR: label it `lane:<x>` and post a `directive` to land it. Wake its coordinator once. Its fix issues wait for you to
   schedule them.

A dead lead ("Dead seats"): drop the entry and launch a new one on the same issue.
