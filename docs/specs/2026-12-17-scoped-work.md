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

A three-lane fleet director reported about six director calls and a separate
merger session per landing across 59 merges. A mistaken brief required a deploy
check on an unaffected PR. A blocking question delayed unrelated decisions for
four hours. These observations motivate measuring supervisor work as well as
time spent by the owner.

**Every instructed command must perform useful work, inform a decision or wait for
actionable work.** Agents should spend their judgment on scope, code, risk and tradeoffs.

## 1. Architectural map

**AOS advises. It never makes its own coordination state a condition of doing
work.** A fleet reported a complete work stoppage after a state error. Losing
coordination may cost another turn or duplicate an assignment. It must never
force agents to repair state, obtain a seat or find a different tool to continue.

### Who decides what

| Question | Decision |
| --- | --- |
| Who should act next? | AOS recommends a participant and explains why. |
| Should I proceed despite a conflict? | The acting person or agent decides within their instructions. |
| Was the policy satisfied? | AOS reports the evidence it can verify, including gaps after an override. |
| Can the action actually execute? | Credentials, the host, GitHub and explicitly configured repository enforcement plugins control their own operations. |

No built-in AOS policy is a hard gate. Throughout this document, “required”
describes the evidence needed to report compliance. “Eligible” describes the
default scheduling choice. Neither restricts who can invoke a command. A seat is
a routing hint. A claim expresses intent. Neither grants nor removes permissions.

A repository that needs enforcement must arrange it explicitly. Name the enforcing
system in the output. A plugin can enforce rules on the paths it controls.
For guarantees across humans and other clients, enforce at the destination.
Never imply a hosted check exists simply because the board names a rule.

### One way through every AOS warning

- **Advice is the default.** Continue and include a short note for missing seats,
  stale assignments, absent supervisors, unverified attribution or a duplicate read.
  Reads, reports, comments and findings need no special recovery mode.
- **Material consequences warrant one decision.** For example, merging against a
  queue recommendation could waste an integration run. Show all known concerns
  together, the consequence and one exact command to proceed immediately with
  `--override "reason"`. Also give a concrete alternative to wait, inspect or correct.
  Never require a second confirmation, supervisor token or state repair.
- **An override applies to the requested action and its constituent steps.**
  It covers even a live lease, pause, hold, spending limit or missing AOS evidence.
  It works on the first invocation and with no board. It never clears a fleet-wide
  hold, changes policy for later work, invents approval or authorizes unrelated
  actions. Agents remain responsible for following user instructions.
- **Automation follows recommendations by default.** It can defer unattended
  work. Always expose the immediate action to an agent. No requirement to wait
  for a timeout, acknowledge mail or change a global setting.

```console
$ aos pr merge 203
Queue position 3 · platform merger preparing #201
Moving development now may invalidate #201's integration run.
Security 1/2 verified · one review missing from available records
Proceed  aos pr merge 203 --head a13be427aa9fe203dc346d113a3c3c6894fbce26 --override "Proceed despite queue and evidence gaps"
Wait     aos watch --pr 203
```

The reason above illustrates an operator's own judgment. Supply a truthful reason
at invocation. Never suggest a fact the tool has not verified. Report the actual
outcome separately, for example “Merged · security 1/2 verified · exception recorded”.
A user can override the recommendation, never the truth of a report.

If the destination refuses, show its reason and the available next step. Never
retry with elevated privileges or drop a requested precondition. If an action
lacks a target, show how to provide it directly. Missing inputs, unavailable
services and denied permissions are distinct from AOS recommendations.

### Operating with incomplete information

| Failure | Agent experience |
| --- | --- |
| Missing, corrupt, stale or contradictory fleet state | Use explicit issue or PR identifiers and current forge facts. Continue ordinary actions. Combine material uncertainty into one overridable warning. |
| Missing identity or policy | Supply available guidance, accept contributions and show unverified coverage. No enrollment or supervisor round trip. |
| Watch or routing unavailable | Return the scoped snapshot and an exact inspection command. Allow direct work and manual assignment. |
| Forge unreachable | Support local work and dated reports. Identify which remote outcomes are unknown. Never report a remote action as completed without evidence. |
| Audit storage unavailable | Perform the action anyway. Return a receipt with recording status and gaps. No retry of a successful action to repair the log. |

