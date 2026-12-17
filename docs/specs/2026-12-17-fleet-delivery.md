# Actionable fleet delivery and visible review evidence

**Status:** Accepted

**Issues:** #319

**Tag:** v0.9.0-rc.8

## Summary

In the RC7 trial a single inbox write woke the director twice. Several T3 turns
ran after the mail had been handled. A one-line test repair repeated supervision
and review. The public PR showed neither review starts nor a signed verdict.
The owner and landing supervisor disagreed about manual CI.

A routine director dispatches, handles any required landing decision and verifies
completion. Aim for two or three substantive turns per simple PR. Measure turns,
elapsed time, commands and duplicate wakes separately from genuine exceptions.
Keep the granular CLI available for recovery. This changes notification and escalation in
[fleet supervision](2026-12-15-fleet-supervision.md) and CI evidence in [merger](0.9-cli/merger.md).
It supersedes the [seat identity](2026-12-13-seat-identity.md) exclusion of
model information from action tags and the signature default. New public PR
comments default to role, model, effort and short seat, with optional runtime.
A cold read means an independent full read by a fresh reviewer.

## One delivery path

An inbox write commits the receipt and wake together. An idle seat runs one
background `aos watch` and ends its turn. Never pair normal mail with a T3
reminder, foreground sleep or supervisor polling. Direct T3 communication remains
available for initial binding, explicit intervention and confirmed delivery loss.
A wake grants no authority. No additional daemon or transcript capture.

```mermaid
flowchart LR
  Sender --> Inbox[Receipt and wake in one commit]
  Inbox --> Pending[Pending work by receiver]
  Domains --> Pending
  Pending --> Check[Recheck eligibility and deadlines]
  Check --> Batch[One bounded batch]
  Batch --> Receiver
  Receiver -->|ack exact work| Pending
  Check -->|confirmed delivery failure| Supervisor
```

- Direct messages default to normal. Urgent flushes immediately. Normal waits
  ten seconds and low waits at most five minutes. Silent system observations
  never start a timer. Receipt confirmations are silent unless requested.
  Controls and time-sensitive grants bypass batching. Send routine progress
  to status, actionable results to their owner and exceptions to supervisors.
- Use the earliest outstanding deadline. Further arrivals cannot extend it.
  An eligible wake releases the whole eligible backlog subject to output bounds.
  Zero timeout checks immediately. Never delay an expired wait for a batch.
- Recheck current recipient, binding, pause, hold, cancellation, replacement
  and acknowledgment before returning work. Clear matching unread wakes with
  the receipt. Reading a preview never acknowledges it. Separate delivery
  acknowledgment from resolving work. Stale tokens cannot clear newer work.
- Detect unavailable sources separately. Retry transient transport failures
  within budget. On timeout or failure name the source, return concrete
  inspection and opt-out commands and leave pending work intact. For an
  unresponsive recipient escalate once per outstanding incident after the
  grace period through existing supervision. Suppress duplicates until recovery.
  Do not assume a T3 queue API or automatically steer a busy human thread.
  If the service is down, use the independent supervisor check. A settled
  receiver needs verified recovery, never silent replacement.

## Configuration and display

In primary config/config.json, with per-field overrides in config.local.json:

```json
{"watch":{"unified":true,"timeout":1800,"fallback":true,"fallbackAfter":120,
          "batch":{"normal":10,"low":300}}}
```

Seconds, nonnegative integer batch windows, positive timeout and grace in
configuration. Keep RC7 enablement and timeout when absent, including legacy
env fallback. Precedence is invocation, execution opt-out, local, shared,
legacy, defaults. Flags are `--unified/--no-unified`, `--timeout`, `--batch`,
`--low-batch`, `--fallback/--no-fallback`, `--fallback-after`. Never change
other waits. Fallback controls delivery assistance, never safety alarms.

Use the same inbox ordering and preview logic for watch and list. Assign an
immutable fleet sequence at commit, including a deterministic tie break.
Sort by urgency then oldest first, show sequence and time, support chronological
and priority filters. Show totals, urgent count and omitted count first. Bound
bytes and items, reserve room for navigation and an end marker. Prefer urgent
over everything else, then make room for aged low mail. A deadline never
relabels a message. Keep full bodies behind the authorized read command.

Freeze the page boundary at the first read. Bind opaque continuation to receiver,
epoch, filters and ordering. Surface new urgent arrivals above later pages
without advancing past older work. Never expose another seat's data through a
cursor. Invalid continuation gives a restart command. Existing IDs still work.
Print literal shell-safe commands with actual IDs, filters and cursors wherever
known, including recovery, setup, landing and review. No invented values.
Keep machine output structured.

