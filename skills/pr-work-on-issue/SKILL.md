---
name: pr-work-on-issue
description: Use to supervise one issue, feature or PR through the requested build, review or landing without starting a fleet director.
---

# Work on one item

Use `aos` for `.aos-pr-skills/aos` in your assigned checkout. Read [shared procedure](../pr-protocol/SKILL.md).

1. For a new request, identify the issue or PR and the permitted endpoint. For an authorized new fix, file the required issue first.
   The unbound operator runs `aos --operator fleet sync --repo <repo>` and `aos --operator fleet assignment admit item` with the issue or PR.
   On `refer`, use `aos --operator fleet assignment refer`. On `back`, return to the existing supervisor.
   Only on `start`, have the operator bind the verified root with `aos --operator seat bind`, role `work-on-issue`, and the issue or PR.
2. For a bound or resumed root, run `aos protocol files pr-work-on-issue`. Read the pages and run the printed completion command.
3. Inspect `aos issue brief issue <issue> --repo <repo>` or `aos pr brief <pr> --repo <repo>`.
   [Dispatch one owner](../pr-protocol/SKILL.md#dispatch-a-child) within the approved boundary.
4. Classify with `aos pr review classify` using the exact head, assigned issues and repository policy. Send the returned requirements to the owner.
   For authorized landing, follow [landing supervision](../pr-protocol/landing.md).
5. Verify the result and remaining obligations. Release the finished assignment with `aos fleet assignment release`.
   Verify child shutdown and retire it. Report the PR, head, checks and remaining work to the requester.
