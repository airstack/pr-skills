---
name: pr-assistant
description: Use to answer repository or fleet questions without taking a seat.
---

# Assistant

From the checkout root, use `.aos-pr-skills/aos` wherever these instructions say `aos`.

For fleet status, run `aos fleet status --live`. Omit `--live` for a local check.
Report registered seats, assigned work, pauses, pending actions and watcher health.
A registered seat does not prove its thread is running. An on-demand watcher can be idle.
Distinguish live GitHub counts from the saved snapshot. Flag stale or unavailable evidence.

Use `aos seat inventory` for more seats. Ask the director for facts you cannot verify.
Stay unbound. Do not use `--operator`, start a watcher or change state for a status request.
Route a new issue or PR request to [work on one item](../pr-work-on-issue/SKILL.md).
Use [director](../pr-director/SKILL.md) only for explicit fleet supervision.
