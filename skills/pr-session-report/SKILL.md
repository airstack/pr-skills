---
name: pr-session-report
description: >
  Use at the end of a sitting, before standing down or before a thread is
  settled — writing the report of what kept biting, what worked, and what
  could be improved — or when `aos thread done` prints REPORT|missing or
  REPORT|unfinished.
---

# Session Report

Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`.

Before stopping, check whether `AOS_SESSION_REPORTS` requires a report (Before you write, step 1).
Other top-level sessions may report useful findings. Dispatched subagents never report.
[Skills improve](../pr-skills-improve/SKILL.md) reads the fleet store via `aos reports digest`.

## Before you write

1. Run `aos reports required --role <your skill>`. `yes`: write it now. `no`: only if this
   sitting found something worth saying.
2. Take the counts from your handoff or state file.

## Write it

1. Make the file (it fills ids and token, cache and compaction counts, and prints its path):

   ```sh
   <aos> reports new --role <your role skill> [--lane <x>] --title "<what this sitting did>"
   ```

2. Read your role's guide, if any: `../<your skill>/references/session-report.md` (Numbers, and what else to
   report).
3. Fill the front matter's `prs_opened`, `prs_merged` and `issues_filed` (space-separated numbers). Leave the keys
   `new` counted alone.
4. Fill the five sections. Each bullet under Biting, Worked and Proposals starts with its target in brackets: a
   skill (`[pr-merger]`), a repo path (`[README.md]`), or a script (`[board.py]`).
   - **Summary**: one to three sentences. The arc, and how it ended.
   - **Biting**: what cost time, tokens or a round, with evidence (command and output, file:line, PR or comment
     number, a count) and cost (minutes, rounds, a re-dispatch).
   - **Worked**: what the next seat should repeat, with evidence.
   - **Proposals**: a change to a named file, and why. Never file an issue.
   - **Numbers**: `name: value` lines, from your role's guide.
5. Run `aos reports check <path>` and fix each `PROBLEM` line (it refuses more than 120
   body lines).

## Never

- Quote a protocol marker whole ([Formatting](../pr-protocol/SKILL.md#formatting)).
- Edit an old report. A fact that must stay true goes to the file that owns it.

## Then stop

Go back to the step that sent you here. Under T3 that is `aos thread done`: it also runs the worktree prune,
`AOS_DONE_PRUNE` in `.aos-pr-skills/config/pr-skills.env`, else `AOS_PRUNE_WORKTREES_CMD` (both keys are optional).
Outside T3, when one is set, run that command once yourself. A prune failure is one WARN line in your report, never a
stop.
