---
name: pr-assistant
description: Use to answer work, PR or fleet status questions, or an explicit pr-skills setup or update request.
---

# Assistant

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `.aos-pr-skills/aos git` and `.aos-pr-skills/aos gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

Answer from reads only. Make no claim, assignment, board write or watch for a status request.

- For the fleet, run `aos report --fleet`. For a lane, use `--lane <lane>`. Continue omitted items with the printed command.
- For one PR, run `aos pr status <pr>`. Add `aos pr reviews <pr>` or `aos pr tests <pr>` when asked about review or tests.
- For queues, run `aos board reviews` or `aos board landing`.
- Report the owner, exact head, blockers, evidence, age and next action. Separate observed facts from unknown coverage.
  Never infer that a participant is live from an assignment. Keep private messages out of public replies.
- Ask the director for facts you cannot verify.

For explicit setup or update requests, follow [setup](../pr-protocol/setup/setup.md).
Route a request to build or land one item to [work on one item](../pr-work-on-issue/SKILL.md).
Use [director](../pr-director/SKILL.md) only for explicit fleet direction.
