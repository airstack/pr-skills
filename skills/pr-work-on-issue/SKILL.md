---
name: pr-work-on-issue
description: Use to supervise one issue, feature or PR through the requested build, review or landing without starting a fleet director.
---

# Work on one item

Use `.aos-pr-skills/aos` for `aos`.

1. For a new request, identify the issue or PR and the permitted endpoint. For an authorized new fix, file the required issue first.
   The unbound operator runs `aos --operator fleet sync --repo <repo>` and `aos --operator fleet assignment admit item` with the issue or PR.
   On `refer`, use `aos --operator fleet assignment refer`. On `back`, return to the existing supervisor.
   After referral, give the active supervisor the requested endpoint and a return route once. End the turn.
   The supervisor owns completion. Do not poll its thread, PR or checks.
   Only on `start`, have the operator bind the verified root with `aos --operator seat bind`, role `work-on-issue`, and the issue or PR.
2. For a bound or resumed root, run `.aos-pr-skills/aos protocol pr-work-on-issue --skill-version {{AOS_SKILLS_VERSION}}`.
   Read through `END PROTOCOL` without filtering. Use the printed binding.
3. Inspect `aos issue brief issue <issue> --repo <repo>` or `aos pr brief <pr> --repo <repo>`.
   [Dispatch one owner](../pr-protocol/protocol.md#dispatch-a-child) within the approved boundary.
4. For a scope change, check the reservation before dispatching more work. Never replace the owner to change terminal permission.
   To authorize landing for a dispatched build, use `aos fleet assignment promote <owner> --request <id> --pr <pr>`.
   Repeat `--pr` for every assigned PR. A review-only assignment cannot be promoted.
5. Classify with `aos pr review classify` using the exact head, assigned issues and repository policy. Send the returned requirements to the owner.
   For authorized landing, follow [landing supervision](../pr-protocol/landing.md).
6. Verify the result and remaining obligations. Release the finished assignment with `aos fleet assignment release`.
   Verify child shutdown and retire it. Report the PR, head, checks and remaining work to the requester.
