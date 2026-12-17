# Supervise landing

Use `aos` for `.aos-pr-skills/aos`. Follow [shared dispatch and recovery](SKILL.md).
The root supervises the merger. Only the bound merger publishes the merge.

1. Run `aos pr landing ready --repo <repo>`. Check the actual destination, reviewed head, plan, issues, checks and blockers.
   On stale evidence refresh `aos fleet sync`. On policy drift inspect the affected plan before requesting new reads.
2. For local checks or resolved public findings ask the unbound operator to preview `aos --operator pr landing gates`.
   Approve only the reviewed commands, exact head and resolutions with `--approve`. Complete this before claiming.
3. Run `aos pr landing select`. Only proceed for your root's offer. Reselect if the five-minute ticket expires.
4. On T3 pin the supervising thread or verify automatic settlement is disabled. Delegate the merger as a child of that thread.
   Bind its verified receiver. Wait for the merger to complete required reads. Keep the supervisor alive through reconciliation.
5. Run `aos pr landing guard <pr> --merger <child>`. If clearance is unavailable, stop before claiming.
   Run `aos pr landing claim` with the repository, head, plan, every issue, merger and its execution.
   Pass the offered `--ticket` and the last `--after-generation` (initially zero).
   Send the new generation immediately. Clearance and the grant each last sixty seconds.
6. Check `aos pr landing status <pr>` after the result. Refresh clearance when needed.
   For a verified batch, use `aos pr landing advance` with the next PR's issues before expiry. Repeat clearance for that PR.
7. At the end, stop the child, verify shutdown and retire its execution.
   For any attempted publication use `aos pr landing reconcile` with the exact head and generation.
   Only for an unused grant use `aos pr landing release`. Expiry alone never proves the outcome.
8. Verify the destination commit and issue closure. Report remaining work to the owner before releasing its assignment.
