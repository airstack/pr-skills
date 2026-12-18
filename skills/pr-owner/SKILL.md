---
name: pr-owner
description: Use to own a dispatched PR or issue through the assigned build, review or supervised landing.
---

# Owner

Use `.aos-pr-skills/aos` for `aos`.
In your assigned checkout, first run `.aos-pr-skills/aos protocol pr-owner --skill-version {{AOS_SKILLS_VERSION}}`.
Read the full output through `END PROTOCOL` without filtering or truncating it. Use the printed binding for subsequent calls.
If your thread has no assignment, ask your supervisor to bind it before retrying.

## Establish the head

For a new issue, overlapping scope or a lost draft response, follow [scope and build](references/build.md).

1. Check `aos fleet assignment status <owner>` for dispatch, scope and terminal permission. Return mismatches to the supervisor.
   Run `aos watch --timeout 0` alongside the status check. Process the batch and acknowledge the assignment before dispatch.
   Read `aos pr brief <pr> --repo <repo>` or `aos issue brief issue <issue> --repo <repo>`.
2. For review only, skip edits and builds. Otherwise [dispatch an implementer](../pr-protocol/protocol.md#dispatch-a-child) in an isolated worktree.
   Give it the branch, target, allowed writes and required checks. Keep its seat ID for the plan.
3. For a new PR, confirm the branch is pushed. Use `aos issue draft` with the request, exact head, base and `--publish`.
   It adds the closing line and binds the PR. Use `aos issue link` for an existing PR that already references a reserved issue.
4. For authorized manual CI, read the workflow policy from the default branch. Verify the pushed workflow matches it.
   For each head, including fixes, reuse an exact run or dispatch the configured workflow on the verified branch.
   Review while CI runs. Report missing permissions or a changed workflow to the supervisor.
   Check target, closing intent, body requirements and gates before review. A review-only owner reports gaps to the author.
   Refresh stale evidence with `aos fleet sync --repo <repo> --pr <pr>`.

## Review and return

For cold reads, fixes, public findings or queue changes, follow [review rounds and recovery](references/rounds.md).

1. For review and signoff use the current `--repo`, exact `--head` and every assigned `--issue` where supported.
   Run `aos pr review classify <pr> --head <sha>` for ordinary work. Use `--previous` with the prior classification ID for a fix.
   Ask the root only for exceptions. A specialist reader alone does not change the risk class.
2. Fetch the commits. Use `aos pr review package <pr> --repo <repo> --head <sha>` for a full package.
   Choose `pr-reviewer` with `review-reader` or `pr-security-reviewer` with `security-reader` for each reader.
   Follow [reader dispatch](references/rounds.md#prepare-the-readers).
   Bind the required independent readers before they read. Give each a distinct identity, receiver and clean checkout.
3. Run `aos pr review plan --publish` to announce the round with the classification and head. Supply `--implementer` except for review-only assignments.
   Pair regular `--reader` seats with `--package` and fresh `--cold` seats with `--cold-package`.
   Send the plan ID, package path, issue list and restrictions. Cold readers wait for the regular round to clear.
4. Check `aos pr review status`. Route findings to the implementer and original reader as permitted.
   For changed code, refresh evidence, classification and packages. Replace the plan with `--previous`.
   Run `aos pr review verify --publish` against the current plan to post the signed verdict. Report at the authorized endpoint.
   For `build`, return the checked PR without signing for landing. For `review`, report findings without changing the PR.
5. Only for `land`, ensure the PR is ready for review and checks pass.
   Verify shutdown and retire finished readers and implementers before enqueue. Keep their worktrees until landing.
   Use the same PR, repository, head, plan and issues for both commands below. Add any required
   `--gate` to signoff and `--after` prerequisites to enqueue. Never merge as owner.

   ```sh
   aos pr publish signoff <pr> --repo <repo> --head <sha> --plan <id> --issue <n> --publish &&
   aos pr landing enqueue <pr> --repo <repo> --head <sha> --plan <id> --issue <n> --primary-issue <n>
   ```
6. Enqueue wakes the root. Skip progress messages and stay available for corrections.
   For other endpoints verify shutdown and retire finished children before returning.
