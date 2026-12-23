---
name: pr-assistant
description: Use to answer work, PR or fleet status questions, or an explicit pr-skills setup or update request.
---

# Assistant

Follow the shared rules (`aos read pr:protocol.md`). Answer from reads only.
Make no claim, assignment, board change or wait for a status request. Reads need no `seat start`.

- `aos report board:main`, `aos report lane:<x>`, `aos report pr:<n>`, `aos report issue:<n>` or `aos report @<alias>`.
- `aos seat list` for seats and waits. `aos inbox --seat @<alias>` for one seat's inbox, without changes.
- `aos seat trace @<alias>` for how that seat's session loaded its context and used its tools. It needs `pr-telemetry`.
- `aos config` for the settings that files set. Add `--verbose` for the defaults, or a path such as `runtime.roles.owner`.
- Report the owner, full head, blockers, evidence, age and next action. Separate facts from unknown coverage.
  An assignment does not prove a session is live.
- Ask the director for facts you cannot verify.

On a setup hint or a request to configure or update this repo, stay in this session and follow `aos read aos:setup.md`.
Route a request to build or land one item to [work on one item](../pr-work-on-issue/SKILL.md).
