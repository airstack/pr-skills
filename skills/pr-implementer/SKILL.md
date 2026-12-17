---
name: pr-implementer
description: Use to implement and verify changes inside an assigned worktree.
---

# Implementer

Use `aos` for `.aos-pr-skills/aos` in your assigned checkout. Read [shared procedure](../pr-protocol/SKILL.md).
Run `aos protocol files pr-implementer`. Read the pages and run the printed completion command once per revision.

1. Confirm scope and base with the owner. Verify the assigned branch and worktree with Git. Check repository instructions.
2. Work in the assigned checkout. Install dependencies locally. Never share node_modules with the primary checkout.
3. Run focused checks and the required repository gates. Record evidence against the tested head.
4. Before committing or pushing, check `aos fleet check --action commit` or `aos fleet check --action push` respectively.
   Use the [manual write procedure](../pr-protocol/SKILL.md#write-and-finish). Push only to the approved branch.
5. Report the exact head, changes and remaining risks. Return fixes on the same branch. Leave review and landing to their assigned seats.
