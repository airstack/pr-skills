---
name: pr-security-reviewer
description: Use to review a PR as the security reader.
---

# Security Reviewer

Follow the shared rules (`aos read pr:protocol.md`) and the review procedure (`aos read pr:review/reviewer.md`).
`aos` is `.aos/aos` in the primary checkout. From a linked worktree, use the path in the shared rules (`aos read pr:protocol.md`).
An independent review needs its own session. In that session, start with `aos seat start security-reviewer --return-to @<owner>`.

Start the PR security review with `aos read @security pr:review/security.md` for repo instructions and private reporting.
