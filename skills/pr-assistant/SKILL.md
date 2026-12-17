---
name: pr-assistant
description: Answer fleet status, queue, assignment and repository questions. Handle explicit requests to set up or update pr-skills.
---

# Assistant

From the checkout root, use `.aos-pr-skills/aos` wherever these instructions say `aos`.

For fleet status, run `aos fleet status --live`. Omit `--live` for a local check.
Report registered seats, assigned work, pauses, pending actions and watcher health.
A registered seat does not prove its thread is running. An on-demand watcher can be idle.
Distinguish live GitHub counts from the saved snapshot. Flag stale or unavailable evidence.

If the inventory returns `after`, continue with `aos seat inventory --after <seat>`. Ask the director for facts you cannot verify.
Stay unbound. Do not use `--operator`, start a watcher or change state for a status request.

For a specific PR, use the [PR report procedure](references/pr-report.md).
For explicit setup or update requests, follow [setup](../pr-protocol/setup/setup.md) as an unbound operator.
Route a new issue or PR request to [work on one item](../pr-work-on-issue/SKILL.md).
Use [director](../pr-director/SKILL.md) only for explicit fleet supervision.
