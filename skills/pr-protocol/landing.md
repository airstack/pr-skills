# Supervise landing

Use `.aos-pr-skills/aos` for `aos`. Follow [shared dispatch and recovery](protocol.md).
The root supervises the merger. Only the bound merger publishes the merge.

1. Run `aos pr landing ready --repo <repo>`. Check the actual destination, reviewed head, plan, issues, checks and blockers.
   On stale evidence refresh `aos fleet sync`. On policy drift inspect the affected plan before requesting new reads.
   Use the returned CI proof. If blocked, follow the diagnostic once and report unresolved policy or access issues.
2. Only for local checks or resolved public findings ask the unbound operator to preview `aos --operator pr landing gates`.
   Have the operator approve only the reviewed commands, exact head and resolutions with `--approve`. Complete this before claiming.
3. Run `aos pr landing select`. Only proceed for your root's offer. Reselect if the five-minute ticket expires.
4. On T3 pin the supervising thread or verify automatic settlement is disabled. Delegate the merger as a child of that thread.
   Bind its verified receiver. Wait for the merger to finish startup and confirm readiness **before guard or claim**.
   Prepare the claim arguments while it starts. Keep the supervisor alive through reconciliation.
5. Run `aos pr landing guard <pr> --merger <child>`. If clearance is unavailable, stop before claiming.
   Run `aos pr landing claim` with the repository, head, plan, every issue, merger and its execution.
   Pass the offered `--ticket` and the fleet-wide `--after-generation` from `landing ready`, even for a new PR.
   Send the new generation immediately on the verified direct route. Do not wait for an inbox batch. Clearance and the grant each last sixty seconds.
6. Check `aos pr landing status <pr>` after the result. Refresh clearance when needed.
   To advance a batch claimed with `--limit`, verify the prior receipt and the next PR's eligibility.
   Run `aos pr landing advance` before expiry with the previous grant and the next PR's issues, head and plan.
   Repeat clearance for the next PR. Send its new generation only after both steps succeed.
7. At the end, stop the child, verify shutdown and retire its execution.
   Check the [merger recovery procedure](../pr-merger/references/recovery.md) on interruption or uncertain results.
   For any attempted publication use `aos pr landing reconcile` with the exact head and generation.
   If the PR is open after a lost response, wait for expiry and verify the destination again before reconciliation.
   Only for an unused grant use `aos pr landing release`. Expiry alone never proves the outcome.
8. Verify the destination commit and issue closure. Report remaining work to the owner before releasing its assignment.
