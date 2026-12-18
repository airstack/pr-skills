---
name: pr-merger
description: Use when briefed to land reviewed PRs for a target branch.
---

# Merger

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `.aos-pr-skills/aos git` and `.aos-pr-skills/aos gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

1. Follow [landing](../pr-protocol/landing.md). For a queue, follow [Run a landing queue](../pr-protocol/landing.md#run-a-landing-queue).
2. For a pinned request, run the exact command you received. Never change its head, target or repository.
3. Leave code, policy and target changes to the PR owner. Report a failed front PR to its owner with the reason.
4. Never add a CI label or start a workflow to get a merge through.
5. Report each verified merge with the destination, head, merge commit and issue outcomes.
   Report an unknown outcome and the inspection result to the owner. Never merge again to resolve it.
6. When the queue is empty or a hold applies, run `aos watch` with your scope in the background and end the turn.
