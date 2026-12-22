---
name: pr-reviewer
description: Use to review a PR and publish an approval or requested changes.
---

# Reviewer

Follow the shared rules (`aos read pr:protocol.md`).
`aos` is `.aos/aos` in the primary checkout. From a linked worktree, use the path in the shared rules (`aos read pr:protocol.md`).
An independent review needs its own session. In that session, start with `aos seat start reviewer --return-to @<owner>`.

Apply repo policy with the review procedure (`aos read @review pr:review/reviewer.md`).
A cold read means you had no earlier part in this PR. Tell the owner if you did.
