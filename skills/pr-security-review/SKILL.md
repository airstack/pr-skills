---
name: pr-security-review
description: Use inside an assigned review to assess sensitive changes and report findings.
---

# Security Review

From the checkout root, use `.aos-pr-skills/aos` wherever these instructions say `aos`.

Check the authorization boundary, inputs, state changes, failure paths and privacy impact.
Verify the repository's security policy and reader restrictions before starting.
Limit the read to the approved scope. Use the repository's private reporting channel for sensitive details.
For each finding give a stable ID, affected boundary, impact, evidence and a verification step.
Separate confirmed findings from unresolved questions. Record what you checked and what remains unexamined.
When reviewing a correction, compare against the previous finding IDs and explain any change in severity.
Keep findings tied to the inspected head. Report evidence and uncertainty without making edits.
Use the [reviewer procedure](../pr-reviewer/SKILL.md) for the assigned reader's attestation.
