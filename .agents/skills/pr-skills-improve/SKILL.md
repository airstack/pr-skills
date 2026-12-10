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

## Overview

Turn the fleet's evidence into edits that make dev agents faster and cheaper. A run ends with hot fixes (one PR,
reviewed and merged), improvements (one draft PR for the owner), and the log the next run reads first. Defaults,
dispositions and the log: `references/run.md`; {{AOS_DOC_PR_IMPROVE}} overrides. Scripts:
`../pr-protocol/scripts/`.

## Before you start

1. Mint your signature (pr-protocol, "Signatures"). It is your `AOS_AGENT`, with `AOS_SKILL=pr-skills-improve`
   (pr-protocol, "Script lines", "Identity": under T3 record both once, else export both).
2. Read {{AOS_DOC_PR_IMPROVE}}, then `references/run.md`.
3. `../pr-protocol/scripts/aos-reports.py last --kind improve`. A path: read it; the window starts at its `until`;
   skip its Declined targets unless new evidence came in. No path: the last 7 days.
4. `gh pr list --state open --search "head:improve/"`. An open draft gets your new commits; never open a second.

## Gather

Read summaries, never transcripts or whole JSON.

1. Session reports by target: `../pr-protocol/scripts/aos-reports.py digest --since <window start>`.
2. Analyze reports: `aos-reports.py list --kind analyze --since <window start>`; from each, only
   `sed -n '/^## Findings/,/^## By role/p' <path>`. None in the last 24 hours: do pr-session-analyze's "Daily run"
   first.
3. Each report the policy's "Reports to read" names.

## Decide

Give each target one disposition (`references/run.md`, "Dispositions"). For each hot fix and improvement:

1. Prove the claim with one command at `origin/main`. For a model or effort change, use
   `../pr-session-analyze/scripts/cost_whatif.py`.
2. Edit the one file that owns the fact; point to it elsewhere.
   A file the skills lock lists (`.aos-pr-skills/config/pr-skills.lock`, or the file `AOS_SKILLS_LOCK` names), or a
   new file in a skill dir that holds one, is upstream's. Read `AOS_SKILLS_LOCAL_EDITS`: the environment, else
   `.aos-pr-skills/config/pr-skills.env`:
   - `no`: never edit it here. File the change as an issue on `AOS_SKILLS_UPSTREAM` (pr-protocol
     `references/install.md`, "Write pr-skills.env"), with the evidence, and log it under Handed off. An
     urgent fix also takes a `patch` line (pr-protocol `references/install.md`, "Make local edits").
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
5. Write the log (`references/run.md`, "The log").
6. Write your session report (pr-session-report).

Never edit outside the scope, or change a gate, a contract or an ADR to fit a finding.

## Scheduling

The owner sets it: a daily task at a fixed time (`OP|schedule`, `../pr-protocol/runtime/t3.md`; UNSUPPORTED: the
owner runs it by hand) with the prompt `Use the pr-skills-improve skill.`, an hour or more after the
pr-session-analyze run.

## Then stop

Report the log's path and the PR numbers.
