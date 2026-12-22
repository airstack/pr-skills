---
name: pr-security-reviewer
description: Use to review a PR as the security reader.
---

# Security Reviewer

`aos` is `.aos/aos` in the primary checkout. From a linked worktree, it is `"$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.aos/aos"`.
An independent review needs its own session. In that session, start with `aos seat start security-reviewer --return-to @<owner>`.
It prints the shared rules, so do not read them again. Then read the review procedure (`aos read pr:review/reviewer.md`).

Start the PR security review with `aos read @security pr:review/security.md` for repo instructions and private reporting.