A failed board write cannot suppress a successful forge result. A board-only
change that cannot be saved must say so and provide a portable handoff the caller
can use directly. Once observations return, reconcile actual outcomes, including
outside changes, without replaying writes or inventing missing history.

### Work and information flow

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

A single owner can work directly from issues and PRs. A shared board records
plans, responsibilities, rulings and evidence across sessions. Use the repository's
trusted policy source outside the proposed change. Concurrent claims should
normally converge on one suggested assignee. If participants race, show both
attempts and recommend who continues. A duplicate is preferable to a stoppage.

### Responsibilities travel independently

| Responsibility | Small change | Busy fleet |
| --- | --- | --- |
| Delivery and PR scope | Owner | Owner accountable to a lane |
| Scheduling reviews | Owner | Optional review coordinator |
| Landing order and merge | Owner | Queue under director policy, optional merger |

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

A scheduler can extend, replace or release an assignment in one action.
Warn about possible overlapping edits and point out outstanding writes or
unpublished work. No proof of shutdown or separate revocation is necessary.
Keep late findings attached to their actual review scope. Never infer merge
failure from silence.

The delivery owner catches missing participants. A missing owner goes to the lane
lead, then director, skipping absent roles. In a standalone run the initiating
user is the final recipient. The overdue decision must survive the worker's exit
and appear on the initiating surface even when no other agent is watching. If
that surface cannot alert independently, disclose this before unattended work
and recommend a reachable supervisor. Work can continue without coverage.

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
On settlement, try to transfer outstanding follow-ups to a reachable
lane lead, director or initiating user with their original age and next action.
If nobody is reachable, flag the gap and return a handoff without delaying settlement.

No separate registration, supervisor binding, identity exports, protocol confirmation,
review planning calls, manual sync or cleanup turn. Show whether independence can be verified before dispatch. If the harness cannot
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
Warn about unintended closure and offer an override. Never silently close or reopen an issue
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
A retry normally resumes or returns the observed result. Check the destination
when a prior write might have succeeded. A stale receipt must never prevent a
deliberate repeat. Offer the same command with `--new` to start a distinct
attempt, even without stored history. Explain potential duplicate effects.
Combine `--new` and `--override "reason"` in one command when both apply.
An override alone never requests a duplicate. Preserve explicit targets and
preconditions on both paths.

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
   Detect cycles and surface them to the common supervisor. If saving fails,
   honor the deferral locally for this participant and decision. Show “local
   only” with the deadline and a ready-to-run watch command carrying the
   deferral if local persistence is unavailable. A changed decision or deadline
   ends suppression. Reports still show the work. Other participants and
   unrelated or urgent decisions remain unaffected.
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

### Decisions, holds and drain

A question awaiting judgment becomes a board decision with a responsible party,
affected scope, deadline and safe default. For example, “Retire stale participants?
Default no at 13:00 UTC.” The asker and supervisor continue unrelated work.
Silence cannot grant new permission. If no safe resolution exists, keep only
the affected work on hold and escalate the decision.

Parked work can have a review date days away. Show it once per summary window
and on explicit inspection. Suppress routine stall alarms for the parked action
until its condition changes or review comes due. Keep other obligations visible.

Every hold and pause, including a drain pause, has a finite review deadline.
Surface it to the responsible party or the enclosing scope on loss of coverage.
Expiry prompts reassessment and never silently resumes automation. Anyone may
lift the AOS hold or resume the scope with a reason, even if the original
participant is gone. Show the concrete recovery command, for example
`aos board resume --fleet --reason "Upgrade complete"`. Record it best effort.
An individual override leaves the wider hold intact. Explicit user instructions
and external restrictions still apply.

A scope owner can request a drain in one action, for example
`aos board drain --fleet --until 18:00Z`. Show the absolute cutoff and scope.

1. Suspend automatic admission of new work. Existing assignments and checks may finish and
   eligible queued changes may land until cutoff. Do not launch replacements.
2. At cutoff stop automated merges, park unfinished work with its owner, evidence,
   blockers and next step. Reconcile writes already in flight. An uncertain write
   remains an explicit exception, never a claim that the drain succeeded.
3. Settle inactive assignments together. Never require child cleanup for a supervisor to exit.
   Report live or uncertain participants separately. Expiry alone cannot prove exit.
   Release only the affected assignments of a shared specialist.
