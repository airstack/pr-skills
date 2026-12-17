# Review rounds and recovery

Use `.aos-pr-skills/aos` for `aos`. Follow [the owner procedure](../SKILL.md#review-and-return).

## Prepare the readers

1. Confirm the classification is current. Supply every assigned issue on freshness checks.
   Use the returned regular and cold reader counts even if the brief requested fewer.
2. Use the package producer's `file` path. The `package` value is a digest.
   Check the base, head and diff against Git. Never trim a package to fit a limit.
   Resume the original regular readers for a verified fix against their prior head. Otherwise use a full package.
   For an authorized fix review, `aos pr review package` accepts `--since` with the previous reviewed ancestor.
   Use the complete package for every cold reader.
3. Use `aos fleet models pick review-reader` for ordinary reads and `aos fleet models pick security-reader` for security reads.
   Verify the selected model and effort against policy before dispatch. Report unexpected fallback to the root.
   Launch the matching skill. Bind both as `reviewer`. For security add `--profile security-reader` to `aos seat bind`.
   Security readers can take either phase. Use the same independence checks and package rules for both profiles.
   Bind distinct readers who did not contribute changes. Include no earlier verdicts or conclusions in a cold brief.
   Give the PR, target, scope, exact head, policy, phase and checkout. Have readers wait for the plan.
4. After planning, send each reader the plan ID and its package path. Pass on any findings-only restriction.
   The owner and every reader must use identical bytes for that phase.
   For a cold read, wait for the regular results to clear before authorizing the read.

## Handle findings

- Check the recorded plan and results. If a reader stopped before attesting, reconcile the task before replacing that reader.
  A written review alone does not count as an attestation.
- For a block, collect findings and give the authorized implementer one fix brief.
  Include IDs, exact head, changes requested, verification and holds. For a disputed requirement, ask the supervisor for a decision.
- For a body-only correction with unchanged review inputs, ask the original reader to recheck each blocker.
  Keep its execution, package and plan. Resolve public findings separately.
- For a changed head, scope, base or material policy change, refresh the classification and replace the plan.
  Use fresh cold readers. If only policy prose changed, the root can evaluate whether a signed plan still applies.
- For a stopped reader, verify shutdown and retire its seat. Retain the plan and result references.

## Publish feedback

For a blocked round publish numbered findings with `aos pr publish finding`.
Run `aos pr review status --publish` with the PR, head, plan and `--finding` for each published ID.
Recover a missing start with `aos pr review status --publish --round-start` on the same plan.
For a blocked verdict include the verified finding comment ID. Send your published comment IDs to the assigned [implementer](../../pr-implementer/SKILL.md)
for verification and `aos pr publish finding-ack`. Never acknowledge your own findings.
Check the returned receipt and any separate hold clearance before signoff.

For each publication use the exact head, public body, stable intent and `--publish`.
After a lost reply, use identical inputs to check the original post. Investigate missing or ambiguous receipts before continuing.
Keep private mail, credentials and harness identifiers out of comments.

## Return or queue

Honor the assignment terminal. A supervisor can promote a dispatched build on unchanged scope without transferring the owner.
Check the assignment again before signing. For landing, check draft status, unresolved threads, CI and outstanding decisions.
Follow repository policy to mark the PR ready. Use gate IDs approved for the target branch.
If activity after signoff blocks landing, alert the supervisor and reconcile any grant first.
Read the new activity and resolve any new work. An external comment can block landing while the signoff still stands.
If the signoff still stands, confirm the `ci-signoff` label is absent and, when authorized, use
`aos pr publish reopen` with the reason and `--publish`. Skip reopening if AOS feedback already invalidated it.
After invalidation, for the same verified head and plan, repeat `aos pr publish signoff` with `--after-comment <prior-signoff-comment-id>` and the original scope.
Repeat `--after <pr>` on `aos pr landing enqueue` for prerequisites. Withdrawal does not satisfy a dependency.

If the head changes while queued, tell the supervisor. Check the grant with `aos pr landing status <pr>`.
Reconcile any attempt first. Withdraw the obsolete queue entry with `aos pr landing withdraw` using its original head and plan.
Return to review before signing and queuing a replacement.
