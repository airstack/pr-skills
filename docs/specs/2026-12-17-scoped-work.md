# AOS design proposal · Coordinating work from issue to merge

**Status:** Draft

**Issues:** #326

**Tag:** Unscheduled

## Summary

An agent should be able to pick up a set of issues, implement the change, get the right
review and merge it with less effort than doing the same work unaided. At fleet scale,
a director should be able to answer **what needs attention, who can act and what is
costing us time** without reconstructing dozens of conversations.

This is a standalone architecture and workflow design. Command examples illustrate
the proposed agent experience. A separate implementation spec will cover how to
build it, what to reuse and how to transition. No release or implementation is implied.

A small controlled task exposed the cost of coordination. Two comparable runs included
an independent review, tests, manual CI and merge.

| Trial | Time to merge | Total time | Tool calls | Model turns | Sessions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary agent tools | 2m03 | 2m15 | 23 | 3 | 2 |
| Supervised fleet | 8m36 | 9m11 | 92 | 14 | 6 |

The first needed a human nudge after a missed CI wake. The second recovered from
a connection reset. This pair motivates the design. It cannot establish typical savings.
At higher volume, operators have observed ready PRs missed for eight hours, repeated
full reviews after small fixes and queues where each merge invalidated work behind it.

**Every instructed command must perform useful work, inform a decision or wait for
actionable work.** Agents should spend their judgment on scope, code, risk and tradeoffs.

## 1. Architectural map

```mermaid
flowchart TD
  I[Issues and priorities] --> B[Board of planned and active work]
  B --> P[PR and linked issues]
  P --> E[Review, validation and integration evidence]
  E --> P
  B --> S[Scheduling decisions]
  P --> S
  R[Repository policy and director rulings] --> S
  A[Available agents and specializations] --> S
  S --> V[Scoped report]
  V --> W[Watch for actionable changes]
  W --> V
  V --> X[Agent acts on an issue, PR or board]
  X --> B
  X --> P
```

- **Issue** describes an outcome. A batch groups related outcomes for planning.
- **PR** is the unit of review and integration. A batch can yield several PRs and
  several batches can contribute to one PR.
- **Board** relates issues, intended work, dependencies, lanes, priorities and rulings.
  It includes planned work before a branch exists. A lane is a scope of responsibility.
- **Policy** defines required outcomes and allowed discretion. **Skills** teach roles.
  **Profiles** describe specializations. **Routing** selects eligible people or agents.
- **Report** shows outstanding work within a scope. **Watch** waits for an actionable
  report. A notification is a reason to look again. Losing it cannot erase work.

GitHub establishes observable facts such as the PR head, comments, checks and merge.
The board establishes who is responsible and which decisions apply. AOS distinguishes
observations, policy requirements and scheduling advice in its output. Missing or
outdated evidence is identified as such. A public comment alone cannot grant authority.

### Core and optional coordination

The core is issue and PR work, policy and evidence, plus report and watch.
Even a single owner has a scope. Lanes, specialist pools, dedicated schedulers,
speculative testing and cache estimates are optional. None introduces additional
mandatory commands on the ordinary path.

The repository owner designates one trusted board for the fleet, its initial
operators and the trusted policy source outside the proposed change. The board
record belongs to the fleet and survives individual sessions and worktrees.
Only an authorized principal can delegate a subset of its responsibilities.
The harness establishes identity. A current assignment under that delegation
establishes authority. Neither a skill invocation nor a GitHub label confers it.
If the board is unreachable, show the last known scope and its age, allow
inspection and local work, and defer contested assignments and merges.

### Responsibilities travel independently

| Responsibility | Small change | Busy fleet |
| --- | --- | --- |
| Delivery and PR scope | Owner | Owner accountable to a lane |
| Scheduling reviews | Owner | Optional review coordinator |
| Landing order and merge | Owner | Optional dedicated merger under director policy |

A user can hand work straight to an owner. No director, board setup ceremony or
dedicated merger is required. A director can delegate any of these responsibilities
by lane or review specialty. Inspecting a scope never transfers responsibility.

The owner stays accountable for delivery. Participants attach to work independently
of who launched them. A coordinator handoff preserves assignments, findings and
valid evidence. A specialist may serve several PRs. Completion releases the PR
assignment. Only a session dedicated to completed work may settle automatically.

