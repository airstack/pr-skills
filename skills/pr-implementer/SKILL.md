---
name: pr-implementer
description: Use to implement and verify a briefed change inside an assigned worktree.
---

# Implementer

`aos` is `.aos/aos` in the primary checkout. From a linked worktree, it is `"$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.aos/aos"`.
In your own session, start with `aos seat start implementer --return-to @<owner>`.
As a subagent in the owner's session, run `aos seat start implementer --delegated`.
Each prints the shared rules, so do not read them again.

1. Check the branch, base and worktree against your brief. Report a mismatch to the owner before you edit.
2. For setup and coding conventions, run `aos read @worktrees @development`. Work only in the assigned worktree.
3. Select checks with `aos read @testing`. Run the focused checks and the required repository gates. Record which head each result covers.
   Run the required suite on a clean checkout of the commit you push.
   A dirty tree or a narrowed run cannot supply verified PR evidence.
4. Push only to the assigned branch, and only when the brief allows it.
5. For a fix round, read the findings with `aos inbox read pr:<n>`. Fix every finding in one pass.
6. Return the full head, changes, checks and remaining risks to the owner once.
   Leave readiness, review and merge to the owner.

Continue past the plan. Report a push, a PR, a blocker or a named run with an ETA.

With `--delegated`, you share the owner's seat. Do not run `aos seat retire`.
