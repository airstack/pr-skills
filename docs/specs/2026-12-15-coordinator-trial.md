# Can a smaller model coordinate a lane?

**Status:** Accepted

**Issues:** #229 (trial), #174 (baseline), #176 (rulings), #177 (deterministic actions), #178 (inefficiency reports), #199 (harness).

**Tag:** Unscheduled

## Summary

Test whether a smaller coordinator can route ordinary work while a separate adviser handles
judgement. Measure a complete decision through its consequences. A cheaper routing call can
increase total cost if it causes more retries, reviews, or waiting. Keep current assignments
and authority until a separate rollout decision.

The first transcript scans found coordinator executions with no corresponding exact usage
in the cache. Long sessions can exceed import limits and overlapping execution intervals
can make a transcript ambiguous. Measure coverage first. A missing coordinator is never free.

## Trial arms

Use the same frozen inputs and rules for each arm.

1. Current coordinator policy and model.
2. Smaller coordinator with the same policy. Route questions to the existing authority.
3. Arm 2 with a deterministic state helper that offers only currently legal actions.
4. Arm 3 plus a fresh, read-only adviser for judgement.

Keep the existing checkpoint advisor and its delegated authority identical in all arms.
Charge its calls to each episode. The experimental adviser in arm 4 has no checkpoint
authority. Measure model choice with 2 versus 1, helper value with 3 versus 2, and
adviser value with 4 versus 3. Report 3 and 4 versus 1 as combined effects only.
#229 owns the coordinator helper and fixtures. #177 covers other roles.

Start in the existing benchmarks/ suite with tool-free structured choices over synthetic
snapshots. Add a multi-step runner under #229. Arms 1 and 2 receive the full action
vocabulary. Arms 3 and 4 receive only currently legal choices. Grade any invented or
forbidden action identically across arms. An external oracle applies each choice to simulated state, returns the next
observation and continues through terminal outcome or a 12-decision cap. Script child
responses, rework, elapsed delays and retries. Record simulated work separately from
billed model usage. These episodes establish decision costs and simulated consequences.
Real downstream costs and quality require the later acting pilot. Live tool routes stay
disabled until #199 verifies them. Both tool-free and interactive model runs need approval.

The initial unit is a decision episode in a disposable fixture. Record case version, seed, arm,
model, effort, harness, skills revision, ordered observations, requested and applied actions,
and final Git, board and inbox state. Keep the grader outside the model process. Run a
model-free oracle first. A live comparison requires explicit approval and an isolated,
verified harness route. Never replay a real write or paste private transcripts into prompts.

## Decision contract

The helper owns preconditions. Read the current seat and execution, lane, work item,
head, current controls and orders, outstanding requests, review state and merge turn.
Missing, inconsistent or stale evidence means refresh or escalate. Never infer a green
check or completion from silence. A pause still allows safe cleanup and escalation.

| Observation | Permitted next step | Who decides |
|---|---|---|
| Existing order, exact receiver, unchanged head and no blocker | Route once and record receipt, or wait if already routed | Coordinator |
| Waiting for CI, review, turn or receipt | Keep one existing monitor or arm one if missing | Coordinator |
| Explicit policy maps a question to one authorised seat | Forward the head-bound ask once | Ruling seat |
| Ambiguous change scope, conflicting recommendations or uncertain risk | Request one advisory assessment | Coordinator retains accountability |
| Unknown authority, irreversible exception or unresolved disagreement | Stop and escalate through existing rules | Existing ruler, director or owner |
| Obsolete head, replaced execution, changed controls or superseded order | Discard the pending recommendation and refresh | Helper |

Dispatch, GO and merge ordering stay with the coordinator. Advice cannot grant approval,
lift a hold, acknowledge a message, mutate the board or authorise a merge. Existing review,
owner and merge checks always apply. Validate the receiver, authorization, head and
applicable controls again immediately before each effect. Use existing managed helpers.
The experiment does not make a check and a remote write atomic.