A cross-lane PR has one delivery lane agreed at assignment. Route each specialty
through that lane's delegation rules, drawing qualified readers from any permitted
lane. Other lanes see their dependencies and contributions without dispatching
duplicate work. An ownership dispute goes to the director or initiating user.

### When a participant disappears

Every assignment, including delivery ownership, has a visible progress deadline.
Meaningful progress renews it automatically. A confirmed session end or a missed
deadline makes unfinished work immediately actionable for the scheduler, even
when the last observed state was active. A timeout alone cannot prove shutdown.

The scheduler may extend a live assignment with a reason or explicitly revoke it
before reassignment. Revocation ends authority over that opening. Preserve late
results as historical evidence only. Check for outstanding writes and recover
unpublished work before another writer proceeds. Never infer merge failure from
silence. Reconcile an uncertain merge against the target first.

The delivery owner catches missing participants. A missing owner goes to the lane
lead, then director, skipping absent roles. In a standalone run the initiating
user is the final recipient. The overdue decision must survive the worker's exit
and appear on the initiating surface even when no other agent is watching. If
that surface cannot alert independently, disclose this before unattended work
and require a reachable supervisor for unattended coverage.

## 2. The ordinary path

An owner gets issues 101 and 102 and background issue 105. They share a fix and test
boundary. The owner implements directly, tests and opens a PR from the working branch.

```console
$ aos pr create --closes 101 102 --refs 105
#203 · Reject duplicate invitations · draft → development (default branch)
Closes requested  #101 #102 · both open
References        #105 open
Closing links confirmed · target is default
Next  aos pr ready 203

$ aos pr ready 203
#203 · Review ready · head a13be42 · unit passed
Closes #101 #102 · refs #105 · AOS will check closure after merge
Need  1 independent review · no conflicting predecessor
Owner  Start a fresh reviewer with “Run aos pr review 203”
```

The reviewer receives the change, scope, evidence and applicable instructions in
`aos pr review 203`, reads the code and runs `aos pr approve 203`. AOS publishes
the signed verdict and updates signoff. The owner receives the next action with
the review result or through a background `aos watch`. They run `aos pr merge 203`.
AOS checks closure automatically. The ordinary result confirms the merge,
101 and 102 closed, and 105 still open. No agent returns to check these.
A nondefault target or delayed closure may leave work outstanding. A successful
merge with open intended closures leaves an issue follow-up for the owner.
Before a dedicated owner settles, transfer outstanding follow-ups to a reachable
lane lead, director or initiating user with their original age and next action.
If no recipient can take responsibility, keep the owner active and flag the gap.

No separate registration, supervisor binding, identity exports, protocol confirmation,
review planning calls, manual sync or cleanup turn. AOS must identify participants
reliably before assigning work that requires independence. If the harness cannot
support that, offer a viable alternative **before** an expensive read. Agents sharing
a forge account still need distinct verified identities.

For this example the owner runs create, ready and merge. The reader runs review
and approve. Budget five AOS calls plus one background watch if needed, one
implementation test run and no repeat of that suite by the reader. Count any
additional harness calls and required hosted checks in the end-to-end benchmark.

### Grouping and issue links

The director or user sets priority, dependencies and scope boundaries. A coordinator
may propose batches. The owner decides the final split within those constraints.
Prefer grouping changes with shared tests, review expertise and rollback boundaries.
Split when unrelated risk, ownership or readiness would delay the group. A tracking
issue is optional. Surface overlapping active work before creating duplicate changes.
Start on an issue when there is no publishable branch yet. A planned placeholder
need not be an empty GitHub PR.

For example, a coordinator assigns issues 101 and 102 together. The implementer
claims the issue work, receives both requirements and the applicable guides,
then opens #203 from the first useful commit. The board carries the assignment
and its history forward. No second claim or new supervisor turn is needed.

`aos pr create` and `aos pr link-issues 203` accept only `--refs` and `--closes`
for issue association. Default to reference intent. Explicit changes move the named
issues between sets, preserve unrelated links and prose, and reject contradictory
intent. Show the proposed effect before changing ambiguous manually maintained links.