## Review and landing

- Let owners obtain policy-derived ordinary classification without a director
  round trip. Preserve enforced minimums and root decisions on exceptions.
  A security reader profile alone does not classify a PR as security-sensitive.
  Infer repository and assigned issues when unambiguous. Keep explicit scope checks.
- A changed head requires current evidence. Resume eligible original regular
  reviewers on a verified delta after a fix. Retain independent fresh full reads
  where policy requires them. Never copy approval blindly. No routine progress
  messages to the director.
- Automate signed round-start, aggregate verdict including LGTM or blockers,
  and signoff through owner commands. Bind publications to plan, head and
  destination. Preview is side-effect free. Retry by stable intent and verified
  remote evidence, never duplicate an uncertain post. Preserve private review
  bodies. An incomplete publication has an explicit recovery command.
- Restore AOS_SIGNATURE with RUNTIME, HARNESS, MODEL, EFFORT and legacy fields.
  Empty disables the footer. Independently default AOS_TAG_MODEL_FIELDS to
  runtime,harness,model,effort and AOS_TAG_CONTRIBUTORS to yes. Extend v2 with
  optional model=t3:claude:claude-opus-5-5:medium and comma-separated contributors
  prefixed by role. Escape delimiters, retain canonical names and empty positions,
  omit both fields on empty selection. Deduplicate by execution, never by model.
  Use recorded attribution only. Explain public visibility and local opt-out.
  Readers of old tags continue to work without local history.
- Use consistent CI evidence for readiness and landing. Distinguish missing,
  pending, failed and manual results. A missing rollup is never automatic
  approval. Require trusted policy explicitly authorizing the manual workflow,
  exact repository, workflow, branch and SHA, successful latest required jobs
  and no conflicting evidence. Preserve branch protections. Otherwise explain
  precisely how to inspect and resolve the mismatch. No bypass or repeated
  model-driven polling.

## Alternatives and rollout

A direct nudge per message survives some harness failures but multiplies turns.
Reading T3's private queue ties correctness to a single harness. Restarting
reviews from scratch wastes verified work. Removing review checks loses evidence.
Keep durable obligations, one delivery path and independent escalation instead.

Test fake clocks, mixed priorities, truncation, pagination under concurrent
writes, retries, restarts, stale receipts, role isolation and config precedence.
Exercise signed comments, privacy, missing evidence and policy changes offline.
Upgrade a private RC7 consumer without resetting it. Verify pending work and
reconcile the existing PR before a small new cycle and a coordinator trial.
Bound live sessions and stop repeated failures. No stable tag or production
rollout until evidence and remaining gaps have been reviewed.

## Acceptance criteria and authority

1. With a fake clock, low mail at t=0 cannot alert a supervisor at t=120.
   At t=300 it is eligible. The first overdue alarm is due at t=420.
   Restart must preserve the deadline and suppress duplicates. Ack before
   expiry prevents escalation. Normal at t=1 and urgent at t=2 instead flush
   the whole batch at t=2. Use fleet settings for supervision even when one
   wait requests a shorter window.
2. Fallback is a per-wait degraded-source warning to the waiting seat.
   If a source stays unhealthy for fallbackAfter seconds during a wait,
   return its name and recovery commands once for that wait. With fallback
   off healthy sources still deliver and timeout applies. Never send T3 mail
   here. Supervision independently starts its 120s grace at eligibility.
3. Truncate a batch, add urgent mail and follow the printed next command.
   The urgent item appears immediately and every original unread item remains
   reachable. Another execution cannot reuse the cursor.
   One write produces one wake and no duplicate turn after receipt. Ten messages
   in one batch produce no direct T3 reminders.
4. A verified delta starts at the prior reviewed head, an ancestor of the
   new head with unchanged owner and scope. Each returning regular reader
   must have reviewed that base. Otherwise require a full package. A profile
   alone never increases the cold count. Repeat publication and verify one
   comment per intent. Disable both attribution settings and verify no model
   information leaks through either field.
5. Maintainers opt in via the reviewed default branch's
   .aos-pr-skills/config/pr-skills.env at the validated tip, specifying
   `AOS_MERGE_CI_START="manual"`, `AOS_MERGE_CI_WORKFLOW` and `AOS_MERGE_CI_JOBS`. A PR cannot approve itself
   through its own changes. A null rollup plus matching manual success
   passes only under this policy. Reject a success shadowed by failure,
   wrong branch, wrong SHA, wrong workflow or missing job.
