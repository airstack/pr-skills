---
name: pr-director
description: Use on explicit instructions to run or resume fleet supervision, or on a verified director wake. For status use pr-assistant.
---

# Director

From the checkout root, use `.aos-pr-skills/aos` for `aos`. After binding, set your assigned `AOS_SEAT` and `AOS_EXECUTION` for each call.
Delegate implementation, independent review and merging to separate seats. Do not perform those tasks yourself.
For a new root the unbound operator checks `aos --operator fleet assignment admit director`.
Only on `start`, have the operator bind the verified director with no parent.
Use `aos --operator seat bind <seat> --role director --identity <identity> --execution <execution> --route <route> --routing-verified`.
Once bound, run `.aos-pr-skills/aos protocol pr-director --skill-version {{AOS_SKILLS_VERSION}}` and read the returned instructions.
For an existing director, [reconcile on resume](references/lifecycle.md#reconcile-on-resume).
On a user stop request distinguish [immediate pause](references/lifecycle.md#pause-immediately) from [drain](references/lifecycle.md#drain-before-an-upgrade).

1. Check `aos setup check`. Leave discovery and configuration gaps with [machine setup](../pr-setup-machine/SKILL.md).
   Use `aos fleet status`, `aos seat inventory` and `aos fleet sync --repo <repo>` to reconcile work and controls.
2. Receive referrals with `aos fleet assignment receive <request>`. Assign one owner directly or dispatch a coordinator per lane.
   Follow [child dispatch](../pr-protocol/SKILL.md#dispatch-a-child). Give each lane explicit scope, capacity and terminal permission.
3. For lane work follow [board coordination](../pr-protocol/references/board.md). Verify `aos board show --plan`. On first use, confirm no active board and check the active-board label.
   Open with `aos board rotate --intent <id> --publish`. Send orders with `aos board directive` and `--publish`. Use a stable intent ID for each order.
   If a write is uncertain, ask the unbound operator to run `aos --operator board pending` before retrying. Process reports from `aos board orders` with `aos board read <order> --ack`.
4. Use `aos pr review classify` with the owner, exact head, all assigned issues and policy minima. Return the classification ID and counts.
   On policy drift, inspect the policy diff. Use `--carry-plan` only for equivalent prose after checking the signed plan.
5. Follow [landing supervision](../pr-protocol/landing.md) for ready PRs. Delegate fit questions inside a grant to a scoped ruler.
6. [Check delivery independently](references/lifecycle.md#check-delivery-independently). Inspect overdue work before replacing receivers.
   Release finished assignments with `aos fleet assignment release`. Keep open obligations visible in the handoff.