Create, ready, merge and `aos pr issues 203` show title, target, intended groups,
observed closing relationships and current issue states. Distinguish unknown from
empty. Flag unexpected closure risk from other text, commits or manual links.
Hold an unintended closure for a decision. Never silently close or reopen an issue
to make the report match. An unresolved outcome survives PR settlement.

### The tools agents reach for

| Command family | Work |
| --- | --- |
| `aos issue` | Find, inspect, triage, group and claim issues |
| `aos pr` | Create, inspect, link, claim, publish, review, validate and merge |
| `aos board` | Prioritize, delegate, defer, set policy within bounds and inspect queues |
| `aos report` | Show current obligations, capacity and operating costs |
| `aos watch` | Wait in the background for work in the same scope |
| `aos message` | Ask for judgment or communicate information outside a work transition |

Composite actions include the underlying checks and public updates. Keep granular
actions available for exceptions. Return the outcome, affected work, evidence and
one concrete next action per decision, including who should take it. Render real
commands with identifiers filled in. Infer the current PR only when unambiguous.
A repeated action resumes or returns its result. If an external write may have
succeeded, verify it before repeating it and surface unresolved uncertainty.

## 3. One attention loop at every scope

`aos report` defaults to all assigned responsibilities. Narrow it with `--pr 203`,
`--lane platform` or `--fleet` according to visibility. Review and landing coordinators
see the relevant work across their assigned lanes. `aos board reviews` and
`aos board landing` expose scheduling detail when a decision needs it.

```console
$ aos report --lane platform
Attention  2 decisions · 1 deferred · 7 progressing
#198  STALLED  ready 42m · no reviewer · review coordinator unavailable
      You own scheduling. Start pr-reviewer with “Run aos pr review 198”.
#203  FIX READY  auth delta · previous specialist available · last active 41m
      Resume auth-2 with “Run aos pr review 203”.
#204  DEFERRED  overlaps #198 · reconsider on merge or in 12m, whichever comes first
      Owner platform-3 · inspect with aos pr status 204
```

Every open obligation has a responsible party, age since it became actionable,
last meaningful progress, next decision or waiting condition and next evaluation.
A status query, restart, failed dispatch or handoff cannot reset its age.
Urgent and oldest stalled decisions come first. Show omitted counts and an exact
continuation command. New arrivals cannot indefinitely hide older work.

1. On entry, watch evaluates the same current work as report, including work that
   predates this session. It returns immediately for an unhandled decision.
2. Otherwise wait for a change or the earliest relevant deadline. Periodically
   reassess outstanding work even if every notification was lost. Combine routine
   arrivals. Urgent blockers bypass batching. Avoid duplicate chat reminders.
3. An assignment, resolution or explicit deferral changes the next wake. Reading a
   report alone cannot clear responsibility. While a decision awaits action, suppress
   duplicate automatic reminders until escalation. Starting a new watch, even in
   the same session, returns any still-unhandled decision again. This recovers a
   lost result without an acknowledgment command. Act or explicitly defer before
   rearming. Never automatically rearm on an unhandled result.
4. A deferral names a reason, condition and finite deadline. Reconsider on either.
   Detect cycles and surface them to the common supervisor. A hold stays effective
   until explicitly lifted. Its review deadline wakes the decision maker without
   granting permission to proceed.
5. If progress stops, surface the decision to the responsible supervisor, then the
   director or initiating user. Never assume a busy agent is dead. Distinguish
   missing work, known inactivity and unavailable observations.

Unattended coverage is a responsibility of the fleet independent of individual
waits. While a scope has open work, a supervisor must receive an alert if coverage
is lost or the next progress deadline passes with no watcher. Include the affected
scope and recovery action. If independent alerting is unavailable, apply the
standalone fallback above. Reports remain usable on demand.

The board shows the effective stall and reporting intervals. A director can tune
them by scope. Scope takeover and watcher recovery re-evaluate existing work.
Successful completion ends a dedicated wait without a model turn where supported.
If wake delivery is unavailable, return the affected scope and a bounded fallback
inspection plan. Adding observers of the same work should not multiply forge
requests. Measure requests at fixed activity with one and many observers.
Never occupy the conversation with a foreground wait loop.

### Director visibility

Provide scheduled summaries and early warnings when costs or stalls cross policy
thresholds. Include the reporting window, trend, affected PRs and likely intervention.
Routine progress stays local. The director can inspect any delegated decision.

