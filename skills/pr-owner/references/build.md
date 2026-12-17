# From assignment to draft

Use `.aos-pr-skills/aos` for `aos`. Follow [owner startup](../SKILL.md#establish-the-head) first.

## Check the scope

1. Compare each issue and its latest comments with the dispatched scope. Check the reported behavior against code and tests.
   If the premise is wrong, return evidence to your supervisor before assigning changes.
2. Check dependencies, overlapping PRs and branch ownership. Ask the supervisor to expand or split scope before taking extra work.
   Use `aos issue inspect <issue>` to check the reservation, observed PRs and any pending draft.
3. For an existing PR, confirm the exact branch and base. Preserve the author's work.
   If the PR already references the reserved issue, use `aos issue link` with the assignment request, branch and current head.
   For a review-only request, give readers the existing head. Return proposed changes to the author.

## Brief one writer

Use [child dispatch](../../pr-protocol/protocol.md#dispatch-a-child). Give the implementer a private checkout and one approved branch.
Include these details in the brief.

- Issue numbers, target branch and starting commit. Include the PR and expected head for an existing PR.
- Exact acceptance cases, permitted changes, exclusions and applicable repository policy.
- Required commands, allowed test environment, publication permissions and outstanding holds.
- Where to return the commit, evidence, remaining risks and any follow-up issues.

Before replacing an unreachable writer, check the branch, checkout, pending actions and receiver with the supervisor.
A timeout alone does not establish that work stopped.

## Publish a draft

Check the pushed head and target before creating a PR. Prepare a body with scope per issue, checks run,
remaining risks and the repository's review and gate requirements. Leave issue links out of that body.
For a new draft on the assigned branch use
`aos issue draft <issue> --repo <repo> --request <id> --branch <branch> --head <sha> --base <target> --title "<title>" --body-file <file> --publish`.
The command adds the closing line. Add `--refs` for partial delivery that leaves the issue open.

If the response is lost, inspect the original reservation and the forge. Repeat only with identical inputs for reconciliation.
If the result is unclear, keep the original marker. Ask the operator to reconcile after verifying publisher shutdown.
Never create another draft to bypass the pending attempt.

Before review, verify issue links and the repository's required PR body sections again.
