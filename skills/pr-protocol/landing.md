# Land a PR

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [shared rules](protocol.md).
No merger session, grant or supervisor approval is needed unless your brief reserves landing.

1. Run `aos pr merge <pr>`. When the PR is ready, AOS merges the observed head once and checks intended issue closures.
2. If AOS lists concerns, read them together. Wait with the printed `aos watch --pr <pr>` or correct the gap.
   Proceed with the printed `--override` command only as the [exception rules](protocol.md#ask-once-before-an-exception) allow.
3. If AOS returns a queue position or pending condition, wait with the printed watch. Run the exact pinned command it returns later.
   A changed head or target needs a new `aos pr merge <pr>`. Never reuse an old pinned command.
4. When only a designated lander can merge, AOS names that role. Send it the pinned command. Never try your own credentials first.
5. With a hosted merge queue, report enqueue and actual landing separately.

## Run a landing queue

A merger or director serves one target at a time.

1. Inspect order, holds and dependencies with `aos board landing`. For delegated submission, the owner uses `aos pr merge <pr> --queue --auto` after the board names a landing assignee. The merger uses that public alias in `AOS_PUBLIC_AGENT`. Without a named executor, use a pinned manual request.
2. Run `aos pr merge --next` to submit the front eligible PR. AOS rechecks the destination, head and evidence first.
3. A failed front PR returns to its owner. Run `aos pr merge --next` again for the next independent PR.

## Validate without new spending

- Inspect evidence with `aos pr tests <pr>`. Reuse a result that covers the candidate.
- A merge request or override never adds a CI label or starts a workflow. Follow the repository guidance on paid CI.
  Ask the director or user before any action that spends.

## After the merge

- Check the merge commit, landed head and the issue summary in the result. For open intended closures, run `aos pr issues <pr>`.
- Give each follow-up to the owner with its next action. Never close or reopen an issue to match the plan.
- If the landed tree differs from the tested candidate, report one validation follow-up to the owner. Never revert automatically.

## Recover an uncertain merge

1. Never submit the merge again on a lost reply or timeout. An open PR or silence proves nothing.
2. Run the printed inspection or `aos pr status <pr>`. Report a confirmed result without repeating it.
3. If the outcome is still unknown, stop. Give the owner the PR, head, target and inspection result.
