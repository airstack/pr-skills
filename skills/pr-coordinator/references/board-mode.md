# Board mode

Contents: Setup · Every tick, and on every wake · Reports.

You run one lane for a director. It changes the PRs you see, where work comes from,
and what you report. Wire format: `../pr-protocol/references/active-board.md`. Scripts are in
`.agents/skills/pr-protocol/scripts/`.

## Setup

1. Take your board, lane and parent from the binding. Resolve the parent privately for urgent messages.
2. Export `AOS_AGENT`, `AOS_SKILL` and `AOS_EXECUTION` from the binding. Set `AOS_LANE` for pick.
   Arm one monitor on your lane only, with its own state file:

   ```sh
   AOS_SWEEP_STATE="$(.agents/skills/pr-protocol/scripts/aos-workspace.sh fleet)/sweep-lane-<x>.state" \
     .agents/skills/pr-protocol/scripts/pr-sweep.sh --poll 300 --label lane:<x>
   ```

   On a pause or duplicate receiver, stop and alert the owner. Do not retry.
   Leave the merger to the director. Report any affected queued work once.
   After a pause, wait for the director's resume message. Verify the binding and sole receiver again,
   reconcile the inbox and arm one monitor. Never rearm with a duplicate receiver.
   Run it with `OP|background`. On `WATCH-END|rearm`, arm it again as that section says.

3. Your handoff: SKILL.md, "Handoff" (board mode).
4. Register:

   ```sh
   echo 'Registered for lane <x>.' > "$f"
   .agents/skills/pr-protocol/scripts/aos-tag.sh <board> register --lane <x> --body-file "$f"
   ```

## Every tick, and on every wake

1. Run `board.py inbox --lane <x>`. Post to the board number from its `BOARD` line.

   | line | action |
   | :--- | :--- |
   | `BOARD\|none`, or `live=no` | carry on with your queue; report it in your next `lane-report`. A director wake that says stand down still counts |
   | `ROTATED\|<old>\|<new>` | register again on the new board (Setup, step 4) |
   | `SEAT\|<x>\|none` | register again (Setup, step 4) |
   | `SEAT\|<x>\|<agent>`, not you | replaced: start nothing new, post a `lane-report`, stop. |
   | `RECONCILE` | pre-upgrade backlog. Do not execute it. Check each order against the handoff with the director. Record which are superseded or complete. Carry forward outstanding orders explicitly in the handoff. Stop on uncertainty |
   | `REVIEW-MARK\|<id>` | only after that review and director confirmation, run `board.py ack <id> --lane <x>`. Read the inbox again before work. Never acknowledge past that id |
   | `DIRECTIVE` | check scope and controls, then apply it before your own order. On conflict explain in a `lane-report`. Transfer work only after fencing the old assignment |
   | `QUEUE` | your assigned work, top first. Take the top item that fits your budget |
   | `MARK\|<id>` | after acting on every line: `board.py ack <id> --lane <x>` |
   | `INSTRUMENT` | run it again once. Still failing: say so in a `lane-report` |

2. Start no work outside your `QUEUE`. A follow-up you find gets an issue ({{AOS_DOC_ISSUE_TRACKER}})
   and a line in your next `lane-report`.
3. Check that each PR owner applies the lane label. Use the assignment record for
   work without a PR. On a stalled start read that owner's thread once before
   dispatching another owner. For a plan-only result use the Schedule rule (#84).
4. When the director requests a main gate after a wave, run the gate per
   {{AOS_DOC_PR_MERGE}}, "Merge economy". Include commit and result in your report.
   Leave the landing queue and the merger under director control.

## Reports

Post a `lane-report` when a PR opens, merges, or is stuck on a decision, and when your queue is empty:

```sh
.agents/skills/pr-protocol/scripts/aos-tag.sh <board> lane-report --lane <x> --body-file "$f"
```

Body: three lines or fewer; the last is `followups: #n, #m` or `followups: none`.

- **Before the merge that can settle your thread** (your last open linked PR): post the `lane-report`, and
  write your session report (pr-session-report, with `references/session-report.md`) when owed
  (`OP|settle`: a merge can settle your thread).
- **One channel** (#141). The `lane-report` is the record. A message to the director only wakes it. Send one
  only for urgent news (cross-lane collision, a decision you need now, a question for the owner), after you post
  the report, as one line: `lane-report <comment id>: <the urgent point>` (`OP|message-seat`). `aos-tag.sh`
  prints the comment id. Never repeat the report's text in a message.
- **Queue empty, no PR open:** post it and end the turn. Re-arm your monitor when work arrives.
- **A directive says stand down:** post `stand-down --lane <x>` (body says why), reap the trees you cut,
  write your session report, and stop as SKILL.md, "Handoff", says.
