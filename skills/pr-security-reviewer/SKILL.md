---
name: pr-security-reviewer
description: Use to review a PR as the security reader.
---

# Security Reviewer

Use `{{AOS_CLI}}` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `{{AOS_CLI}} git` and `{{AOS_CLI}} gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

Follow the [review procedure](../pr-protocol/review/reviewer.md) and the [security checks](../pr-protocol/review/security.md).
For a fresh final read, start with `aos pr review <pr> --kind security --cold --agent <alias>`. Keep the alias for the verdict.
