# Explicit exceptions for incomplete scoped review evidence

**Status:** Accepted

**Issues:** #366 (tracking).

**Tag:** v0.9.0

## Summary

Allow a repository to ask for a reason before AOS submits a merge when review
signoff cannot be established. GitHub continues to decide who may merge.
The existing [scoped work exception protocol](2026-12-17-scoped-work.md)
records the decision and leaves the evidence unchanged.

In the RC23 trial, the director saw uncertain review evidence on test-repo
PR #277 before it merged. Each of the three PRs in that trial had one signed
approval. The trial did not exercise multiple reviewers on a single PR or
establish whether the final review read was complete. Today, a partial read
sets signoff to false but only produces a warning on a direct merge. A
complete read showing an unmet requirement already needs an override.

## Configuration

A repository can opt in through the trusted shared `.aos/config/config.jsonc`
(or its configured installation directory).

```jsonc
{
  "review": {
    "requireSignoff": true,
    "require": { "regular": 2 }
  }
}
```

This example keeps the default rule adding one final cold security read for
the security label. The switch alone changes no reviewer counts, assignments,
carry rules or test policy.

- Default to false. Accept only JSON booleans. Reject null, strings and numbers
  in `aos config validate`. Keep `review` shared-only in the configuration
  catalog. Extend the existing `policy.settings` validator and its defaults.
- Use the same trusted policy snapshot and revision as the review summary.
  Expose the effective switch in the policy decision. No local file, process
  variable or proposed change on the PR can change it for this merge.
- If the trusted document is unavailable or invalid, retain the existing
  warning and built-in fallback. State explicitly that the opt-in could not be
  verified. Repositories needing a guarantee even when policy is unavailable
  must configure GitHub protections.

## Decision and recovery

Apply the following table to the existing direct `aos pr merge` decision.
Other concerns still apply independently.

| Review evidence | Default | Opted in |
|---|---|---|
| Complete, policy certain, signed off | Proceed | Proceed |
| Complete, open requirement or finding | Require override | Require override |
| Partial review or comment read | Warn | Require override |
| Valid policy, uncertain requirement evaluation, otherwise signed off | Warn | Require override |

Use the policy's existing uncertainty flag for incomplete paths, missing issue
labels and failed requirement hooks. Keep uncertainty distinct from known
openings. An unavailable test ruleset, missing transcript or unconfirmed
monitor alone never changes this review decision. A failed command that
cannot read the PR still follows its normal error path.

When deferring, return `submitted: false`, the reason, and a way to inspect
or finish the review. Direct the owner to `aos pr reviews <pr>` for incomplete
evidence. Keep known openings, findings and any valid next reviewer action
visible. Avoid suggesting a fresh reader solely because a read failed.
Offer the existing pinned merge command with `--override "<reason>"` wherever
the current exception protocol allows it. Include other concerns in the same
decision. Do not auto-submit an uncertain request or persist an override for
a later queue attempt.

A nonblank reason works on the first invocation or after deferral. Preserve
the requested repository, destination, method and full head. Repeat the
existing candidate checks. An override cannot approve a review, change a
revision, grant GitHub permissions, or bypass a GitHub refusal. Native
`aos gh` remains available with its normal passthrough behavior.

## Identity and observability

Preserve the existing distinction between declared reviewer aliases and native
GitHub approvals. A shared account may publish several signed AOS verdicts.
Distinct aliases alone cannot prove different people or fresh sessions.
Retain the existing checks for known contributors, prior involvement and
full review scope. Avoid requiring a transcript join to calculate signoff.

Record deferral, override and merge outcome separately on the PR trace.
Keep the reason and concerns in the private exception receipt. Warn if the receipt cannot be saved. Publish only
the existing generic exception marker after confirmed success. Never copy
the reason to public comments or telemetry events. Observing a PR or reading
its review history must not add a reviewer or participant. Report one revision
with its several readers, phases and verdicts. A native merge observed outside
the scoped workflow must never be inferred to be an explicit override.

## Alternatives and rollout

Making every partial read require a reason would change the default workflow
for repositories with intermittent API access. A hard refusal would push
authorized recovery outside the recorded exception path. One shared switch
preserves both the default and a visible recovery option.

Upgrade readers and writers before enabling the key. Older policy validators
reject unknown keys and fall back to built-ins. Remove the key before rolling
back. No data migration is needed. Document the setting, exception behavior
and rollback in the configuration guide, changelog and migration notes.

## Acceptance

1. Exercise omitted, true, false and malformed settings, local rejection,
   untrusted PR edits and missing or invalid trusted policy.
2. Start two parallel regular readers on one head under a shared account.
   Repeat one approval. Count it once. Keep the security opening until both
   regular readers approve and a fresh full cold reviewer signs off. Reject a
   prior regular reader and a known author for that cold opening. Check a
   finding, new head and required recheck before signoff returns.
3. Exercise the decision table with partial comments and partial native
   reviews separately, and simulate a failed requirement hook. Verify no
   merge write on deferral. Re-read complete evidence and recover normally.
   Verify a test ruleset plan limitation alone adds no review concern.
4. Cover first-call and repeated-command exceptions, blank reasons, changed
   head, GitHub refusal, uncertain submission and successful recovery. Check
   queue and automatic landing never inherit an exception.
5. Inspect trace and receipt output for a deferred merge followed by an
   override. Verify one private reason, the final outcome, a generic public
   marker only on success, distinct readers on one revision and an observer
   excluded from participation. Exercise a tagged install in the test repo
   before enabling the option in a consumer.
