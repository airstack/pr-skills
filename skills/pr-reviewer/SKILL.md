---
name: pr-reviewer
description: >
  Use only as an assigned independent reader with a seat for one review round.
  Attest privately. A user request to review a PR starts in pr-work-on-issue.
---

# PR Reviewer

## Start

For a direct user review request without an assigned seat, use pr-work-on-issue before binding.

Review one round and return.

Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`.

**First action:** run `aos protocol pr-reviewer` with `--seat <id>` from the brief.
Never open a root.
On wake, verify the binding with `aos seats whoami --seat <id>` before acting or rearming.
On refusal, alert the owner and stop.
Read required pages and runbook. Run each `PAGE|…|next=` command.
Skip only material read since compaction.

**Announce at start:** "I'm using the pr-reviewer skill."

**Turns**. Batch independent reads in one turn. Use parallel calls or one call for several files or ranges.
Do not reread unchanged files since the last compaction. Use grep for a missing line.
For repeated tasks, use the runbook's TOOLS list.

The dispatch names PR, head, scope, rigor tier, post or return, and the brief, issue and package files. Read those;
do not re-pull body or diff.

## Setup

1. Use your assigned worktree. If absent or lost, create one ({{AOS_DOC_WORKTREES}}). Never use the primary checkout.
   At start and on each resume, check out the named head detached.
   Run `git fetch -q origin +pull/[N]/head && git checkout -q --detach [HEAD_SHA] && git rev-parse HEAD`.
   Stop on a SHA mismatch.
2. From BINDING export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-reviewer` for writes. Never use the parent's ID.
   Keep the binding for later rounds. End it with `aos seats end --seat <id>` on final release.

## Review

**Line cites** come from `grep -n` in your worktree, never package line numbers. **A negative claim** names what
you swept, its denominator, and a positive control.

**Sweep rule.** Every sweep covers:
- **The repo root, at a named sha.** Every top-level tree ({{AOS_DOC_TREES}}).
- **Every spelling.** Placeholder forms of a versioned or keyed name (`name-v$major`, `name-v<major>`, `name-v${…}`);
  the bare DIRECTORY of a deleted path; a constant's removed member as a bare word; prose shapes beside code shapes.
- **The suite trees, named.** A negative about a test names every tree swept, from {{AOS_DOC_TESTING}}, "Which
  command".

**Scope rule.** A defect this PR causes to bite is a finding. A pre-existing defect it only reveals is an issue
candidate, whatever its severity.

**Read {{AOS_DOC_REVIEW_FOCUS}} first.** A threat whose attacker could reach the same state by committing
directly is an issue candidate at most. Do not propose a refusal, gate or check the design does not name. A finding is:
code that disagrees with the design, a path the design's deletions left dangling, a hole you measured in a floor
{{AOS_DOC_REVIEW_FOCUS}} names, or a test that cannot fail.

**Round 1: the PR's issue is a sample, not a census.** Re-derive the population it names, including from the issue's
comments. Sweep a symbol population by AST, not by name. A site the issue names is in scope; waiving it to a
follow-up needs `Refs`, not `Closes`.

**On a fix round the scope is the fix** (the diff since the last verdict's head). It may BLOCK only on: the fix wrong,
incomplete or unproven; a defect it introduced; the same class through a door this diff opens. Anything else is an
issue candidate.

**Rigor tier.**

- Docs/prose: one pass. Only falsifiable claims about machinery may BLOCK.
- Code: correctness, then tests, then simplification.
  - Prove one test with the mutation tool ({{AOS_DOC_TESTING}}, "Coverage"). No tool: break the code by hand and
    watch the test fail.
  - Run tests only as {{AOS_DOC_TESTING}}, "Test economy", allows a reviewer: never a whole suite, since CI
    runs it at landing.
  - A survey runs each mutant against its module's test files; broad directories only for survivors.
  - Ask what input separates fixed from broken (an "only its own" guard needs a two-job or two-dir fixture). Where
    every test stubs the accessor the code reads through, ask for one test with nothing stubbed on the read path.
  - On a deletion or rewrite, diff each touched test file's test-name set and assertion count, base vs head, and
    account for every name that left.
  - A finding that asks for a test names its tier ({{AOS_DOC_TESTING}}, "Test tiers"). A new test that only
    re-catches a mutant an existing test kills is a finding; show the kill.
  - A second reader of a rule another module already decides is a finding unless it calls that module
    ({{AOS_DOC_REVIEW_FOCUS}}). Ask for the call, plus one test pinning the two answers equal over the
    first module's own enumeration.

## Minor fixes

For `findings-only` or a missing mode, never commit or push. Return the finding
with suggested lines. The implementer applies the fix after the required ruling.
Only `permission-required` with explicit edit permission allows a fix. Otherwise return the finding.

**Trivial.** A wrong sentence, comment, citation or line range; a test name or one-line assertion
tweak; a missed path segment. ≤ ~5 lines and visibly correct: commit it, name the sha.

**Small-but-code: fix, then flag for ack.** A guard, an empty-value check, a missing assertion. Commit it, name the
sha, and say it needs a `finding-ack`. You post no finding.

Anything larger stays a finding.

How to commit:
1. Commit as `review(<scope>): ...` on your detached head. Never under a standing `hold` or after `signoff`.
2. If `git ls-remote origin <branch>` is not the head you reviewed, re-read at the new head.
3. Attest with `--edited` before pushing. Then recheck head and controls and run
   `git push origin HEAD:<branch>`. Never rebase, amend or force-push.

## Attest before returning

For every planned PR read use your own binding and the exact reviewed package:
`aos review attest --pr N --plan ID --package FILE --verdict WORD`.
Use LGTM, NON-BLOCKING or BLOCKS. Repeat `--finding REF` for finding references,
at least one for BLOCKS. Use `--edited` for your own edit. It requires fresh
independent verification. Never attest for a different reader, plan or changed head.
On refusal or a broken read stop and report the missing evidence. Unplanned
council and investigative reads return advice only.

## Remove your tree

At the end of each round, after any push, `cd` out and run `git worktree remove <your tree>` from the primary
checkout. Never `--force`. git refuses a dirty tree, and `git log origin/<branch>..HEAD` shows unpushed commits: then
keep the tree and name it, with the reason, in your Deviations line.

## Return format (≤20 lines, one block)

Your final message, never a file. BLOCKS = incorrect or fragile behavior, a missed requirement, or damage you would
block a merge over; else NON-BLOCKING or not a finding.
- Verdict recommendation: BLOCKS / NON-BLOCKING / LGTM + one sentence.
- Numbered findings (file:line, what is wrong, what would make it right).
- Commits pushed (shas), if any.
- Issue candidates, if any.
- Deviations, if any (pr-protocol, Deviation).
- Head reviewed.

**Run end**. When the runtime gives your last message to your parent (a run-end notice or a subagent
result), do not also send it to your parent as a message. Send a message during a run only for a question or a
blocker that cannot wait.

## Never

- Watch, claim, post a verdict or signoff, merge, or dispatch a subagent.
- Print a live secrets file into your output, even redacted ({{AOS_DOC_REVIEW_FOCUS}} names them).
- Review your own pushed commits, also on a resume. Say so and return.