4. Pause the scope. Suspend automated wake schedules and starts. Keep explicit
   watches and reports working throughout, including `aos watch --pr 203`. Preserve
   exception alerts and list any external automation still able to act.
   `aos report --fleet` shows what remains and whether the fleet is quiescent.
   Explicit resume restores coverage and reassesses parked work and deadlines.

A drain guides automation. An explicit action can still proceed with an override.
Report work that continues during the drain and revise the observed drain status.
Expired descendants, missing evidence and unavailable supervisors never veto exit.

Settlement never deletes worktrees, branches or state. Cleanup is a separate choice.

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

Track warnings by cause, explicit overrides with reasons, repeated warnings and
observable actions taken despite advice. Record actor when known, scope, time,
evidence gaps and outcome on a best-effort basis. Keep private reasons local.
Distinguish observed outside actions from known overrides. Never guess motives
or treat incomplete logging as zero exceptions.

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

Routine classification and reclassification happen automatically, including
after fixes. Send any increase and its reason to the delivery owner even if a
different actor triggered it. Only ambiguities, exceptions and increases above a
configured escalation threshold need a supervisor decision. Trusted policy and
routing come from the target, never from proposed changes to those rules.

Example policy outcome for auth plus gateway plus security: one independent,
one auth, one gateway and two security readers, then **one** fresh full reader.
All three final requirements describe the same read. Show this total and the
rules behind it before dispatch. A repository can explicitly let an independent
security specialist cover the auth and ordinary requirements too. It still needs
two distinct security readers. Never infer permission to combine roles.

Bound automatic spending. Proposed defaults per PR are six distinct required
readers in a plan, three correction cycles and an initial cold read
plus one retry after an author correction. Before
exceeding any limit, stop automatic dispatch and ask the delivery supervisor or
initiating user to split the change, authorize a bounded extension or park it.
Keep the counts across reassignment and reordering. A carried result consumes
no attempt. Track target-induced repeat reads separately. After one automatic
target-induced retry, defer until integration stabilizes and ask for a bounded
decision before spending again. No limit waives a requirement.

### One decision used by report, watch and claim

1. Find the accountable scheduler. Prefer a specific delegated specialty within
   the lane, then the lane's review coordinator, then fleet review coverage,
   then delivery owner. For implementation use the delivery owner or assigning
   coordinator. Flag ambiguous delegations and suggest one scheduler. If coverage disappears,
   show the fallback to both scopes and transfer scheduling once.
2. Filter by role, specialization, model and effort policy, independence, capacity,
   availability and ability to receive the assignment. Credit for a cold read requires a fresh
   session with no prior participation. Do not recommend a returning specialist as a cold reader.
3. Among eligible work, honor dependencies, then priority, oldest ready time
   and PR number. Prefer the qualified previous participant for a correction,
   then area familiarity, lighter load, likely warm context and finally stable
   participant identity. Show busy, unavailable and unknown separately.
4. Recommend resume, route to an available participant, spawn with a precise brief,
   wait until a named condition, or escalate a qualification gap. No separate routing
   command is required. Recheck on acceptance. Show a concurrent assignment and allow an additional reader.
5. The work action supplies current scope, revision, relevant policy, previous
   findings (omit for cold reads), evidence and expected result. Reissue essential guidance after compaction,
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

Anyone able to publish can submit a review, including an unassigned reader.
Missing assignment data never prevents submitting the verdict. Evaluate credit
from verifiable scope, identity and contribution evidence. If an assignment
cannot be recovered, accept explicit revision and scope instead. Publish
unverified feedback as such. AOS can report “merged with unresolved findings”
without closing those findings or claiming the PR was signed off.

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
for this PR. Give them the requirements and full change without earlier findings or verdicts.
Apply any stronger separation required by policy. To count toward independent signoff, attribute the verdict
to the verified reader for the reviewed scope and revision. When identity,
contribution or freshness evidence is insufficient, leave that requirement open
and route to a verifiable reader. These guarantees depend on truthful harness
and contribution records. They cannot detect undisclosed collaboration.

### Completing a review

`aos pr review 203` suggests an opening and supplies its brief even without a claim. Publish
review start, findings, verdict and final signoff with revision and attribution.
Approval and change requests refer to the assignment if present, scope and revision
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
a fix. An author’s verdict on their own edits does not count as independent. Record the
change in participation and route the affected work for separate verification.
Repeated correction cycles should prompt a takeover or fresh full read recommendation.
Cold readers remain read-only. A cold finding reopens correction.
A substantive change
inside the cold requirement's scope requires another fresh full read. Outside
that scope apply the evidence rules below. Signoff follows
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
  I -->|Yes| J[Request merge from forge]
  I -->|No| K[Recommend missing work]
  K -->|Explicit override| J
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