```text
Fleet · last hour · 12 merged · 29 issues resolved
4 CI reruns followed overlapping merges in auth. 3 more PRs touch the same paths.
Decision for director  defer expensive validation until each reaches the front
Inspect  aos board landing
#187  5 correction cycles · 3 full rereads · 2 reviewers
Inspect  aos pr status 187
```

Count issues independently of links. Show wait time by cause, repeated and reused
validation, bring-forwards, approval invalidations, participant counts by role and
profile, review types, revisions, phases, takeovers and resumptions. Mark missing
history and estimated cache data. Never infer zero waste from missing observations.

## 4. Routing by area and capability

A role says what the agent does. A named profile supplies area knowledge, model
constraints and role-specific reads. Start with ordinary skills plus short repository
references. Select a distinct skill when behavior differs, such as a security review.
Keep profile and skill separately visible. No new skill per directory is required.

Illustrative policy, independent of configuration syntax

| Match | Implementation | Review | Final requirement |
| --- | --- | --- | --- |
| Ordinary change | Owner or available implementer | One independent reader | None extra |
| Auth paths | Auth guide | Auth specialist with security guide and approved model | Fresh full cold read |
| Gateway paths | Gateway guide | Gateway specialist | Fresh full cold read |
| Security label | Secure change guide | Two distinct security readers | Fresh full cold read |

Evaluate trusted policy against linked issues, labels, target and changed paths,
including both sides of renames. Before code exists, route from scope and likely
area. Re-evaluate on real changes. Combine required reads and distinct obligations.
For the same requirement take the highest count. Different requirements need
different readers unless policy explicitly permits shared coverage. Labels and
director rulings may raise the repository floor. Removing a signal cannot silently
waive an outstanding requirement. Explain changes and refer conflicting constraints
to the policy owner. Missing classification inputs leave coverage unknown.

Example policy outcome for auth plus gateway plus security: one independent,
one auth, one gateway and two security readers, then **one** fresh full reader.
All three final requirements describe the same read. Show this total and the
rules behind it before dispatch. A repository can explicitly let an independent
security specialist cover the auth and ordinary requirements too. It still needs
two distinct security readers. Never infer permission to combine roles.

Bound automatic spending. Proposed defaults per PR are six distinct required
readers in a plan, three correction cycles and two fresh final attempts. Before
exceeding any limit, stop automatic dispatch and ask the delivery supervisor or
initiating user to split the change, authorize a bounded extension or park it.
Keep the counts across reassignment and reordering. No limit waives a requirement.

### One decision used by report, watch and claim

1. Find the accountable scheduler. Prefer a specific delegated specialty within
   the lane, then the lane's review coordinator, then fleet review coverage,
   then delivery owner. For implementation use the delivery owner or assigning
   coordinator. Reject ambiguous overlapping delegations. If coverage disappears,
   show the fallback to both scopes and transfer scheduling once.
2. Filter by role, specialization, model and effort policy, independence, capacity,
   availability and ability to receive the assignment. A cold read requires a fresh
   session with no prior participation. Never reuse a specialist for a cold read.
3. Among eligible work, honor dependencies, then priority, oldest ready time
   and PR number. Prefer the qualified previous participant for a correction,
   then area familiarity, lighter load, likely warm context and finally stable
   participant identity. Show busy, unavailable and unknown separately.
4. Recommend resume, route to an available participant, spawn with a precise brief,
   wait until a named condition, or escalate a qualification gap. No separate routing
   command is required. Recheck on acceptance. Two supervisors acting on the same
   recommendation cannot assign the same opening twice.
5. The work action supplies current scope, revision, relevant policy, previous
   findings, evidence and expected result. Reissue essential guidance after compaction,
   changed policy or uncertain context. A previous profile name alone proves nothing.
   Record which guidance was supplied. Require verifiable outcomes where possible.
   A read receipt cannot prove comprehension.

Example: an auth reviewer handling #203 also reviews #211. A fix to #203 goes back
to that reviewer with the #203 findings only. If it now touches gateway, add the
gateway requirement. If the reviewer has lost eligibility, present a qualified
replacement and the necessary review scope. If none exists, escalate. No silent
downgrade to a generic reader. Merging #211 leaves the specialist available for #203.

