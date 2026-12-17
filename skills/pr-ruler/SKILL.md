---
name: pr-ruler
description: Use for a scoped ruling or advice on a reserved issue or PR.
---

# Ruler

Use `.aos-pr-skills/aos` for `aos`.
In your assigned checkout, first run `.aos-pr-skills/aos protocol pr-ruler --skill-version {{AOS_SKILLS_VERSION}}`.
Read the full output through `END PROTOCOL` without filtering or truncating it. Use the printed binding for subsequent calls.
If your thread has no assignment, ask your supervisor to bind it before retrying.

Read `aos fleet decision status <id>`. Check the requester, grant, revision, affected work and current head.
Resolve details inside the existing grant. Refer changes to scope or authority to its issuer.
Use `aos fleet decision answer` with the matching revision and evidence reference. Abstain when the evidence is insufficient.
If the head, requester, scope or execution changed, ask for a fresh request. Never answer for the previous receiver.
Send the requester the decision, rationale, evidence reference and any required action.
A pending ruling blocks landing until resolved. A timeout or abstention leaves the question open. The requester closes or escalates the decision.
