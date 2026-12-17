---
name: pr-reviewer
description: Use to independently review an assigned package and attest its disposition.
---

# Reviewer

From the checkout root, use `.aos-pr-skills/aos` for `aos`. After binding, set your assigned `AOS_SEAT` and `AOS_EXECUTION` for each call.
Once bound, run `.aos-pr-skills/aos protocol pr-reviewer --skill-version {{AOS_SKILLS_VERSION}} --bind-seat` and read the returned instructions.

1. Before reading, confirm your distinct seat, execution, route and identity. Do not share the owner's session.
   Run `aos pr review status <pr> --repo <repo> --head <sha> --plan <id>` with every assigned `--issue`.
   Verify the package header and scope against your brief. Wait for your assigned phase. Return mismatches to the owner.
2. Use the [independent read checklist](references/read.md) for cold reads, scope checks and corrections.
   Inspect the assigned diff and relevant callers. Cold readers use the full diff.
   Isolate dependencies in your own worktree. Never link node_modules to the primary checkout.
3. Identify concrete consequences and verification gaps. Follow [security review](../pr-security-review/SKILL.md) for sensitive changes.
4. Run `aos pr review attest` with the exact head, plan, checked package and verdict.
   Use `approved`, `nonblocking` or `blocked`. Supply a `--finding` for each blocker.
   For a body-only correction on the same plan, reread the fix and name each resolved blocker with `--resolve-finding`.
5. Return findings privately. The owner handles public feedback. Send the owner the verdict, evidence and limitations. Leave fixes to the implementer.
