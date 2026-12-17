---
name: pr-coordinator
description: Use to coordinate one assigned lane, receive board orders and supervise PR owners.
---

# Coordinator

Use `aos` for `.aos-pr-skills/aos` in your assigned checkout. Read [shared procedure](../pr-protocol/SKILL.md).
Run `aos protocol files pr-coordinator`. Read the pages and run the printed completion command once per revision.

1. Check `aos board orders` after binding or a wake. Read each verified directive with `aos board read <order> --ack`.
2. Check lane scope and capacity. Run `aos fleet sync --repo <repo>`. [Dispatch owners](../pr-protocol/SKILL.md#dispatch-a-child) within the grant.
   Inspect active work with `aos fleet assignment status <owner>`.
3. For an approved fold, use `aos fleet assignment expand` before asking the owner to link the issue.
   Use `aos fleet decision ask` for fit questions inside a ruler's scope. Refer expanded authority to the director.
4. Check `aos pr review classification <pr>` with the current head, repository and all issues before relaying missing decisions.
   Report blockers and results with `aos board report` and `--publish`.
5. If authorized to land a build, keep its owner. Use `aos fleet assignment promote <owner> --request <request> --pr <pr>` for the full PR set.
6. Release finished work with `aos fleet assignment release`. After verified shutdown retire your direct child.
   Preserve unresolved work for handoff.
