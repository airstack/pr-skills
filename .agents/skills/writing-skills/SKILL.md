---
name: writing-skills
description: Use when adding, changing, splitting or retiring a distributed pr-* skill in pr-skills.
---

# Write a distributed skill

Read [Development](../../../docs/DEVELOPMENT.md). Work from the repository root. The skills are in `skills/`.

## Before you edit

1. Name the decision that failed and the expected action. For a prose edit, name what must stay the same.
2. Read the descriptions of the adjacent roles together. Put the difference in the description text.
3. Choose the smallest change. Put a shared rule once in `skills/pr-protocol/`. Keep per-task values in the brief.

## Write

- State facts and actions. Address the reader directly. Use short sentences and active verbs.
- Put the condition first. Give one instruction per sentence.
- Use numbered steps for a sequence, bullets for independent rules and a table for alternatives.
- Put each stop or recovery next to its trigger.
- Use one name per role, action or state. Use placeholders such as `<n>` and `<alias>`.
- Never cite PRs or issues. History belongs in commits.
- Link to another skill by relative path. Cite shared rules as `aos read pr:<file>` and repository policy as
  `aos read @<alias>`.
- Give only commands that exist. Leave arguments to `--help` unless the choice matters.

## Verify

1. Trace one allowed action and the closest refusal through the old and new text.
2. For a retired skill, search for callers in skills, guides, docs and tests.
3. Run `scripts/test.sh tests.test_skills tests.test_references tests.test_docs`.

Get explicit approval before each live test with a model.
