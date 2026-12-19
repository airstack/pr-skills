# Qualifying scoped work for adoption

**Status:** Accepted

**Issues:** #390 (qualification), #389 (owner and review evidence).

**Tag:** v0.9.0

## Summary

Separate the decision to ship from the recommendation of which workflow to use. This
amends the live trial thresholds in §7 of scoped-work and scoped-runtime. It leaves
their offline, safety and monitoring requirements in place.

In RC26 one successful PR used six operations including a redundant issue read.
An ordinary-tools owner in the report arm stopped after receiving a plain comment
when GitHub refused self-approval. Stopping at the sixth operation prevented observing
the later recovery trials. Neither a higher flat cap nor a better median establishes
that an owner waited for the right review.

## Freeze before running

Put qualification version 2 in the hashed manifest. Keep the matched roles,
fixtures, seeded order, time limits and injections. Require smoke and five triples
each for simple, batch, director and lanes, all on one candidate and policy. Freeze these prompt changes for all arms before launch. Require a single PR
for smoke, simple and batch (both closing issues together, background linked only).
Require one PR per closing issue for director and lanes. Only the reader of the
new --times option requests the scripted correction, once per trial, before
approval. Keep the other reader instructions unchanged. Keep
old manifests on the original scorer. Never combine series or rescore past runs
under the new policy. A new candidate starts again at smoke.

Keep the existing pairwise tests and recommendation. Publish them alongside the
qualification verdict even when ordinary tools win. Missing cost, timing or usage
leaves the affected comparison unknown. Do not infer a saving. Record failed controls
at cutoff, including their cost and missed work. A control failure cannot excuse
a failed AOS arm or by itself veto a release. Missing arms, invalid observations,
skipped reachable injections and conflicting attempts cannot qualify. Preserve voided
attempts and reasons. Only void an invalid setup or measurement, never a bad outcome.

Record a control that stalls before a role or injection becomes reachable as a
completed observation of failure. Require the cutoff time, unfinished work, a
failed evidence flag, the actual top-level participant, a list of the exact absent
roles and unreachable injections, and a note citing the session or forge evidence
for each absence. Count only participants that ran. Validate every actual role.
Accept that record and advance to the next arm. Skipping a reachable injection
is an operator error. Stop for evidence review, void the invalid measurement with
its reason and repeat that arm. Never waive a missing AOS role or recovery. An
evidenced AOS stall fails even if an injection could never be reached.

## Decision

Use the existing verdict and exit status for qualification. Any known hard failure
stops the series. Otherwise missing mandatory facts mean incomplete. Ask for the
missing evidence or the next planned arm. Never suggest rerunning a valid failure.

- Require every AOS arm to satisfy the workload evidence and miss zero obligations.
  Verify exact heads, independent signed review, tests, issue dispositions and
  acceptance against forge and session records. A plain comment alone proves no
  signoff. Distinguish AOS signoff from native review. Require zero unfinished work
  even for lanes and the planned number of resolved issues and merged PRs. Check
  recovery explicitly after every required injection, including a new verdict after
  correction, resumed work after a missed wake and progress after the failed front.
- Require an explicit telemetry check on every AOS observation. Reconcile the
  invocation record with the collector, verify the PR and reviewer links and both
  feed positions, and investigate every unmatched delivery operation. A missing
  required trace, wrong attribution or unresolved gap fails. Record explained
  passthrough or truncation gaps in the notes. Keep raw transcripts private.
- Keep smoke participant usage, watch, monitoring, admin, override, queue reread and
  unexplained smoke turn limits. Allow one extra hosted run for the scripted
  correction in director and lanes, in addition to the failed-front allowance.
  Count reruns. An unexplained missing result stays unknown.
- Target five workflow operations per PR. Report excess and require a reason
  (missing fact, correction, redundant read or other with explanation). Flag
  redundant reads for improvement. An extra operation alone does not stop the
  series. Preserve the actual counts and identify the affected trials. Performance
  comparisons remain advisory. Publish regressions and review them before adoption.

## Acceptance and rollout

Test a slower but correct series, a failed control, missing observations, unknown
telemetry, bad signoff, stranded work, missing recovery, exceeded hard limits,
unexplained and redundant sixth operations and a mixed candidate. Check the historic
manifest still stops at the original limit. Test expanded prompts and hosted-run
limits (four director, twelve lanes), plus both unreachable and skipped injections
and their next actions. Verify the new digest before any paid
run. Update the runbook and observation template together. No consumer migration.
The score is one release input. Cross-account publication, continuous monitoring,
upgrade and rollback still need separate evidence before Airship preparation.