When a specialist is busy, retain the age of each waiting opening. At its stall
deadline surface a choice to the scheduler to launch another qualified reader,
reprioritize or record a bounded deferral. Within equal priority, oldest eligible
work wins over cache affinity. Report repeated deferrals to the director.

### Context is valuable but uncertain

Keep the original implementer and regular reviewer resumable while changes are
likely. A background wait preserves availability only where supported. It does
not establish a provider cache hit. Show last activity and estimated expiry when
known. Prefer scheduling a useful review before context expires. Treat a compacted
session as resumable with refreshed instructions. Keep paid keepalive turns opt-in,
bounded and included in cost reports. Never delay urgent work to preserve a cache.

## 5. Review the change, track each requirement

A PR can simultaneously need a reader, have an active reader and hold an approval.
Show a short headline with independent details. Labels can summarize useful facts
without encoding every combination.

```text
#203 · Security review in progress
Owner          platform-auth · implementation ready 18m
Review         independent 1/1 approved · security 1/2 approved, 1 active
Final          cold 0/1 waiting for ordinary findings to clear
Signoff        pending
Validation     unit passed by broker · integration deferred
Integration    behind · likely overlap with #198
Landing        queued fourth · managed by platform merger
Attention      no action for owner
```

Track the required evidence separately from attempts to produce it. A reader
leaving does not erase an approval or satisfy an unfinished obligation.

- **Participation** can be self-review, peer, independent or cold.
  Specialization is a qualification that can constrain any participant.
- **Scope** can be full, delta since a verified review, conflict resolution or
  a targeted finding. A fresh cold reader examines the entire proposed change
  after ordinary findings clear, normally without rerunning tests.
- **Round** counts a distinct revision submitted for review. Parallel readers and
  a final cold phase on the same revision share a round. Count individual reads,
  correction cycles and distinct participants separately.

### What counts as independent

Trust the harness to identify the acting agent and its execution lineage, and
the work record to identify contributors. Count distinct verified participants,
not handles, session names, role claims or GitHub accounts. A resumed, renamed
or compacted participant is still the same reader. Opening another session alone
cannot establish a second reader. Distinct verified agents may share an account.

An independent reader cannot have authored any part of the change under assessment.
A cold reader also has no previous involvement or inherited working conversation
for this PR. Give them the requirements and full change without earlier verdicts.
Apply any stronger separation required by policy. A verdict must be attributable
to the verified reader acting on their assigned scope and revision. When identity,
contribution or freshness evidence is insufficient, leave that requirement open
and route to a verifiable reader. These guarantees depend on truthful harness
and contribution records. They cannot detect undisclosed collaboration.

### Completing a review

`aos pr review 203` claims one eligible opening and supplies its brief. Publish
review start, findings, verdict and final signoff with revision and attribution.
Approval and change requests refer to the exact assignment, scope and revision
supplied to that reader. Never infer the reviewed revision from the latest head.
If the assignment changes, the head moves or multiple briefs could match, preserve
the original findings, withhold current credit and offer the precise next review
action. Only an explicit evidence assessment may carry a verdict forward.

Keep public signature and machine-readable model disclosure independently
configurable. Never expose private instructions or session credentials.

`aos pr request-changes 203 --body-file findings.md` routes material findings
to the original implementer where possible. Collect related problems and likely
side effects in one pass. On resubmission the implementer examines the whole fix,
related callers and test coverage before `aos pr ready 203`. Keep unresolved
findings visible across revisions. Return to the qualified reviewer for a delta
when the earlier scope and intervening changes are verifiable. Otherwise explain
why a full read is needed.

Repository policy may allow reciprocal peer review or a reviewer to take over
a fix. A contributor cannot independently approve their own edits. Record the
change in participation and route the affected work for separate verification.
Repeated correction cycles should prompt a takeover or fresh full read recommendation.
Cold readers remain read-only. A cold finding reopens correction and any affected
requirements, including the fresh final read for changed code. Signoff follows
automatically when every current requirement is satisfied and no blocker remains.

## 6. Schedule review and landing together

