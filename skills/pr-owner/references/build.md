# From assignment to draft

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow [owner build](../SKILL.md#build).

## Check the scope

1. Use `aos issue view <issue>` for missing issue details or comments.
   If the premise is wrong, return evidence to the requester before you change code.
2. When selecting a batch yourself, run `aos issue batch <issue>...` to check for overlapping work.
   For an assigned group, run it only if you suspect overlap.
   Follow the grouping criteria in [Owner](../SKILL.md).
3. Ask the requester before you take work outside the brief. A claim records intent. It never expands scope.
4. For an existing PR, confirm the branch and target with `aos pr status <pr>`. Preserve the author's work.
   For a review-only endpoint, start readers on the existing head. Return proposed changes to the author.

## Brief an implementer

[Start the participant](../../pr-protocol/protocol.md#start-a-participant) with role `implementer`.
Give it a private worktree and one branch. Include these details in the brief.

- Issue numbers, target branch and starting commit. For an existing PR, give the PR and expected head.
- Exact acceptance cases, permitted changes, exclusions and applicable repository guidance.
- Required checks, allowed test environment and whether it may push.
- Where to return the commit, evidence, remaining risks and any follow-up issues.

Before you replace an unreachable writer, check the branch and any unpublished work. A timeout alone does not prove work stopped.
