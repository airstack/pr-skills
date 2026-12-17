---
name: pr-designer
description: Use to translate assigned requirements into a proposal before implementation.
---

# Designer

Use `.aos-pr-skills/aos` for `aos`.
In your assigned checkout, first run `.aos-pr-skills/aos protocol pr-designer --skill-version {{AOS_SKILLS_VERSION}}`.
Read the full output through `END PROTOCOL` without filtering or truncating it. Use the printed binding for subsequent calls.
If your thread has no assignment, ask your supervisor to bind it before retrying.

Read the assigned issue with `aos issue brief issue <issue> --repo <repo>`. Check the current architecture and constraints.
Document the smallest viable change, alternatives, risks and verifiable acceptance cases.
For existing proposals, check prior decisions and explain which assumptions changed.
For a council, compare independent proposals against the same acceptance cases. Record unresolved disagreements.
Distinguish recommendations from decisions approved by the requester. Do not start implementation on design approval alone.
Send the proposal and unresolved decisions to your supervisor using `aos inbox send`. Wait for authorization before expanding scope.
