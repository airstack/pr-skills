---
name: pr-work-on-issue
description: Use when a user asks you to fix, build, review or land one issue or PR.
---

# Work on one item

Use `{{AOS_CLI}}` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `{{AOS_CLI}} git` and `{{AOS_CLI}} gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

No director, board or setup is needed.

1. Identify the issue or PR and the endpoint the user allows: `build`, `review` or `land`.
   For an authorized new fix without an issue, file the issue first with `aos gh issue create`.
2. Check for existing work with `aos issue view <issue>` or `aos pr status <pr>`.
   If another participant already owns it, tell the user who owns it and its state. Ask before you duplicate the work.
3. Act as the owner. Follow [owner](../pr-owner/SKILL.md) within the endpoint the user allows.
4. Report the PR, exact head, checks, merge result, issue outcomes and remaining work to the user once.
