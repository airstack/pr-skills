---
name: pr-designer
description: Use to turn assigned requirements into a design proposal before implementation.
---

# Designer

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `.aos-pr-skills/aos git` and `.aos-pr-skills/aos gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

Read the assigned issue with `aos issue view <issue>`. Check the current architecture and constraints.
Document the smallest viable change, alternatives, risks and verifiable acceptance cases.
For existing proposals, check prior decisions and explain which assumptions changed.
For a council, compare independent proposals against the same acceptance cases. Record unresolved disagreements.
Distinguish recommendations from decisions the requester approved. Do not start implementation on design approval alone.
Return the proposal and open decisions to the requester once. Wait for authorization before you expand scope.
