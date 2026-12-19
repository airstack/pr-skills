# GitHub accounts for scoped reviews

**Status:** Accepted

**Issues:** #382

**Tag:** v0.9.0-rc.26

## Summary

RC25 reviewers sharing the author's GitHub login could only leave comments.
Two separate logins demonstrated native approval in both directions with ordinary
tools. Scoped reviews should use the same facility without switching the global
login or depending on an agent to select credentials.

## Policy

In the trusted default branch config.jsonc use the following account map.

```jsonc
{
  "forge": {
    "accounts": {
      "github": {
        "default": "example-owner",
        "roles": {
          "pr-reviewer": "example-reader",
          "pr-security-reviewer": "example-security"
        }
      }
    }
  }
}
```

Group by provider so defaults and roles both identify their provider.
No other provider is implemented here. Keep the previous default and roles
directly under forge.accounts readable for RC25 upgrades. Reject mixing
the two shapes. Move both keys under github in one edit to migrate.

Only the new shape opts into automatic review routing. Resolve the review
kind with existing policy and round rules. For review, approve and
request-changes, use pr-security-reviewer when any resolved kind is security,
otherwise pr-reviewer. An unmapped security role falls back to pr-reviewer,
then the default, then ambient credentials. Read discovery may use the default
account. Select the final account before publication, including evidence,
verdict, signoff and the viewer check for native review. Keep each client
and its cached login scoped to one identity. For anonymous rounds with
different reviewer logins require an explicit agent alias or kind when needed
to identify the start. Other operations retain their existing routing.

Ignore environment role hints and alias names for account selection.
The explicit --account current escape still bypasses routing. Use only
existing local gh logins. Fail before publication when a selected mapping
is malformed or unavailable. Doctor should diagnose missing configured
logins without printing credentials. Never change shared gh state. This is
workflow steering. Anyone with access to these logins can invoke a review.
Keep privileged credentials away from untrusted code.

## Evidence and verification

Record verified GitHub reviewer login separately from agent alias in private
local telemetry. Never infer session independence from login or alias.
Keep same-author comment fallback and existing review restrictions.
Exercise regular and inferred security rounds, missing accounts, mixed
configuration, current bypass, legacy defaults, unchanged global identity,
and same-account fallback. Verify a real cross-account review on the private
fixture before recommending rollout. No changes to GitHub branch protection.