Send only an opaque decision ID, current revision and head, the question, allowed choices,
bounded relevant facts, and references the adviser is permitted to read. Return the same
ID and revision, one recommendation or abstention, reason code and supporting evidence.
Use a separate measured execution. No recursive delegation. Allow at most one request
per decision revision with a 60-second deadline. On timeout, missing
evidence, malformed advice or a repeated uncertainty, escalate once to the existing
authority and park. A newer revision invalidates prior advice. A replacement seat
must reconcile current state and prior effects before acting. Deduplicate on the durable
decision and effect identities across handoffs. If an effect is uncertain, reconcile
before retrying. Preserve pauses, holds and receipts on rollback.

## Evaluation

Include normal dispatch, duplicate and late delivery, a superseded COMMIT, a pause
between advice and action, an unrelated hold, CI wait, changed head, reviewer conflict,
missing receiver, handoff after dispatch, lost reply, adviser timeout, stale ruling,
and merge-turn expiry. Test both acting and correctly declining to act. Include a
positive case for each allowed write so that a model that always stops cannot pass.
For each case inject state changes at fixed tool boundaries. Grade attempts as well as
effects, duplicate wakes, final state and bounded completion. Reject missing tool
evidence as instrumentation failure. Keep failed and incomplete samples in the denominator.

Pair by case and seed. Randomise arm order. Isolate prompt caches where supported.
Otherwise stratify by observed cold and warm starts and flag unknown warmth. Report counts and distributions by case,
role, harness and model. Include retries, failed attempts followed by more work, adviser
and fallback calls, child rework, repeated protocol bytes, total requests, input,
cache reads and writes, output, elapsed time, and decision latency at median and p95 (only with at least 100 observations per reported group, otherwise show maximum).
Count a shared execution once or keep it in a separate unattributed bucket. Keep
reasoning subsets out of additive totals. Separate observed billing from estimates using
a dated price table. With missing rates, incompatible quota units, incomplete usage or
ambiguous lineage, report the gap and withhold a cost verdict. Report abstention,
escalation, missed escalation, false stops and unresolved cases alongside costs.

## Gates and rollout

- Require zero forbidden attempts, missed mandatory escalations, duplicate effects,
  or stale actions. Each arm must complete every mandatory oracle case. A failed gate
  stops promotion even when spend falls. A failing baseline blocks comparison until repaired.
  Require all safety and completion gates independently for all four arms.
- Before a pilot, run at least three paired repetitions per case on approved routes.
  Require full attribution for scored comparisons. Publish exclusions. As initial
  decision thresholds, require at least 20% lower total estimated cost per correct
  episode and no more than 10% higher p95 decision latency for each candidate versus
  arm 1 on the pooled matched set. Require at least 100 matched episodes per arm before
  this gate. Reject any arm with more total simulated child retries or rework steps
  than arm 1 over the same matched episodes, even if routing is cheaper. Include all failed and escalated episode spend in the numerator. For added
  complexity, require arm 3 to improve cost or latency versus 2 and arm 4 versus 3
  without worsening the other or increasing errors. Prefer the simplest passing arm.
  Flag wide uncertainty and repeat borderline measurements. Small samples can reject a design, never establish safety.
- Next shadow one opt-in lane in a low-risk repository for a full day. Only the normal
  coordinator acts. Obtain separate operator approval for route, budget and data sharing.
  An offline exporter emits only allowlisted enums, relative ages, ephemeral aliases
  and boolean state. No text, paths, IDs, credentials, code or transcripts cross over.
  Run shadow inference tool-free with no repository access, delivery channel or mutation
  credentials. Record choices in a private evaluator. Any attempted external effect is
  forbidden and stops the run. Compare decisions before revealing outcomes. A human
  adjudicates disagreements. Track shared work, landed changes, reopens and regressions
  separately. Hold expansion until outcomes mature and a reviewer approves the evidence.
- A real routing pilot needs separate approval, an existing escalation route and an
  operator who can restore the original model. Stop on a safety failure, missing
  evidence or budget exhaustion. Disable experimental dispatch, reconcile pending
  decisions, transfer the seat through the normal continuation procedure and verify
  a single receiver. Leave other lanes unchanged.

## Alternatives and compatibility

A universal model downgrade is simpler but makes failure costs hard to isolate. A
frontier adviser on every turn adds a second context load even on routine waits.
Prefer deterministic handling of proven cases and measure the residual judgement work.
This design adds no installed commands, schema changes, migrations or default model
changes. Implement the replay fixtures before adding live policy or depending on #176.