### Routine landing takes one command

`aos pr merge 203` coordinates the ordinary path in one call. A short per-target
lease tells cooperating clients who is preparing to merge. Show its freshness,
queue position and expected cost of going ahead. The lease is advisory even
during an active merge. Offer immediate override alongside the option to queue.
No merger session, release handshake or supervisor approval is necessary.

AOS prepares the candidate, evaluates applicable checks and reuses or starts
validation on the ordinary path. An override skips starting or waiting for
AOS-recommended validation. Show pending or absent evidence and submit directly
to the forge. External checks still apply.

Recheck the head, target and evidence before submission. Pass the
expected PR head to the forge. This protects that head, not the target tip.
If it changes, show the new candidate and how to request a merge of that head.
Every printed merge retry, including an override, carries the full observed
head in the command itself. This preserves intent even if the board disappears.
An override never silently substitutes a different commit. On a deliberate
first-call override without an explicit head, pin the head observed at entry
and disclose any mismatch with review evidence.

If the target moves, recompute the candidate and report affected evidence.
Where the forge cannot guarantee the exact integrated result, disclose the risk
and offer the same override. Do not promise serialization across external clients.
Only an enforcing system can make a particular integration check mandatory.

Treat a human merge, another owner landing out of order and a simultaneous
target update as ordinary inputs. Refresh the queue, drop completed items,
check issue outcomes and report the evidence changes to affected scopes.
If a reply is lost, inspect the forge first. Return a confirmed result without
repeating it. If still uncertain, warn about duplicate effects and offer explicit
proceed and inspection commands. Never blindly resubmit automatically.

Default to a clean three-way merge against the current target. Validate the
resulting candidate without rewriting the PR branch. Bring forward only for
conflicts, an explicit integration requirement or a forge constraint. A repository
can require an up-to-date head. Show the extra validation cost of that choice.

### Apply landing policy to the candidate

Evaluate path conditions against the proposed change on the actual target,
including renames and resolutions. The trusted rule decides applicability.
Show, for example, `deploy check · not required (no matching paths)` or
`deploy check · required · passed on candidate c88e01f`. Incomplete path data
means unknown. A mistaken brief cannot require or waive a gate.

Trusted policy names accepted test runners or brokers. A self-reported pass
alone is unverified. Publish the suite, tested revision, integration base where
applicable, environment and verified result. Prefer matching trusted evidence
over paid optional CI. Always honor required forge checks.

- Directors can adjust priorities, early CI eligibility, timing and assignments by
  scoped board ruling. Show reason, scope, expiry and affected work before applying.
  Recompute recommendations and notify affected agents without a fleet-wide reread.
  A ruling cannot weaken externally enforced checks or retroactively invent evidence.

### Decide separately for every review requirement

At each change of head, target, scope or policy, compare the reviewed and current
change against the dependency boundary declared in trusted policy for that
requirement. Include shared contracts and other inputs outside the edited paths.
Compute the following effects automatically and show them in `aos pr status`.
Where effects overlap, combine the affected scopes and apply the strongest
requirement. Never let an unchanged patch mask a relevant base change.

| Change | Default review action |
| --- | --- |
| Same patch and unaffected context | Carry valid verdicts. No reader turn. |
| Base moved inside the boundary | Route the affected base delta and its interaction with the PR to a qualified returning reader. Retain cold approval unless the boundary is cold-sensitive. |
| Conflict resolution | Isolate the resolution and affected behavior for independent delta review. Only a verified mechanical resolution explicitly permitted by policy is exempt. |
| Author change | Route the affected delta to previous qualified readers. Repeat a required cold read in full if its scope is affected. |

A narrow delta requires a verified comparison. A patch fingerprint alone cannot
establish equivalence. When a boundary is unspecified, default to the whole tree.
For a changed base ask for focused assessment of the base delta first. Require
a full review only if the affected scope cannot be isolated or policy requires
one. For cold requirements with unknown dependencies, treat an unresolved
interaction as cold-sensitive. A repository may declare a narrower boundary.

A permitted mechanical resolution, such as reproducible regeneration from
unchanged inputs, does not make the merger an author. A filename alone cannot
prove this. Treat uncertain edits as contributions. A substantive rebase inside
a cold-sensitive scope requires a fresh full read.

