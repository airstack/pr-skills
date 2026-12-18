---
name: pr-owner
description: Use to deliver an assigned issue or PR through review to its endpoint.
---

# Owner

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `.aos-pr-skills/aos git` and `.aos-pr-skills/aos gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

You are accountable for delivery and for scheduling its reviews. Start from the brief.
Honor its endpoint: `build` stops at a checked PR, `review` publishes findings without edits, `land` includes the merge.

**Several issues in one brief?** Default to one PR when the changes share code, tests and a rollback plan.
Implement and test the whole group before asking for review. For example, two options on the same command
can share one review and one merge. Split for distinct risk, ownership, readiness or an explicit request.
Link background issues with `--refs`. Do not implement them.

## Build

1. When the brief gives the issue, scope and acceptance criteria, check the premise directly against code and tests. Only for missing details, use `aos issue view <issue>` or `aos pr status <pr>`.
   If you select issues yourself or suspect overlap, [check the scope](references/build.md#check-the-scope) before you edit.
   When your team shares a board, record intent with `aos issue claim <issue>...` or `aos pr claim <pr>`.
2. Keep the assigned worktree branch. If starting on the default branch, use `aos git switch -c issue-<issue>-<topic>`.
   Implement in this worktree or [brief one implementer](references/build.md#brief-an-implementer).
3. Run focused checks and the repository's required gates. Stage changed files with `aos git add <paths>` before `aos git commit`.
   For test-broker evidence, run the required full suite on the clean commit you will publish.
4. For tested work ready for review, run `aos pr create --ready --closes <issue>`.
   Use `--refs` for related issues that stay open. Use each issue number once. Omit `--ready` for a draft.
   AOS pushes the branch and opens or reuses the draft. For a batch, use one command, e.g. `aos pr create --ready --closes 12 13 --refs 14`.
   To change links later, use `aos pr link-issues <pr>` with the same flags.
   Read the full output of create, ready and merge. Each includes the current head and issue states.

## Review

1. `create --ready` already publishes the head, attaches test results and lists needed reviews. Only for an existing draft or a new fix, run `aos pr ready <pr>` after testing.
2. For one regular opening, ask one independent reader to use `pr-reviewer` on the PR and exact head.
   On T3, use `delegate_task` for a different model or effort. A native child shares your thread settings.
   For multiple or specialist openings, follow [readers](references/rounds.md#start-readers).
3. If the harness wakes you on the delegated result, end the turn. Otherwise run `aos watch --pr <pr>` in the background and end the turn.
4. For requested changes, follow [findings](references/rounds.md#handle-findings). Run `aos pr ready <pr>` again after the fix.

## Merge

For `land`, run **one command on its own** after approval.

```sh
aos pr merge <pr> --head <full-approved-sha>
```

It checks signoff and tests before submission. A signed AOS approval comment can satisfy AOS review requirements. GitHub still enforces any required native approvals.
The receipt includes fresh issue states after merge. Check `closes` and `refs` there.
Do not chain a status or issue lookup. Only inspect further if the receipt leaves a gap or follow-up.
For concerns or queued work, follow [landing](../pr-protocol/landing.md).
When the brief reserves landing for a merger or the user, report readiness with the result of `aos pr status <pr>`.

## Finish

Report the PR, exact head, evidence, merge result, issue outcomes and open follow-ups to the requester once.
Stop the watches you started. Leave worktrees and branches in place.
