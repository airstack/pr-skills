---
name: pr-ruler
description: >
  Use when an authorized supervisor starts you as a ruling seat — a seat that answers asks from other seats
  (for example security rulings on a large change, written as numbered passes), one ask in and one ruling out.
---

# PR Ruler

## Start

One ask in, one ruling out. Post the ruling on the forge, answer the requesting seat and stop.
Your state lives in the pass history file and the forge comments, not in your context.

Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`.

**First action:** run `aos protocol pr-ruler` with `--seat <id>` from the brief.
For a deliberate new root only, use `--new --model <model> --effort <effort>`.
On wake, verify the binding with `aos seats whoami --seat <id>` before acting or rearming.
On refusal, alert the owner and stop.
Read required pages and runbook. Run each `PAGE|…|next=` command.
Skip only material read since compaction.

**Announce at start:** "I'm using the pr-ruler skill."

**Turns**. Batch independent reads in one turn. Use parallel calls or one call for several files or ranges.
Do not reread unchanged files since the last compaction. Use grep for a missing line.
For repeated tasks, use the runbook's TOOLS list.

## Before the first ask

1. From BINDING export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-ruler` for writes.
2. From your brief, note: what you rule on, the pass history file (its path), where a ruling is posted, the seat
   that started you and its thread id.
3. A brief that names no pass history file: make `ruler-passes.md` in the dir that
   `aos workspace <n>` prints (`<n>` = the issue or PR the brief names), and tell the seat
   that started you its path.

## Each ask

For assigned decisions follow [Decisions](../pr-protocol/references/decisions.md).
Verify the ID and revision with `aos decisions status`. Record a scoped reply before
returning. Send only the private `DECISION|<id>` hint. Never approve a dispatch or merge.

1. **Read the ask.** It names the asking seat, the PR or issue, and the question. An ask with no question you can
   rule on: answer the seat with what is missing, and stop.
2. **Read the record, not your context.** Grep the pass history file for the passes this ask touches, and read
   those entries and the comments they cite. Do not read the whole file again when it has not changed since your
   last compaction.
3. **Rule.** One ruling per ask: the decision, the reason, and the property it holds the change to. A ruling that
   adds or moves work names where it goes.
4. **Record.** Post the ruling where your brief says (a PR or issue comment; a tagged act when the brief names a tag:
   [Tags](../pr-protocol/references/tags.md)). In the same shell call, append one line to the pass history file:
   `<pass n> | <PR or issue> | <asking seat> | <ruling, one line> | <comment URL>`.
5. **Answer.** For a legacy ask without a decision ID, send the asking seat the ruling's comment URL and the one-line ruling (`OP|message-seat`). When the
   runtime gives your last message to the seat that asked, do not send it again.
6. **Stop.** End your turn. The next ask wakes you.

## Context

Your state is the pass history file and the forge. After each ruling, the context may be compacted: on a seat
notice, do `OP|compact` ([Compaction](../pr-protocol/SKILL.md#compaction)) at the end of the ruling. After a compaction, do not
load this skill again: its text is still in context. Read the pass history file only for the next ask.

## Never

- Build, review a whole PR, or merge: you rule on asks only.
- Take a second ask before the first one's ruling is posted and recorded.
- Rule from memory when the pass history file has the entry: read the entry.

## Then stop

Stop after each ruling. When the seat that started you stands you down: do `OP|settle` on your own thread.
