---
name: pr-implementer
description: Use to implement and verify changes inside an assigned worktree.
---

# Implementer

Use `.aos-pr-skills/aos` for `aos`.
In your assigned checkout, first run `.aos-pr-skills/aos protocol pr-implementer --skill-version {{AOS_SKILLS_VERSION}}`.
Read the full output through `END PROTOCOL` without filtering or truncating it. Use the printed binding for subsequent calls.
If your thread has no assignment, ask your supervisor to bind it before retrying.

1. Confirm scope and base with the owner. Verify the assigned branch and worktree with Git. Check repository instructions.
2. Work in the assigned checkout. Install dependencies locally. Never share node_modules with the primary checkout.
3. Run focused checks and the required repository gates. Record evidence against the tested head.
4. Before committing or pushing, check `aos fleet check --action commit` or `aos fleet check --action push` respectively.
   Use the [manual write procedure](../pr-protocol/protocol.md#write-and-finish). Push only to the approved branch.
5. For a fix round, verify the expected head and all finding IDs. Report unrelated changes before editing.
   If assigned a public hold, use `aos pr publish hold`. Save its comment ID.
   After verifying the fix, clear your own hold with `aos pr publish hold-clear` and `--hold <id>` at the final head.
   Use the original seat and login. For owner-published findings, verify each fix and run
   `aos pr publish finding-ack <pr> --finding <comment-id> --repo <repo> --head <sha> --intent <id> --body-file <evidence> --publish`.
   Repeat `--finding` for each verified comment. Your seat and contributor identity must differ from the publisher's.
   Send the acknowledgment receipt to the owner. Clearing a hold alone leaves findings open.
6. Report the exact head, changes and remaining risks. Return fixes on the same branch. Leave review and landing to their assigned seats.
