---
name: pr-coordinator
description: Use to supervise an authorized standalone queue or coordinate one assigned lane, receive board orders and supervise PR owners.
---

# Coordinator

Use `.aos-pr-skills/aos` for `aos`.
Delegate implementation, independent review and merging to separate seats. Do not perform those tasks yourself.
For a standalone queue, follow [queue startup](references/queue.md) instead of the lane procedure.

## Assigned lane

In your assigned checkout, first run `.aos-pr-skills/aos protocol pr-coordinator --skill-version {{AOS_SKILLS_VERSION}}`.
Read the full output through `END PROTOCOL` without filtering or truncating it. Use the printed binding for subsequent calls.
If your thread has no assignment, ask your supervisor to bind it before retrying.

1. Follow [board coordination](../pr-protocol/board.md). Check `aos board orders` after binding or a wake. Read each verified directive with `aos board read <order> --ack`.
2. Check lane scope and capacity. Run `aos fleet sync --repo <repo>`. [Dispatch owners](../pr-protocol/protocol.md#dispatch-a-child) within the grant.
   Inspect active work with `aos fleet assignment status <owner>`.
3. For an approved fold, use `aos fleet assignment expand` before asking the owner to link the issue.
   Use `aos fleet decision ask` for fit questions inside a ruler's scope. Refer expanded authority to the director.
4. Check `aos pr review classification <pr>` with the current head, repository and all issues before relaying missing decisions.
   Report blockers and results once using the [board report procedure](../pr-protocol/board.md#give-and-receive-orders). Keep routine dispatch progress in status.
   Use private mail only for details that cannot go on the board or an urgent intervention.
5. If authorized to land a build, keep its owner. Use `aos fleet assignment promote <owner> --request <request> --pr <pr>` for the full PR set.
6. Release finished work with `aos fleet assignment release`. After verified shutdown retire your direct child.
   Preserve unresolved work for handoff. On a stand-down order follow the [lane drain steps](../pr-director/references/lifecycle.md#drain-before-an-upgrade).
   Send the final lane report before stopping. The director controls fleet pause and board closure.
