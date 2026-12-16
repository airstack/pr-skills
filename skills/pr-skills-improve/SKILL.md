---
name: pr-skills-improve
description: >
  Use when asked to improve the pr-* skills, AGENTS.md or the dev docs from
  fleet evidence (session reports, transcript digests, failing commands,
  wasted tokens or cache, slow seats, too many test runs), or when a
  scheduled self-improvement run starts. Not for one known bug: that is
  pr-work-on-issue.
---

# Skills Improve

Use fleet evidence to reduce agent time and cost. Review and merge hot fixes in one PR.
Leave improvements in one draft PR for the owner. Record the run for the next session.
{{AOS_DOC_PR_IMPROVE}} overrides the defaults. Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`.

## Before you start

1. Read fleet reports without a seat. For operational work start pr-work-on-issue with its own binding.
2. Read {{AOS_DOC_PR_IMPROVE}}, then [Run](references/run.md).
3. `aos reports last --kind improve`. A path: read it; the window starts at its `until`;
   skip its Declined targets unless new evidence came in. No path: the last 7 days.
4. `gh pr list --state open --search "head:improve/"`. An open draft gets your new commits; never open a second.

## Gather

Read summaries, never transcripts or whole JSON.

1. Session reports by target: `aos reports digest --since <window start>`.
2. Analyze reports: `aos reports list --kind analyze --since <window start>`; from each, only
   `sed -n '/^## Findings/,/^## By role/p' <path>`. None in the last 24 hours: do pr-session-analyze's "Daily run"
   first.
3. Each report the policy's "Reports to read" names.

## Decide

Give each target one disposition ([Dispositions](references/run.md#dispositions)). For each hot fix and improvement:

1. Prove the claim with one command at `origin/main`. For a model or effort change, use
   `aos session cost-whatif`.
2. Edit the one file that owns the fact; point to it elsewhere.
   A file the skills lock lists (`.aos-pr-skills/config/pr-skills.lock`, or the file `AOS_SKILLS_LOCK` names), or a
   new file in a skill dir that holds one, is upstream's. Read `AOS_SKILLS_LOCAL_EDITS`: the environment, else
   `.aos-pr-skills/config/pr-skills.env`:
   - `no`: never edit it here. File the change as an issue on `AOS_SKILLS_UPSTREAM` (pr-protocol
     `references/install.md`, "Write pr-skills.env"), with the evidence, and log it under Handed off. An
     urgent fix also takes a `patch` line ([Make local edits](../pr-protocol/references/install.md#make-local-edits)).
   - `yes` or unset: edit it here, and file the same issue upstream so the next update keeps it.
3. Make the smallest edit that removes the cost. A script edit comes with its test, written first.

## Act

1. **Hot fixes.** File one issue listing them, with evidence ({{AOS_DOC_ISSUE_TRACKER}}). Take it through
   pr-work-on-issue in Land mode. If a live director takes it, log it under Handed off.
2. **Improvements.** Worktree on `improve/<date>` ({{AOS_DOC_WORKTREES}}), one commit per target.
   Run {{AOS_DOC_TESTING}}, "Checks before a push". `gh pr create --draft`; body: one row per change (target,
   evidence, change, figure to watch). Never mark it ready or merge it.
3. **Issues.** One per area, per {{AOS_DOC_ISSUE_TRACKER}}.
4. Link each PR you opened to your thread: `OP|link-pr` (UNSUPPORTED: skip it). This skill loads no runbook:
   read the section in `../pr-protocol/runtime/t3.md` under T3.
5. Write the log ([The log](references/run.md#the-log)).
6. Write your session report (pr-session-report).

Never edit outside the scope, or change a gate, a contract or an ADR to fit a finding.

## Scheduling

The owner sets it: a daily task at a fixed time (`OP|schedule`, `../pr-protocol/runtime/t3.md`; UNSUPPORTED: the
owner runs it by hand) with the prompt `Use the pr-skills-improve skill.`, an hour or more after the
pr-session-analyze run.

## Then stop

Report the log's path and the PR numbers.
