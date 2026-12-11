---
name: pr-security-review
description: >
  Use when asked to run a security review of the repo's code (weekly,
  end-of-arc, or scheduled): one lead, slice reads on each model the
  policy lists, one merged report, a compare with the last report, one
  issue per fix. Not for one PR's
  diff: that is pr-review-subagent or /security-review.
---

# Security review

## Overview

**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-security-review` and read its output: your
required reads and your runbook (#75, #145). On a `PAGE|…|next=` line, run the next command. Skip it only
when you read them since your last compaction. Scripts: `../pr-protocol/scripts/`.

**Signature:** mint `sec-<YYYY-MM-DD>-<host>[pr-security-review|<model>:<effort>]@<machine>`, with the model and
effort your brief names. Export `AOS_AGENT` and `AOS_SKILL=pr-security-review` only in a shell call that posts or
writes. Under T3, record them once (`../pr-protocol/scripts/aos_seats.py identity set '<signature>' pr-security-review`)
and leave them out of reads, `aos-models.py pick` too; with no T3, export them for `pick` as well (#118).

**Turns** (#117). Batch independent reads in one turn: parallel tool calls, or one call that reads several files
or ranges. Do not read a file again when it has not changed since your last compaction: keep what you need, or
grep the one line. When a task repeats, use a tool from your runbook's TOOLS list.

A read-only review of the code at one pinned commit. It ends with:

1. One report, `<YYYY-MM-DD>-<scope>.md` in the reports directory, from `references/report-template.md`.
2. Fix issues, one per fix-worthy finding or batched by service, each with a kind label, a priority and the security
   label ({{AOS_DOC_PR_SECURITY}}, "Reports"). No `ready` or `lane:*` label: the director schedules.
3. One docs-only PR with the report (and any change to this skill).

The repo's facts (system, contract docs, reports, code search, slices, checklist, usual breaks) are in
{{AOS_DOC_PR_SECURITY}}. The newest report is the baseline.

## Rules

- **Pin** `origin/main`'s SHA after a fetch, in every brief and the report. Findings cite `file:line` at it.
- **Read only.** No code change, call to a live deployment, or full test gate. One package's suite to prove a
  finding is allowed ({{AOS_DOC_TESTING}}, "Which command").
- **One lead, independent reads** (#91): one lead seat, started from `aos-models.py pick security-lead` (by the
  director, `references/reviewer-briefs.md`, or by the owner). The lead runs each slice on every model
  `pick security-slice` prints: by default every top-tier model the harness can run; for a two-vendor review the
  repo's policy lists one model per vendor with `need: all` (`/pr-setup`). The reads never see each other's answers.
  The lead joins them and posts once.
- **A director only when the brief names one.** Send a director a message (`OP|message-seat`) only when your brief
  names its thread. Else report to the owner in this chat.
- **Run end** (#103). When the runtime gives your last message to your parent (a run-end notice or a subagent
  result), do not also send it to your parent as a message. Send a message during a run only for a question or a
  blocker that cannot wait.
- **A finding has a path:** attacker, what they send, what they get. No path: "checked and sound", or drop it.
- **The docs are the contract** ({{AOS_DOC_PR_SECURITY}}, "Contract docs"). A promise the code breaks is a
  finding. An accepted residual written there is not, unless the code is weaker than the text.

## Steps

1. **Read** the review issue, {{AOS_DOC_AGENTS}}, the contract-doc sections, the last report, and open security issues
   (`gh issue list --label <the security label> --state open`).
2. **Find what is new:** `git log --oneline <last report's commit>..HEAD` and the specs it names. Weight it most;
   say what you weighted.
3. **Fan out:** one read (`OP|start-read`) per slice ({{AOS_DOC_PR_SECURITY}}, "Slices"), all at once, each on
   its sections of "Checklist". Brief: `references/reviewer-briefs.md`. Check "Where this repo breaks" first; add a
   new shape there when you find one. Models: run `../pr-protocol/scripts/aos-models.py pick security-slice`. Start
   one read per slice and `PICK|` line, with its fields: `pick` gives the default (`../pr-protocol/references/models.md`, "The one rule"). A `GAP|` line: follow
   `models.md`, "Gaps", item 1 or 2. The owner is in this chat: ask. Else hold that read, and write the `GAP|` line
   as `needs-owner` to your handoff (and, when your brief names a director, send it there: `OP|message-seat`). Go
   on with the other reads. The fan-out is done only when every read has run, or the owner approved a change.
   Fewer than two `PICK|` lines: the report's Reads row says "one model", and tell the user, as for a `NOTE|`.
   As each answer arrives, write it to `<main checkout>/<state>/security-review/<date>/<slice>-<model>.md` (outside
   git): slice, model, answer. After a compaction, read those files first. Join each slice's answers.
4. **Read the hottest code yourself,** whole files: the newest security-sensitive code and the lead's list in
   "Slices".
5. **Second wave** for the coverage gaps that matter, started as in step 3. Give it the code and the checklist, not
   your hypothesis.
6. **Verify and rate.** Re-read the code for every medium-or-higher subagent finding; say which you did not. Rate
   with "Severity". De-duplicate; two slices or two models finding one defect raises confidence. Re-check in the
   code a finding only one model has.
7. **Merge** into one list, most severe first: severity, service, `file:line`, impact, evidence, fix, and which
   slice and model found it. Settle every duplicate and every disagreement between models in words. Then "checked
   and sound" with `file:line`, then "not reviewed". Write the draft report.
8. **Check the draft** once, with a second read: one fresh read (`OP|start-read`) from a new
   `pick security-slice`, on its first `PICK|` line whose model differs from your own; with none, its first line.
   Brief: "Read-only: change no files, post nothing."; the draft report; the pinned commit; and "check each
   finding's path and severity against the code, and name what the draft missed in the code it cites; at most 600
   words". Settle each point it raises in the draft, in words.
9. **Compare:** fill "since last review" (`references/report-template.md` § Compare).
10. **File** per {{AOS_DOC_PR_ISSUES}}. Search open issues first; add evidence to an existing one instead of a
   twin. High or critical: its own issue, at one of the top two priorities in `AOS_PRIORITIES`. Low findings of one
   area: one batch issue. Info: report only, unless the fix is one line. Put the issue number beside each finding.
   Ids never change (`references/report-template.md`, Ids).
11. **PR:** one docs-only PR, `Closes #<review issue>`, plus what {{AOS_DOC_VERSIONS}} asks. Mark it
    ready; a lane reviews and merges it. Report the PR and the counts (c/h/m/l/i): to the director
    (`OP|message-seat`, as your brief words it) when your brief names one, else to the owner in this chat. Then
    stop.

## Severity

A tenant is what {{AOS_DOC_PR_SECURITY}}, "The system", says one is.

- **critical**: an outsider or a tenant reads or writes another tenant's data, mints a token, or runs code on the
  system. Fix before anything else ships.
- **high**: a signed-in user gains another person's credentials or data, or a tenant escapes a documented boundary,
  with a realistic path.
- **medium**: a real defect that needs a second condition (name it): a compromised or buggy internal component, a
  demoted insider, social engineering with weak gain, or a deletion or backup that silently loses its guarantee.
- **low**: a defence-in-depth gap, a gap in the record of who did what, a doc promise the code breaks with small gain, a
  cost an attacker can run up.
- **info**: hardening, design notes, a guard that passes vacuously with no live violation.

"Latent" beside a level: not reachable today; becomes that level when a named, planned change lands. File it, and say
what must not ship before it.