When a stacked predecessor lands, retarget its dependent to the intended target
when requested and permitted by the forge. Compare only the dependent patch after accounting for the landed
predecessor, including squash merges. If equivalence is uncertain, identify the
unmatched changes for review. Never carry by ancestry alone.

A numbered specialist ruling may satisfy its named requirement when issued by
an authorized specialist for that scope. Apply the same comparison and any
expiry or revocation. A handoff or policy wording edit alone has no effect.
Compare effective rules. Preserve unchanged requirements and explain differences,
for example `security 2/2 carried · same patch a13be42 → c88e01f`.

### Which results survive a moving target?

Use the scope of each result. Trusted policy identifies the inputs that matter
before the work runs. Missing proof invalidates only the result in question.

| Evidence | Reuse rule |
| --- | --- |
| Review of a proposed change | Same reviewed diff including paths, modes and content, unchanged review requirements and unchanged relevant base context. Apply the per-requirement decisions above. |
| Scoped test | Same verified suite, environment, configuration and complete declared inputs including dependencies. Without a trusted input boundary require the same tested tree. |
| Integration test | Same resulting integrated tree and test conditions. If policy requires an exact head or base, those must match too. |
| Hosted required check | The forge accepts it for this candidate under the current target rules. |

For example, a documentation merge outside a trusted auth dependency boundary
can preserve auth review and unit results. A change to a shared RPC contract
inside that boundary requires reassessment even if no PR files overlap. With
unknown test inputs, require the same tested tree. Show the reason per result.
Never substitute a locally equivalent result for a required hosted rerun.

### Keep the target moving

Coordinate final writes by default. No candidate owns the target
while awaiting review or tests. A failed front candidate leaves the eligible set,
retains its age and goes back to the responsible participant. A stalled check
reaches its deadline and escalates. Reconsider independent successors immediately.
An explicit dependency or strict ordering holds only the affected successors.
An uncertain merge defers automatic landing on that target. Explicit overrides remain available.

By default prepare one expensive integration candidate per target at a time.
Directors may allow a bounded lookahead for independent candidates or test an
anticipated result including predecessors. Discard only predictions whose inputs
changed. When the forge restarts a mandatory suite after every base change, show
the resulting throughput limit and avoid buying speculative runs it cannot accept.
Group related issues before review. Combining separately approved PRs into a
single merge is outside this design.

## 7. Design tests

For every proposed action, repeat the ordinary scenario with no seat, a stale
seat, contradictory assignments and an unreadable board. With the same explicit
inputs and external permissions, the action remains available directly or with
one override. No operator intervention, repair or alternate CLI is needed.

The following scenarios judge the proposed experience regardless of implementation.

