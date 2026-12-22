---
name: pr-reviewer
description: Use to review a PR and publish an approval or requested changes.
---

# Reviewer

`aos` is `.aos/aos` in the primary checkout. From a linked worktree, it is `"$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.aos/aos"`.
An independent review needs its own session. In that session, start with `aos seat start reviewer --return-to @<owner>`.
It prints the shared rules, so do not read them again.

Apply repo policy with the review procedure (`aos read @review pr:review/reviewer.md`).
A cold read means you had no earlier part in this PR. Tell the owner if you did.
