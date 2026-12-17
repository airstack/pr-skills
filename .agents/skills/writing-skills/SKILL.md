---
name: writing-skills
description: Use when adding, changing, splitting or retiring a distributed pr-* skill in pr-skills, or diagnosing repeated dispatch mistakes in its briefs.
---

# Write a distributed role

Read [Development](../../../docs/DEVELOPMENT.md). Work from the repository root.
Find the distribution with `python3 scripts/layout.py skills`. Keep development tools upstream.

## Before you edit

1. Identify the decision and the expected action. For a prose edit, name what must stay the same.
2. Find an example or [write a pressure case](references/behavior.md). Keep the original for comparison.
3. [Choose the smallest change](references/authoring.md). Check the [contracts](references/contracts.md) of affected roles, scripts and callers.

## Write instructions

Keep the description narrow. State when to invoke this skill. Put redirects and exclusions in the body.

Adapt [ASD-STE100, section 5](https://www.asd-ste100.org/assets/files/ASD-STE100_ISSUE9.pdf#page=87)
to skill prose. Keep exact technical terms.

- Address the reader directly. Use active verbs. Name the actor when another seat acts.
- Put the condition first. Give one instruction per sentence unless actions must occur together.
  Keep all actions under their condition. Repeat the condition or use “Otherwise” when you split a branch.
  Aim for 20 words or fewer per procedural sentence.
- Use one name per role, action or state. Keep user requests distinct from seat assignments.
- Use numbered steps for a sequence, bullets for independent rules and a table for alternative paths.
  Use headings that name the task. Keep commands and output fields in code spans.
- Put each refusal, stop or recovery next to its trigger. Keep required actions out of notes.
- Never cite PRs or issues in skills or references. Keep the history in commits and PR descriptions.
  Use placeholders such as `<pr>` and `<issue>` for work identifiers.
- Remove repeated explanations. Preserve authority, order, exceptions, limits and exact commands.
  Check callers before changing a heading, step number or shared sentence.

**Example**

> If the seat check fails, alert the operator and stop before dispatch.

## Paths and scripts

- Link static documentation from the file that contains the link. Use descriptive text and link to the
  relevant heading on first use. From a reference, link back to the skill with `[Setup](../SKILL.md#setup)`.
- Put placeholders such as `#<b>` in code spans. Fence multi-line templates so GitHub shows each field literally.
- Escape literal pipes as `\|` in table cells, even inside code spans. Check the rendered columns.
- Resolve local script links from the document. Keep commands and runtime files in code spans.
- Define `aos` and `<aos>` before use. Start with the brief’s path or the skill checkout’s `.aos-pr-skills/aos`.
  Copy the loader’s `AOS|launcher=` value with its quotes for `<aos>` in commands, briefs, recovery steps and wakes. Keep bootstrap,
  external adapters and configured hook entry points independent of the launcher.
- Keep the checkout as the working directory. In shell blocks, give executable paths or define the path variables.
- Define each state file's location before use. Name the reference and section for its format.
- Explain tool choices where they arise. Recommend `--help` only when supported and needed.
  Follow the runbook's first-use rule for configured tools.

## Verify

1. Trace one allowed action and the closest refusal through both versions.
2. Run the [offline gates](references/benchmarks.md). Compare the committed candidate with the released control.
   For prose edits, also measure the change from the parent. Include any added required reads.
3. Run the full suite once at landing. Report checks, sample counts and gaps in the PR.
   Mark unobserved behavior as pending.

Get explicit owner approval before each live test, judge, cold read or retry.
