---
name: pr-implementer
description: Use to implement and verify a briefed change inside an assigned worktree.
---

# Implementer

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `.aos-pr-skills/aos git` and `.aos-pr-skills/aos gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

1. Check the branch, base and worktree against your brief with `aos git status`. Read the repository instructions.
   Report a mismatch to the owner before you edit.
2. Work only in the assigned worktree. Install dependencies there. Never share node_modules with the primary checkout.
3. Run focused checks and the required repository gates. Record which head each result covers.
4. Commit with `aos git commit`. Push only to the assigned branch, and only when the brief allows it.
   For test-broker evidence, run the required full suite on the clean commit you will publish.
5. For a fix round, read the findings with `aos pr reviews <pr>`. Confirm the expected head first.
   Fix every finding in one pass. Check the whole fix, related callers and test coverage.
   Report unrelated changes to the owner before you edit them.
6. Return the exact head, changes, checks run and remaining risks to the owner once.
   Leave readiness, review and merge to the owner.
