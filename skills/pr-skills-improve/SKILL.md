---
name: pr-skills-improve
description: Improve pr-* skills, AGENTS.md and cited docs from fleet evidence, daily or on a schedule. For one known bug use pr-work-on-issue.
---

# Improve skills from measured evidence

## Purpose

Reduce agent time and cost. Send proven hot fixes for landing.
Keep improvements in one draft PR. Log a disposition for every target.

## Policy

Read without a seat. Use `.aos/aos` for `aos` in the primary checkout.
Check `aos read --aliases`. Read `aos read @improve` when mapped.
Repo policy overrides the default scope, hot fix kinds and reports to read.
Use defaults for absent policy. If a mapped document fails to load, report the error and stop.

## Before you start

1. Run `pr-telemetry status NAME` for the registration. Use `runs` as RUNS.
   If unregistered, tell the owner and stop. Keep all run files private.
2. List `ls "$RUNS/improve"`. Read the newest log. Start at its front matter `until`,
   or seven days ago for the first run. Skip Declined targets unless new evidence arrived.
   Check the previous Watch figures against new Findings. Mark missing figures unknown.
3. Run `gh pr list --repo OWNER/REPO --state open --search "head:improve/"`.
   Reuse the open draft and its branch. If the choice is ambiguous or a PR is ready,
   ask the owner before editing. Never create a second open improvement PR.

## Gather

If no digest covers the last 24 hours, run the Daily run in pr-session-analyze first.
Set the window end to now in UTC. Select daily Markdown digests in `$RUNS/analyze`
that ended after the previous cutoff and through this cutoff.
Read only Findings from each. This accepts numbered and unnumbered headings.

`awk '/^##[#]? (2 )?Findings$/ {show=1; next} /^## / || /^### / {show=0} show' "$digest"`

Also read the summaries of any extra reports named by repo policy.
Never read transcripts or whole JSON files. Group repeated targets.
Keep the evidence window and session counts. A digest figure or a command you ran is evidence.

## Decide

Default scope includes installed skills in `.agents/skills/`, their scripts and tests,
`AGENTS.md`, docs the skills cite and repo AOS config in `.aos/config/`.

Default hot fixes restore a command that fails as written, repair a missing file or heading
reference, or fix a fleet script that crashes or prints a line no skill explains.
Wording changes, new rules and token savings are never hot fixes.

| Disposition | When |
|---|---|
| Hot fix | Its kind is a hot fix by default or policy, and a session shows it broke |
| Improvement | Inside scope and seen in two or more sessions, or one in-scope cost the digest ranks in its top five |
| Issue | Outside scope, or it needs a design or the owner's choice |
| Decline | A one-off, fixed on main already, or a past decline with no new evidence |

## Prove each claim first

Fetch main. In a clean worktree at `origin/main`, run at least one safe check per
hot fix or improvement. Record the command and figure. For model or effort changes,
run the cost swap below. For docs, show the cited section with `aos read 'docs:<file>#<heading>'`
and quote the digest's read figures. Decline unsupported claims.

## Edit rules

Edit only the file that owns the fact. Make the smallest change that removes the cost.
Write a failing test before changing a script.
Files listed in `.agents/skills/.aos-skills` belong upstream.
For a local change to one, file the same change as an upstream issue.
AOS skill setup refuses local conflicts. Preserve the patch, reconcile it with the owner
and retry the update only after resolving the conflict. Never rewrite manifest hashes.

## Act

- For a hot fix, file one issue. Hand it to pr-work-on-issue in Land mode with the proof.
- For improvements, use a separate worktree on `improve/<date>` or the existing draft branch.
  Make one commit per target. Follow `aos read @testing`. Push after checks pass.
  Create the draft with the command below or update the existing draft.
  Include one row per change with target, evidence, change and figure to watch.
- For issues, follow `aos read @issues`. File one per area and include the proof.
- Link each PR to the thread when supported. Share only scrubbed aggregates.

## Measure

For each skill change, name a Watch figure and the benchmark case that measures it.
Ask the owner before any live benchmark. Use the same manifest and models for both arms.
On the next run check the figure in the digest. Record the change or a coverage gap.

## The log

Write `$RUNS/improve/<until>.md` even if nothing changed. Create the directory if needed.
Use UTC `YYYY-MM-DDTHHMMZ` for the filename. Keep empty sections.

```markdown
---
kind: improve
since: <ISO start>
until: <ISO end>
prs: [<numbers>]
issues: [<numbers>]
---

## Read
- <inputs and counts>

## Changed
- [<target>] <change and proof> (PR #<n>). Watch: <figure and case>.

## Handed off
- [<target>] <recipient and issue or PR>

## Filed
- [<target>] #<n> <reason>

## Declined
- [<target>] <reason>
```

## Command reference

| Command | Result |
|---|---|
| `pr-telemetry status NAME` | Cache health and run directory |
| `pr-telemetry report digest NAME --since last --write "$RUNS/analyze"` | Daily Markdown and JSON paths after collection |
| `pr-telemetry report digest --series FILE --arm candidate` | Combined candidate digest. Use only Findings. |
| `pr-telemetry report cost NAME --since START --until END --swap ROLE=MODEL:EFFORT` | Estimated window cost. Repeat swaps for multiple roles. |
| `pr-telemetry report compare NAME --from OLD --to NEW` | Aggregate tag differences |
| `pr-telemetry report compare --series FILE --from control --to candidate` | Paired medians and verdict from series.json |
| `pr-telemetry session NAME UUID` | Session summary for verification only |
| `pr-telemetry trace NAME CALL` | Correlated call records for verification |
| `aos read @improve` | Policy text. Substitute a mapped alias or a quoted section selector. |
| `aos read --aliases` | Repo alias map |
| `aos events status` | Retention, gaps and coverage |
| `aos events log --call ID` | Logs for one call |
| `gh pr list --repo OWNER/REPO --state open --search "head:improve/"` | Open branches and PR numbers |
| `gh pr create --draft --repo OWNER/REPO --head BRANCH --base main --title TITLE --body-file FILE` | Draft URL |

Use zoned timestamps for START and END. Reports print Markdown by default.
Read coverage on exit 1 (partial or unavailable). Exit 0 means complete, 2 invalid input,
3 missing registration or cache. Series compare uses 0 for improved or neutral,
1 incomplete, 4 regression and 5 invalid. Other telemetry commands print JSON.
They exit 0 on success, 1 for partial or unavailable and 2 for usage.
AOS exits 0 on success, 1 for read errors, 2 for usage or config, 74 for storage and 75 for busy.
GitHub CLI exits 0 on success, 1 for failure, 2 for cancellation and 4 for authentication.
Resolve errors before acting.

From the benchmark driver checkout, use `python3.15 -m trials` as `trial`.
These commands exit 0 on success. Stop on any nonzero exit.

| Command | Result |
|---|---|
| `trial plan --bench` | Ordered trial pairs |
| `trial bench init SERIES --control BASE --candidate BASE --patch PATCH --out DIR` | Frozen series with a candidate skill patch |
| `trial bench add OBSERVATION --series DIR` | Updated series.json after an approved trial |
| `trial bench check --series DIR` | Series validation. Partial series can pass. Use compare for the verdict. |

## Never

Never edit outside scope. Never change a gate, contract or ADR to fit a Finding.
Never mark the draft ready or merge it.

## Scheduling

Schedule `Use the pr-skills-improve skill.` daily at least one hour after pr-session-analyze.

## Then stop

Report the log path and PR numbers. Stop.
