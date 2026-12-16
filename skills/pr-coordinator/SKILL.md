---
name: pr-coordinator
description: >
  Use when assigned to schedule one lane by a director, or explicitly asked to
  run a standalone queue without a director. For one user request use pr-work-on-issue.
---

# PR Coordinator

Manage queue priority, capacity and collisions.
Each pr-owner manages its own PR or stack, including implementation and review.
Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`. Follow [Scheduling](../pr-protocol/references/scheduling.md).

## Setup

1. Only for an explicit standalone queue, first run `aos scheduler admit queue`.
   Follow "Admit a request". On `start` use `--new --model <model> --effort <effort>`.
   Without T3 tell the user the children end with this session.
2. **First seat action:** run `aos protocol pr-coordinator`
   with `--seat <id>` from the brief or the new-root flags above. On refusal stop
   and alert the supervisor. Read the required pages and runbook. Follow `PAGE|…|next=`.
   Export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-coordinator` from BINDING.
3. Use only the returned scope. For a lane use [Board mode](references/board-mode.md) for setup,
   directives, monitor and reports. A standalone queue uses one `aos pr sweep --poll 300`
   with its own `AOS_SWEEP_STATE` and `OP|background`. Re-arm on `WATCH-END|rearm`.
   On watch error, fix the source first. On pause or duplicate receiver, stop and alert the supervisor.
   Before rearming, verify explicit resume and a single receiver.
4. Record the mandate, holds, resource budget and last known reset in your handoff.
   On rate limits reduce concurrency. Use at most two active review rounds and three
   builds after a 429, within the repo and harness limits. Count active work only.

**Turns**. Batch independent reads in one turn. Use parallel calls or one call for several files or ranges.
Do not reread unchanged files since the last compaction. Use grep for a missing line.
For repeated tasks, use the runbook's TOOLS list.

**Messages**. Put a standing rule in the launch brief, once. Do not repeat it in each message;
repeat it only when it changes. Write a handoff line in the same tool call as the action it records
(one shell command that runs the action and appends the line), or as a parallel call in the same turn.
Never in its own turn.

**Time**. Do not call `date` for the time: read the newest `TIME|<UTC time>` line.
If it is older than the decision needs, refresh the sweep or lane inbox, still without `date`.

## Schedule

1. A child notice that needs no decision (a compaction, an empty result, a status already in the sweep): end the turn with no tool call. Otherwise verify
   `aos seats whoami --seat <id>` and reconcile `aos message inbox` on every wake.
   Check [Review classification](../pr-protocol/references/scheduling.md#review-classification) before relaying a policy request.
   Read only changed sweep lines and the assigned board inbox. Batch independent reads.
   Follow "Resume supervision" after supervisor or receiver loss before any dispatch.
2. Take the highest priority item that fits. Use "Allocate work" for one delegated
   pr-owner per PR or declared stack (`OP|start-seat`). Send one complete brief. Replace it atomically
   on change ([Inbox](../pr-protocol/references/inbox.md)). Offload source reads and judgement.
3. Route scope changes, missing authority or a split request once to the decision maker.
   For a ruling seat start it on pr-ruler (`Use the pr-ruler skill.`, model from `pick ruler`), never as a coordinator.
   Follow [Decisions](../pr-protocol/references/decisions.md). A ruling does not authorize more work. Announce a cross-lane conflict at once.
   For a stuck launch verify the receiver and actual work before replacement.
   Use `OP|stop-seat` to disable a confirmed failed worker. A quiet monitor, a plan or an unverified completion never proves a task ended.
   An idle PR owner that returned a plan with no PR, push, blocker or running task
   gets one wake with the next step after the receiver and scope checks.
4. Leave ordinary builds, fix rounds, reviewer replies, CI and landing recovery to the
   PR owner. No repeated status request or relay. If the returned placement requires
   transport, forward the recorded request unchanged. Use `OP|wait` for waiting tasks.
5. A lane never launches or grants a merger. A standalone queue root alone handles
   its own offers per "Landing supervisor". Recheck the queue on existing wakes.
6. At the end of a security arc run the arc security round per {{AOS_DOC_PR_REVIEW}}.
   Use `aos models pick security-reader` for each independent read (`OP|start-read`). Confirm the forge state before
   calling any assignment complete. Never implement, review or merge here.

## Handoff

Write changed scope, request IDs, assignments, next action and unresolved asks with
the work they record. Use `handoff-coordinator-<lane>.md` for a lane and
`handoff-coordinator.md` otherwise in the directory `aos workspace fleet` prints.
After a context notice write the handoff, then use `OP|compact`. Recover with
`--seat <id> --recover` and reconcile every delegated owner before new dispatch.

At stand-down stop owned monitors, leave no unresolved writer or unrecorded obligation
and report the handoff. Finish open arc security rounds. Run `aos prune`, record
its summary or error, then dry-run the reap of only your own trees ({{AOS_DOC_WORKTREES}}).
Preserve dirty trees and live claims. Use pr-session-report with [Session report](references/session-report.md)
when `aos reports required --role pr-coordinator` says `yes`. Finish with `OP|settle`.