| Scenario | Passing observation |
| --- | --- |
| Whole fleet state lost | With the forge available, create, comment, review and request merge using explicit targets. No binding or repair. Unknown results stay unknown. |
| Conflicting advice | Combine a live lease, stale hold, missing review and failed audit write. One override reaches the forge. Report the evidence gap and unsaved receipt. No duplicate write. |
| External refusal | Repeat with a required hosted check failing or an enforcement plugin refusing. Name the source. Never claim success or bypass the external decision. |
| Delayed override | Warn on head A, lose the board and push B. The printed override still names A. Never merge B on that request. Show a fresh command for B and its evidence gaps. |
| Outside merge | Move the target by hand while landing is pending. Reassess affected candidates and avoid duplicate merges, with no queue repair. |
| Orphaned pause | End the participant who paused a lane. A different participant can inspect, watch, override one action or resume with a reason. No supervisor handoff is necessary. |
| Unsaved deferral | Disable board and local writes. The supplied watch command waits past the unchanged decision, wakes on unrelated urgent work and surfaces the decision again at its deadline. |
| Deliberate repeat | Inject a stale publication receipt. An ordinary retry checks the destination. An explicit new attempt reaches it without editing history. |
| Pending validation | With a recommended suite still running, an override reaches the forge immediately. Hosted protections remain effective. |
| Exit during pause | A supervisor with active descendants settles without permission or deletion. Outstanding work remains visible wherever records survive. |
| Ordinary PR | Owner implements, one independent reader approves, owner merges. No administrative turns, duplicate tests or manual completion signal. |
| Multiple issues | A batch spans two PRs. Only explicit closures are intended. An unexpected closing link is flagged before merge and open intended closures remain visible afterwards. |
| Missed wake | Drop the ready event, restart the watcher and replace the coordinator. The next report finds the old PR with original age. Watch surfaces it without another PR event. |
| Deferral | No duplicate wakes during a deliberate wait. Either predecessor completion or deadline restores attention. A stuck predecessor cannot hide its dependents indefinitely. |
| Lost result | Discard a watch result and rearm in the same session. The decision returns. After assignment or deferral it no longer returns as unhandled. |
| Stale verdict | Move the head or replace the reader mid-read. A late approval cannot satisfy the new opening. |
| Owner settlement | Merge into a nondefault target with an intended closure still open. The next supervisor report shows the follow-up even after owner settlement. |
| Abandoned claim | End an active reviewer, then time out a busy replacement. Surface both, allow direct reassignment and keep late findings on the earlier scope. |
| Standalone loss | End the only owner with work open. The initiating user receives the outstanding decision without a second agent polling. |
| Shared account | Two unverified sessions or one resumed agent cannot fill two openings. Two independently verified eligible agents on that account can. An author’s approval cannot fill an independent opening. |
| Lost coverage | Remove a review coordinator while two supervisors respond. Normally recommend one assignment. Surface duplicates without stopping either participant. |
| Specialist reuse | One reviewer serves two PRs across compaction. Correct guidance and findings reach each. A new area adds coverage. Closing one PR leaves the other active. |
| Sensitive change | One reader approved, one active and one needed all appear together. A reviewer edit requires another qualified reader. Final cold read starts fresh only after fixes. |
| Contended landing | An overlapping pair and an isolated PR share a target. Avoid premature CI on the dependent change. Ordinary clients take turns. A lost reply causes no automatic duplicate. |
| Validation | A verified matching broker result avoids a redundant suite. Wrong head or environment cannot satisfy it. Required hosted checks still run. |
| No watcher | Stop all waits with a scope open. Coverage loss reaches its supervisor without a manual report. |
| Review budget | Three rules request the same final read. Run one. A third cold attempt following another author fix stops for a decision with approval still pending. |
| Moving target | A docs-only predecessor preserves scoped auth results. A changed RPC dependency invalidates them. Required hosted reruns remain mandatory. |
| Failed front | Fail the first candidate's CI. An independent successor proceeds while a dependent successor stays queued. |
| Carry | With two security approvals and one cold approval, rebase over unrelated docs outside declared boundaries. Zero reads. Move one shared boundary requiring one delta and no cold renewal. Exactly one delta, zero full reads. |
| Stack and ruling | Retarget after a squash with verified equivalent dependent changes. Keep the numbered ruling and approvals. A changed contract reopens only affected requirements. |
| Deploy gate | An unmatched path costs zero deploy runs even if the brief asks for one. A match runs once. Reuse after unrelated target movement only for a scoped check with verified unchanged inputs. |
| Lost enqueue | Drop the enqueue signal. The landing coordinator discovers the PR by its next scheduled evaluation without a manual queue inspection. |
| Parked decision | A four-hour question delays no unrelated classifications. A parked PR produces no repeated stall wakes. A raised class reaches its delivery owner. |
| Drain | One scope action settles 100 confirmed ended descendants with expired claims. One uncertain writer remains visible and prevents a clean drain. No branches, worktrees or state are deleted. |
| Forge cost | For three lanes and ten unchanged open PRs over an idle hour, target at most 500 fleet monitoring requests. Ten observers must cost no more forge calls than one observing the same scope. |
| Intervention | Repeated rereads and CI invalidations surface to the director with affected PRs. A scoped ruling changes affected recommendations only. |

Report full rereads by cause (author change, integration, policy or handoff),
hosted CI runs and supervisor turns per merged PR, and maximum age of a ready
PR awaiting review. In the three-PR example with no failures, one required
candidate suite and no compulsory head refresh, expect three runs total and
zero full rereads caused solely by queue movement.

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

A hosted queue can provide ordering where available, but repositories without
that feature still need coordinated landing.

A separate agent for every responsibility increases handoffs on small work.
A single linear PR status hides parallel obligations. Event-only monitoring loses
old work. A fresh reader for every correction discards useful context, while
reusing everyone removes independent cold assessment. Running every expensive
check immediately spends budget on revisions already expected to change.
The design keeps each of these choices available where it serves a specific need.