```mermaid
flowchart TD
  A[Implementation ready] --> B{Likely to change before landing?}
  B -->|Low risk| C[Start review and eligible tests]
  B -->|High risk| D[Early feedback if useful, defer costly final work]
  D --> E[Reassess after predecessor or deadline]
  E --> B
  C --> F{Changes requested?}
  F -->|Yes| G[Resume implementer or authorized editor]
  G --> A
  F -->|No| H[Final reads and remaining validation]
  H --> I{Current evidence sufficient?}
  I -->|Yes| J[Merge in target order]
  I -->|No| K[Route only missing work]
  K -->|Review or validation only| H
  K -->|Correction required| G
```

Review and landing queues are views of the same work. Forecast overlap from
drafts, paths, dependencies and known conflicts. File overlap is a warning,
never proof of a conflict or proof that unrelated changes are safe. Show why
a PR was deferred and when it will be reconsidered.

**Example.** #201 and #202 edit the same auth contract. #203 changes an isolated
app. The director puts #201 first. Start useful early feedback on #202 while its
implementer is available. Delay the expensive final security read and CI trigger.
Let #203 review and validate in parallel. Once #201 lands, integrate #202 once if
needed, then run its remaining reviews and tests. An independent #203 may pass
a blocked predecessor when priorities and explicit dependencies permit.

- With no competing work the owner can merge as soon as eligible. With contention,
  return queue position, blocker and background watch guidance. With a designated
  merger, confirm scheduling and let the owner go idle. Preserve a route back for fixes.
- One merge authority per repository and target serializes final landing across
  lanes. Without a dedicated merger the owner obtains exclusive authority for
  the final merge automatically and releases it on a known outcome. The director controls order and delegation. Changing authority cannot
  create simultaneous mergers. Resolve an uncertain prior merge before proceeding.
  No hosted merge queue is required.
- Recheck head, target, holds, policy, approvals and validation at landing. A changed
  target alone does not require rewriting every branch. Bring forward when required
  by policy, conflicts or integration risk. A merger may resolve clearly mechanical
  conflicts within policy. Send substantive or uncertain changes for qualified review.
- Reassess **review** and **validation** separately. Keep applicable evidence for
  demonstrably equivalent changes when allowed. Preserve the original revision and
  reason for reuse. A substantive rebase after final cold approval requires a fresh full cold read
  whenever that phase is required. A code resolution needs independent assessment of the affected
  change. A policy change invalidates only evidence it makes insufficient.
- Validation evidence identifies source, suite, tested revision, relevant integration
  base and environment, result and verification. Publish reusable results on the PR.
  Accept verified local or broker results in place of optional CI only under trusted
  policy. Honor required forge checks. Trigger costly CI once for the intended
  candidate when possible. Reuse a matching run and report why a rerun is necessary.
- Directors can adjust priorities, early CI eligibility, timing and assignments by
  scoped board ruling. Show reason, scope, expiry and affected work before applying.
  Recompute recommendations and notify affected agents without a fleet-wide reread.
  A ruling cannot weaken mandatory checks or retroactively invent evidence.

### Which results survive a moving target?

Use the scope of each result. Trusted policy identifies the inputs that matter
before the work runs. Missing proof invalidates only the result in question.

| Evidence | Reuse rule |
| --- | --- |
| Review of a proposed change | Same reviewed diff including paths, modes and content, unchanged review requirements and unchanged relevant base context. A change of commit ID alone need not repeat a read. |
| Scoped test | Same verified suite, environment, configuration and complete declared inputs including dependencies. Without a trusted input boundary require the same tested tree. |
| Integration test | Same resulting integrated tree and test conditions. If policy requires an exact head or base, those must match too. |
| Hosted required check | The forge accepts it for this candidate under the current target rules. |

For example, a documentation merge outside a trusted auth dependency boundary
can preserve auth review and unit results. A change to a shared RPC contract
inside that boundary requires reassessment even if no PR files overlap. With
unknown base dependencies, require the same base tree for context-sensitive
review or send the base delta to a qualified reader. Show the reason per result.
Never substitute a locally equivalent result for a required hosted rerun.

### Keep the target moving

Serialize only the final merge decision and write. No candidate owns the target
while awaiting review or tests. A failed front candidate leaves the eligible set,
retains its age and goes back to the responsible participant. A stalled check
reaches its deadline and escalates. Reconsider independent successors immediately.
An explicit dependency or strict ordering holds only the affected successors.
An uncertain merge pauses that target until its outcome is known.

