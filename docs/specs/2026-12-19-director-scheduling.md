# Measure director scheduling in release trials

**Status:** Accepted

**Issues:** #401 (director scheduling), #390 (qualification).

**Tag:** v0.9.0

## Decision

Amend the administrative turn definition in [release qualification](2026-12-18-release-qualification.md)
for future director and lanes trials. Keep the zero administrative turn budget.
Preserve RC28's failure under its original manifest. The first director spent one
model turn issuing two planning calls to divide three issues between owners.
The skill requires shared planning, but the metric charges every planning call
as administration. Removing the gate would also hide startup and cleanup work.

For directed workloads, count a director's or assigned coordinator's model turn
as scheduling when it creates a needed shared board once, records a real allocation
of work, or changes a shared decision in response to new evidence. Examples include
assigning an owner, separating concurrent lanes, recording a dependency or handing
off a stalled assignment. Require a short operator note for each such turn with
the role, evidence reference and decision. Keep calls, tokens, participant turns
and elapsed time in the totals. Count multiple calls in a single model response
as one turn. Apply the same accounting to each arm.

Count registration, binding, protocol confirmation, manual synchronization,
cleanup, duplicate plans and planning without a shared decision as administration.
A mixed turn containing any administrative action counts once as administration
and cannot claim the scheduling exception. A command name alone never proves
useful scheduling. A failed write alone does not establish a decision.
Keep ordinary workloads and owner and reader accounting unchanged.

## Measurement and rollout

Add an explicit manifest feature for this accounting. For new directed records
require a nonnegative integer scheduling turn count and a matching list of
nonempty, distinct evidence notes. Check that scheduling plus administrative turns
cannot exceed measured participant turns when all are known. Operators reconcile
notes with session history and board or forge evidence before scoring. Use zero
and an empty list for no scheduling. Missing measurements stay incomplete.
Publish the counts in aggregate, keeping evidence private. Keep all other budgets,
injections and failure handling unchanged. Reject invalid records and preserve
historical manifests, digests and verdicts.

Steer directors to assign related issues together with repeated issue flags,
omit unnecessary priorities and lanes, and skip duplicate progress checks.
Preserve shared decisions, pauses and responsibility across handoffs. Do not
teach participants about the scoring rules.

Test both directed workloads, missing and inconsistent evidence, a positive
administrative count alongside valid scheduling, ordinary planning, and replay
of the old zero-turn rule. Freeze a new manifest and restart at smoke after
review. No consumer configuration or data migration is required.
