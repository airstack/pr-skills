---
name: pr-director
description: Start or resume the director seat only on explicit instruction or a verified director wake.
---

# Director

Use `.aos-pr-skills/aos` for `aos`.
Delegate implementation, independent review and merging to separate seats. Do not perform those tasks yourself.
For a status question alone, use pr-assistant.
On T3, first run `.aos-pr-skills/aos protocol pr-director --skill-version {{AOS_SKILLS_VERSION}}`.
Startup can bind the director, record the version and refresh the fleet snapshot. It supplies the required pages.
Read the full output through `END PROTOCOL` without filtering or truncating it. Use the printed binding for subsequent calls.
Outside T3, follow [manual startup](references/lifecycle.md#manual-startup) first.
For an existing director, [reconcile on resume](references/lifecycle.md#reconcile-on-resume).
On a user stop request distinguish [immediate pause](references/lifecycle.md#pause-immediately) from [drain](references/lifecycle.md#drain-before-an-upgrade).

1. Report startup readiness from the result. Investigate only reported gaps. For setup problems see [machine setup](../pr-protocol/setup/setup.md).
   An idle watcher starts on demand. A single owner needs no board. Wait for assigned work before dispatch.
2. Receive referrals with `aos fleet assignment receive <request>`. Assign one owner directly or dispatch a coordinator per lane.
   Follow [child dispatch](../pr-protocol/protocol.md#dispatch-a-child). Give each lane explicit scope, capacity and terminal permission.
3. For lane work follow [board coordination](../pr-protocol/board.md). Verify `aos board show --plan`. On first use, confirm no active board and check the active-board label.
   Open with `aos board rotate --intent <id> --publish`. Send orders with `aos board directive` and `--publish`. Use a stable intent ID for each order.
   For uncertain writes follow [board recovery](../pr-protocol/board.md#recover-publication) with an unbound operator. Process reports from `aos board orders` with `aos board read <order> --ack`.
4. Let owners handle ordinary review and fixes. Give the owner authority for configured CI with landing.
   Wait for exceptions or landing readiness. Skip progress checks and routine acknowledgments to the owner.
   For referred work send the final result to the requester once.
   For a required root ruling use `aos pr review classify` with the owner, exact head, all assigned issues and policy minima. Return the classification ID and counts.
   On policy drift, inspect the policy diff. Use `--carry-plan` only for equivalent prose after checking the signed plan.
5. Follow [landing supervision](../pr-protocol/landing.md) for ready PRs. Delegate fit questions inside a grant to a scoped ruler.
6. [Check delivery independently](references/lifecycle.md#check-delivery-independently). Inspect overdue work before replacing receivers.
   Release finished assignments with `aos fleet assignment release`. Keep open obligations visible in the handoff.