By default prepare one expensive integration candidate per target at a time.
Directors may allow a bounded lookahead for independent candidates or test an
anticipated result including predecessors. Discard only predictions whose inputs
changed. When the forge restarts a mandatory suite after every base change, show
the resulting throughput limit and avoid buying speculative runs it cannot accept.
Group related issues before review. Combining separately approved PRs into a
single merge is outside this design.

## 7. Design tests

The following scenarios judge the proposed experience regardless of implementation.

| Scenario | Passing observation |
| --- | --- |
| Ordinary PR | Owner implements, one independent reader approves, owner merges. No administrative turns, duplicate tests or manual completion signal. |
| Multiple issues | A batch spans two PRs. Only explicit closures are intended. An unexpected closing link is flagged before merge and open intended closures remain visible afterwards. |
| Missed wake | Drop the ready event, restart the watcher and replace the coordinator. The next report finds the old PR with original age. Watch surfaces it without another PR event. |
| Deferral | No duplicate wakes during a deliberate wait. Either predecessor completion or deadline restores attention. A stuck predecessor cannot hide its dependents indefinitely. |
| Lost result | Discard a watch result and rearm in the same session. The decision returns. After assignment or deferral it no longer returns as unhandled. |
| Stale verdict | Move the head or replace the reader mid-read. A late approval cannot satisfy the new opening. |
| Owner settlement | Merge into a nondefault target with an intended closure still open. The next supervisor report shows the follow-up even after owner settlement. |
| Abandoned claim | End an active reviewer, then time out a busy replacement. Surface both, require revocation before reassignment and deny current credit to a revoked reader. |
| Standalone loss | End the only owner with work open. The initiating user receives the outstanding decision without a second agent polling. |
| Shared account | Two unverified sessions or one resumed agent cannot fill two openings. Two independently verified eligible agents on that account can. An author cannot approve their own patch. |
| Lost coverage | Remove a review coordinator while two supervisors respond. Exactly one assignment succeeds per opening. The other sees the current owner. |
| Specialist reuse | One reviewer serves two PRs across compaction. Correct guidance and findings reach each. A new area adds coverage. Closing one PR leaves the other active. |
| Sensitive change | One reader approved, one active and one needed all appear together. A reviewer edit requires another qualified reader. Final cold read starts fresh only after fixes. |
| Contended landing | An overlapping pair and an isolated PR share a target. Avoid premature CI on the dependent change. Only one merge proceeds. A lost reply cannot cause a second merge. |
| Validation | A verified matching broker result avoids a redundant suite. Wrong head or environment cannot satisfy it. Required hosted checks still run. |
| No watcher | Stop all waits with a scope open. Coverage loss reaches its supervisor without a manual report. |
| Review budget | Three rules request the same final read. Run one. A third automatic cold attempt stops for a decision with approval still pending. |
| Moving target | A docs-only predecessor preserves scoped auth results. A changed RPC dependency invalidates them. Required hosted reruns remain mandatory. |
| Failed front | Fail the first candidate's CI. An independent successor proceeds while a dependent successor stays queued. |
| Intervention | Repeated rereads and CI invalidations surface to the director with affected PRs. A scoped ruling changes affected recommendations only. |

Compare repeated matched runs with ordinary agent tools under the same models,
review requirements, CI and task complexity. Include failed attempts, all agents,
supervisor turns, paid keepalives, recovery and cleanup. Report calls, tokens and
cost, elapsed time to merge, interventions and missed obligations. For simple work
require lower median total model effort measured by tokens and no slower median
landing, with no loss of required evidence or reliability. At scale replay the same backlog with the same
capacity and issue acceptance criteria. Require at least as many resolved issues
per hour, no higher cost per resolution and no greater maximum stalled age, with
a strict improvement in at least one measure. Count unfinished work at cutoff. A faster director alone does not establish a win.

## Alternatives considered

The lowest-cost alternative is ordinary forge tools with only scoped reporting
and watch. Include it as a benchmark arm. Prefer it wherever the proposed actions
add no measurable benefit in effort, correctness or coordination.

A separate agent for every responsibility increases handoffs on small work.
A single linear PR status hides parallel obligations. Event-only monitoring loses
old work. A fresh reader for every correction discards useful context, while
reusing everyone removes independent cold assessment. Running every expensive
check immediately spends budget on revisions already expected to change.
The design keeps each of these choices available where it serves a specific need.
