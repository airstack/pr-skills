# AOS design proposal · Coordinating work from issue to merge

**Status:** Accepted

**Issues:** #326 (tracking)

**Tag:** Unscheduled

## Summary

**Observe and attribute by default. Advise when useful. Never obstruct work.**

An agent should be able to pick up a set of issues, implement the change, get the right
review and merge it with less effort than doing the same work unaided. At fleet scale,
a director should be able to answer **what needs attention, who can act and what is
costing us time** without reconstructing dozens of conversations.

This is a standalone architecture and workflow design. Command examples illustrate
the proposed agent experience. A separate implementation spec will cover how to
build it, what to reuse and how to transition. No release or implementation is implied.

### Why this matters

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
Ordinary hooks and bundled plugins follow the same advisory rules as core.
Only a repository's explicit choice of a custom enforcing plugin may introduce
a local refusal. Identify it as repository policy and show its recovery procedure.
It cannot be enabled implicitly by a fleet record or missing configuration.
For guarantees across humans and other clients, enforce at the destination.
Never imply a hosted check exists simply because the board names a rule.

### One way through every AOS warning

- **Advice is the default.** Continue and include a short note for missing seats,
  stale assignments, absent supervisors, unverified attribution or a duplicate read.
  Reads, reports, comments and findings need no special recovery mode.
- **Ask once** when repeating an uncertain external
  write, acting against an explicit hold or pause, or submitting a merge ahead of
  known queue order, pending checks or a known unmet requirement. Missing local
  records alone call for advice. Show all known concerns
  together, the consequence and one exact command to proceed immediately with
  `--override "reason"`. Also give a concrete alternative to wait, inspect or correct.
  Lead with the recommended action. For deliberate holds follow §3 instead
  of printing a bypass. Never require a second confirmation or state repair.
- **An override applies to the requested action and its constituent steps.**
  It covers a live lease, pause, hold or missing AOS evidence.
  It works on the first invocation and with no board. It never clears a fleet-wide
  hold, changes policy for later work, invents approval or authorizes unrelated
  actions. Agents remain responsible for following user instructions.
- **Automation follows recommendations by default.** It can defer unattended
  work. Agents can act without waiting for a timeout, acknowledging mail or
  changing a global setting. An override never grants permission to spend.

```console
$ aos pr merge 203
Queue position 3 · platform merger preparing #201
Moving development now may invalidate #201's integration run.
Security 1/2 verified · second required review still pending
Wait     aos watch --pr 203
Proceed  aos pr merge 203 --repo example/app --target development --head a13be427aa9fe203dc346d113a3c3c6894fbce26 --override "<your reason>"
```

The caller supplies the reason. Always show the concerns encountered, even
on a first-call override. Record the reason and affected checks on the private
board for the supervisor's next report. If unavailable, retain a local receipt
where possible. On the public landing record include only an exception marker,
revision and evidence status, never private reasons or hold text. Reporting
failure cannot veto the action. Overrides never change the evidence itself.

If the destination refuses, show its reason and the available next step. Never
retry with elevated privileges or drop a requested precondition. If an action
lacks a target, show how to provide it directly. Missing inputs, unavailable
services and denied permissions are distinct from AOS recommendations.

### Operating with incomplete information

| Failure | Agent experience |
| --- | --- |
| Missing, corrupt, stale or contradictory fleet state | Use explicit issue or PR identifiers and current forge facts. Continue ordinary actions with an inline note. Missing records alone never require an override. |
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

The forge establishes observable facts such as the PR head, comments, checks and merge.
The board establishes who is responsible and which decisions apply. AOS distinguishes
observations, policy requirements and scheduling advice in its output. Missing or
outdated evidence is identified as such. A public comment alone cannot grant authority.

### Core and optional coordination

Core includes native command passthrough, events, issue and PR work, policy,
evidence, report and watch.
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

A cross-lane PR has one delivery owner. All contributing lanes see relevant
dependencies and progress. The owner schedules reviews unless a coordinator
takes that work. No delegation hierarchy needs to be configured.

### When a participant disappears

Every assignment, including delivery ownership, has a visible progress deadline.
A new revision, finding, verdict or test milestone renews it automatically.
If the harness reports an active run at first expiry during a silent read,
extend once and report the delay. An open thread alone does not establish
liveness. When status is unknown, report uncertainty before replacing anyone.
Repeated silence calls for inspection before recommending duplicate work.
A confirmed session end or a missed extended deadline surfaces unfinished work
to the scheduler, even when the last observed state was active. A timeout alone cannot prove shutdown.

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
Need  1 regular review · no conflicting predecessor
Owner  Ask an available reviewer to run aos pr review 203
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

Start from the work brief. No registration, binding, identity exports,
protocol confirmation, planning calls, manual sync or cleanup turn. Use
available context for attribution. A missing harness identity never requires
an agent turn to establish it before a read.

The owner runs create, ready and merge. The reader runs review and approve.
Budget five workflow calls plus one background watch if needed. This assumes
one available reviewer, reusable test results and no outstanding hosted checks
at merge. Count native commands, harness calls, tests and any additional waits
in the end-to-end benchmark. Wrapping a Git call does not make it free.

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
for issue association. Default to reference intent. Move explicitly named issues
between sets, preserve unrelated prose and leave ambiguous manual links intact.
If both flags name the same issue, use reference intent and report the ambiguity.

Create, ready, merge and `aos pr issues 203` show title, target, intended groups,
observed closing relationships and current issue states. Distinguish unknown from
empty. No link confirmation step. At merge, call out unexpected effects inline,
for example “#105 may also close through a manual link.” Continue without an
override for that warning alone. Report actual closures afterwards. Never silently
close or reopen an issue to make the report match.

### The tools agents reach for

| Command family | Work |
| --- | --- |
| `aos git` and `aos gh` | Run native commands with automatic observation, attribution and optional account selection |
| `aos issue` | Find, inspect, triage, group and claim issues |
| `aos pr` | Create, inspect, link, claim, publish, review, validate and merge |
| `aos board` | Prioritize, delegate, defer, set policy within bounds and inspect queues |
| `aos report` | Show current obligations, capacity and operating costs |
| `aos watch` | Wait in the background for work in the same scope |
| `aos test-broker publish` | Optional plugin command to attach matching test runs |
| `aos message` | Ask for judgment or communicate information outside a work transition |

Composite actions include the underlying checks and public updates. Keep granular
actions available for exceptions. Return the outcome, affected work, evidence and
one concrete next action per decision, including who should take it. Render real
commands with identifiers filled in. Infer the current PR only when unambiguous.
For composite AOS actions, a retry normally resumes or returns the observed result. Check the destination
when a prior write might have succeeded. A stale receipt must never prevent a
deliberate repeat. Offer the same command with `--new` to start a distinct
attempt, even without stored history. Explain potential duplicate effects.
Combine `--new` and `--override "reason"` in one command when both apply.
An override alone never requests a duplicate. Preserve explicit targets and
preconditions on both paths.

### Native commands

Give every installed skill the same short instruction, including in a repository
with one account.

> Use the checkout root’s `.aos-pr-skills/aos git` and `.aos-pr-skills/aos gh`
> even from subdirectories. Fall back directly only for known non-launch with
> the intended account. After an uncertain write, inspect before retrying.

Resolve the launcher from the current worktree root while preserving the
caller’s directory. Setup guidance should show how to authorize the same
specific wrapped commands as their native counterparts under harness rules.
Never recommend blanket permission for the launcher.

The wrappers pass through all arguments after the tool name, including native
help, aliases and flags that resemble AOS flags. Preserve the working directory,
stdin, stdout, stderr, interactive prompts, exit status and signal behavior.
Do not parse output to infer an action, add confirmations, retry a native write
or print an AOS receipt into a pipeline. Guidance and overrides in §1 apply to
AOS workflow actions. A native invocation keeps its native semantics.

Supply the account environment and automatic attribution where supported.
If optional preparation fails before launch, run the real command once with
the intended identity. If account selection fails, show the explicit way to
use the current account. Never silently substitute credentials. After possible
execution, never run the command again on the caller's behalf.

Keep native executables directly accessible. PATH shims are deferred beyond
0.9.0. Any future repository opt-in must show both the preferred command and
the resolved native path, even if AOS cannot start. Wrapped tools and their
children must reach the real executables without recursion.

Native equivalence compares calls using the same account and environment.
Automatic attribution is the only intended commit-message change. Preserve
repository hooks and prior authorship. Skip injection for unchanged-message
amends, cherry-picks or incompatible hooks when known. If a hook rejects a
commit, return its result once. Offer a retry without optional attribution
after confirming no commit was created. Never bypass the repository hook.

### What the activity report can tell us

Record native invocations and higher-level actions by default, even without a
seat, active PR or shared board. A supervisor should be able to distinguish a
failed push from a stalled reviewer without asking the agent to reconstruct it.

```text
#203 · Recent activity
14:02  implementer  git commit  exit 0    84 ms
14:02  implementer  git push    exit 1   1.2 s
14:04  implementer  git push    exit 0   1.1 s
14:05  reviewer     git diff    exit 0    32 ms
14:08  reviewer     pr approve  published on dd56ae1
```

- Record a start and, when observed, a matching completion with elapsed time,
  exit code or terminating signal. Include the operation and available role,
  participant, issue and PR context. Mark unknowns explicitly.
- Relate nested calls to their originating action. Reports distinguish one
  agent request from the tools it ran. Command success alone proves neither
  that a remote change landed nor that a reader examined the diff.
- Keep events private by default. Record only recognized, safe structured
  fields. Never copy raw arguments, environment, stdin, output, credentials,
  message bodies or override reasons into command events. For unknown commands
  record only the tool and safe context. Public attribution follows §5.
- Observation is best effort. Missing completion means unknown. Logging failure
  cannot delay execution waiting for recovery, change the native result or
  trigger a retry. Surface known gaps in reports. Direct native calls may be
  invisible. Recover observable forge outcomes without inventing activity.

### Forge boundary

Ship GitHub as the first implementation of a small internal library. Bundled
commands and plugins use the same forge interface. Keep GitHub API calls,
`gh` invocation and parsing, pagination, credentials and error translation
inside the adapter. Git stays provider-neutral. The explicit `aos gh` route
passes through to the native tool. Repository plugins may opt into
provider-specific operations without expanding the common interface.

| Adapter responsibility | AOS responsibility |
| --- | --- |
| Issues, PRs and links | Batching, ownership and priority |
| Comments and reviews | AOS tag format, attribution and review requirements |
| Hosted CI | Aggregate test evidence and explain gaps |
| Identity and merge | Choose the logical account, schedule landing and supply the expected head |

The GitHub adapter’s CI component reads check runs,
commit statuses, required checks, workflow runs, jobs and rerun attempts.
Only an explicit command or a repository automation plugin can request
dispatch or rerun. Report, watch, test reads and landing never initiate them.
Return only what callers
use, including source, stable identity, revision, candidate when known,
attempt, outcome, required status when known and a link. Expose unsupported
capabilities and unavailable data explicitly.

Return the expected required checks for the target separately from observed
runs. If discovery is unavailable, required coverage is unknown. After a lost
dispatch or rerun reply, inspect the forge before retrying. If still uncertain,
report the uncertainty and leave any repeat to an explicit decision.

Keep test aggregation provider-independent. A future GitLab
adapter should be able to map merge requests, approvals and pipelines by
implementing the same operations and registering the adapter. Review policy,
scheduling, reports, test aggregation and ordinary skills stay unchanged.
Defer a public adapter SDK and dynamic discovery until another provider needs them.

### One account by default, optional accounts by role

With no mapping use the caller's existing identity. No seat or special setup is
needed. With one shared account, the author field cannot distinguish a
runner from another agent. Treat a test tag as a claim. Workflows needing
independent verification can use a hosted check or a plugin signature.

A repository can map roles to logical accounts in its project config.
Illustrative configuration:

```json
{
  "forge": {
    "provider": "github",
    "accounts": {
      "default": "fleet",
      "roles": {
        "pr-owner": "builder",
        "pr-implementer": "builder",
        "pr-reviewer": "reader",
        "pr-security-reviewer": "security",
        "pr-merger": "lander"
      }
    }
  }
}
```

Use the same selection for native wrappers and higher-level actions. Resolve
the acting role's mapping, then the configured default for unmapped roles,
then the existing identity when no default exists. A deferred operation keeps
its intended acting role. Never borrow a merger's account just because the
requested action is a merge. Show the effective account in the action receipt
or on inspection. Keep credentials outside tracked configuration and logs.

Only a trusted launch context can select a role account. A claim, assignment,
skill, requested verb, inherited role variable or parent session cannot select
one. Without a trusted role use the configured nonprivileged default, otherwise
the caller's existing account. Never silently substitute a different account
for a known mapping. Explicit `aos --account current gh …` or the equivalent
Git or PR action uses existing credentials. Machine-local credential managers
resolve logical accounts.

Use the repository's trusted default branch for policy, plugins, account
mappings and disclosure settings unless the repository explicitly trusts a
different integration branch. Targeting a branch does not make it trusted.
For a stack, compare code against the actual parent but never load policy
or plugin code from an untrusted parent. Ignore proposed and working-tree
edits. If the trusted copy is unavailable, report the gap. Never select new
credentials, expose optional metadata or infer approval from untrusted data.
Keep inspection and explicit current-account actions available.

Account selection is per invocation. Distinguish commit author and committer,
remote Git authentication and forge API identity. Respect explicit authorship
and preserve original authors on history edits. A role can supply commit defaults.
Selecting an API account alone cannot promise a matching push identity. Report
unsupported transports or missing configured accounts with a direct remedy.
Never silently publish under an unintended account or switch shared login state.

Routing is a convenience. A role declaration cannot grant credential access.
Use trusted configuration outside the proposed change. Never expose a privileged
credential to an untrusted checkout through automatic role selection. A repo
needing real isolation provides separate credential boundaries and forge rules.
Two readers using one account can produce two attributed AOS verdicts but
cannot thereby satisfy a forge requirement for two different approving accounts.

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

Show each open obligation’s responsible party or coverage gap, actionable age,
last meaningful progress, next decision or waiting condition and next evaluation.
A status query, restart, failed dispatch or handoff cannot reset its age.
Urgent and oldest stalled decisions come first. Show omitted counts and an exact
continuation command. New arrivals cannot indefinitely hide older work.

1. Start with the same outstanding work as report. Return new or changed
   decisions, including older work missed by the current participant.
2. Running `aos watch` again means “keep waiting”. No acknowledgment, reason,
   deferral or board write is necessary. Suppress unchanged decisions already
   delivered to this harness session until a change or reminder. No seat lookup.
   Reports always show them. Rearming never resets age or escalation.
   Without a session key, return an exact rearm command such as
   `aos watch --pr 203 --after w7q3`. The supplied cursor suppresses only
   the decisions just shown in that scope until change or reminder. No identity
   setup or acknowledgment. A lost cursor permits redelivery.
3. Redeliver a known lost result on the next watch. If delivery is uncertain,
   surface it by the existing progress deadline. A fresh participant sees all
   outstanding decisions. Never spin through model turns on identical results.
4. Reassess periodically even without events. Batch routine arrivals and surface
   urgent changes immediately. An optional explicit deferral can name a condition
   or time. Supply a finite default reminder and reconsider on either trigger.
   If the board cannot save it, honor it locally and disclose the limited scope.
   With no local storage, offer a single wait command carrying that reminder.
5. Surface stalled work to its supervisor, then the director or initiating user.
   Distinguish known inactivity from unavailable observations. A wait never
   requires a separate action to prove progress.

Report and active watch are core. Independent fleet monitoring is optional.
For unattended guarantees, a monitoring service and a reachable alert surface
must cover the scope. They report lost coverage and overdue decisions even
when no agent is waiting. Without either, disclose the gap at startup and
rediscover missed work at the next report or watch. Never promise a timed
rescue in that mode.

Use common defaults for stall checks, reminders and summaries. Show the next
evaluation time. Add tuning only when observed costs justify it. Scope takeover
and watcher recovery re-evaluate existing work.
Successful completion ends a dedicated wait without a model turn where supported.
If wake delivery is unavailable, return the affected scope and a bounded fallback
inspection plan. Adding observers of the same work should not multiply forge
requests. Measure requests at fixed activity with one and many observers.
Never occupy the conversation with a foreground wait loop.

### Decisions, holds and drain

A question awaiting judgment becomes a board decision with a responsible party,
affected scope, deadline and safe default. For example, “Retire stale participants?
Default no at 13:00 UTC.” The asker and supervisor continue unrelated work.
Silence leaves the stated default in effect. If no safe resolution exists, keep only
the affected work on hold and escalate the decision.

Parked work can have a review date days away. Show it once per summary window
and on explicit inspection. Suppress routine stall alarms for the parked action
until its condition changes or review comes due. Keep other obligations visible.

Every hold and pause, including a drain pause, has a finite review deadline.
Surface it to the responsible party or the enclosing scope on loss of coverage.
Show who set it, when, the affected actions, the stated condition and whether
it reflects a user instruction. Recommend contacting the setter first, or the
initiating user if the setter is gone. Never print a one-click bypass for a
deliberate freeze. AOS permits explicit overrides and reasoned resume without
the original session, but neither supersedes user instructions. A single
exception leaves the wider pause intact. Expiry prompts review, never resume.

```text
Paused by initiating user · fleet · until upgrade confirmed
Affected  automated dispatch, publication, validation starts and landing
Next      Ask the initiating user to confirm completion before resuming.
```

Suspend those automatic actions during a pause. If an existing fleet loses
its board and pause status is unknown, alert its supervisor immediately and
retry inspection by the next monitoring interval. Restore automation when
the board confirms no pause. During a prolonged outage, show the last known
pause, setter and condition, or explicitly mark them unknown. Recommend checking
with the setter before an explicit resume. Show which processes received a
resume decision. Never imply fleet-wide recovery when only local recovery
succeeded. Keep inspection, alerts and explicit actions available. A standalone
owner with no shared board needs no board recovery.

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

Provide scheduled summaries and early warnings for stalls. Count each extra
full read or CI rerun for an already assessed change by cause. Report these
as metrics with no fixed intervention threshold. Include the reporting window, trend, affected PRs and likely intervention.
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
evidence gaps and outcome on a best-effort basis. Keep reasons private to the fleet.
Distinguish observed outside actions from known overrides. Never guess motives
or treat incomplete logging as zero exceptions.

## 4. Routing by area and capability

A role says what the agent does. A named profile supplies area knowledge, model
constraints and role-specific reads. Start with ordinary skills plus short repository
references. Select a distinct skill when behavior differs, such as a security review.
Keep profile and skill separately visible. No new skill per directory is required.

A repository can start with the ordinary workflow and a short guide. Use
simple path or label matches for predictable routing. Express judgment calls
in the guide and put custom computations in a repository plugin. The table
illustrates possible outcomes, not a list of required settings.

| Match | Implementation | Review | Final requirement |
| --- | --- | --- | --- |
| Ordinary change | Owner or available implementer | One collaborative reviewer | None extra |
| Auth paths | Auth guide | Auth specialist | Final security review |
| Gateway paths | Gateway guide | Gateway specialist | None extra |
| Security label | Secure change guide | Regular review | Final security review |

Evaluate trusted policy against linked issues, labels, target and changed paths,
including both sides of renames. Before code exists, route from scope and likely
area. Re-evaluate automatically on meaningful change using trusted target
policy. Show the owner any increase and why. Only unresolved judgment calls
need escalation. Missing inputs leave coverage uncertain.

**Share coverage by default.** One reader covers every compatible requirement
they are qualified for and actually reviewed. Combine relevant guidance in the
brief. Take the highest requested count for repeated requirements. A reader
counts once per requirement, even after multiple attempts. A repository can
explicitly require separation. A fresh final phase always remains separate.

When security review applies, default to a high-effort, fresh, full security
read as the final review after ordinary corrections. Policy can change effort,
timing and count. Early security advice is welcome. The adviser cannot double
as the fresh final reader. Route a cold request to whoever can launch a fresh
session. No persistent review coordinator is necessary.

For auth plus gateway plus security, a qualified collaborative reviewer can
cover both areas, followed by one fresh security reader. A stricter repository
may require two distinct regular security specialists and one final cold
reader. A covers auth, B covers gateway and C performs the fresh full review.

Show the smallest feasible plan and any missing qualifications on ready. Add
a reader only for uncovered work or explicit separation. If gateway appears
after A's approval, ask a qualified returning reader for the missing scope.
Never infer that an earlier verdict covered code its author did not review.

**Cost signals never stop dispatch.** Report unusually large plans, repeated
correction cycles and repeated cold reads with the cause and a recommendation.
Continue useful work without waiting for the supervisor. Carry counts across
handoffs. Distinguish target movement from author fixes and exclude carried
results from read counts. Do not relaunch identical work without new input.
Hard budgets belong to an external enforcer such as a repository plugin.

### Repository review hooks

A trusted repository plugin can answer two questions without replacing the
PR commands or the scheduler.

| Hook | Inputs | Result |
| --- | --- | --- |
| Review requirements | Proposed change, target, linked issues, labels and current requirements | Add or refine named requirements, relevant guidance and a reason, or leave the defaults alone |
| Review carry | One requirement, its earlier evidence, the reviewed and current changes and intervening target changes | Keep coverage, request a focused delta, request a fresh full read or report uncertainty, with the affected scope and reason |

These are first-class decisions. AOS supplies the same revision context to
each evaluation. Plugins can use repository libraries to interpret the actual
change. No custom match language or extra agent command is needed. Evaluate
on relevant changes and use the same result in ready, review briefs, report,
watch and landing. Reading a report never launches a reviewer or triggers CI.

Give each of these two evaluation hooks a finite time budget and a read-only
forge interface. A timeout follows the hook failure rule below. Record the
plugin name and version or revision with the decision. Publication hooks run
separately and can write comments.

For example, a repository plugin compares the public RPC contract before
and after a change. Reformatting the schema preserves the existing security
review. Adding an unauthenticated method requests a final cold security read.
A change to a dependent type can reopen just the gateway review. The owner sees
“Gateway delta requested by RPC policy · request type changed” with a command
to inspect the delta. Other approvals stand.

A decision applies only to its named requirement. Preserve the source verdict
and show which plugin changed its applicability. A plugin cannot fabricate a
reader or turn a failed test into a pass. Combine compatible requirements as
above. When recommendations disagree, show the reasons and recommend the more
thorough review for that scope. If a hook fails, report unknown coverage for
its scope, show the built-in recommendation and continue. Never silently report
a pass or dispatch a fleet-wide reread. Enforcement remains an explicit,
separate repository choice under §1.

### One decision used by report, watch and claim

1. Default to the delivery owner. A coordinator may take a review or a group
   of reviews. Prefer the first observed claim if coordinators overlap, warn
   once and allow reassignment. Fall back to the owner if coverage disappears.
   No supervisor lookup is needed to start implementation or review.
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

The default regular review is a collaborative peer read. Another participant
reads the original implementation and may improve it. The original author's
self-check alone is not a peer read. Show uncertain authorship inline without
an extra confirmation. Anyone able to publish can submit a review, including
an unassigned reader.
Use the supplied revision and scope even when no assignment can be recovered.
An unresolved review can coexist with a merged PR. Report both outcomes.

A PR can simultaneously need a reader, have an active reader and hold an approval.
Show a short headline with independent details. Labels can summarize useful facts
without encoding every combination.

```text
#203 · Security review in progress
Owner          platform-auth · implementation ready 18m
Review         auth and gateway approved · 1 reviewer correction
Final          security · cold · high effort · active
Signoff        pending
Tests          unit passed · test-broker · reported on a13be42
               integration deferred until landing
Hosted checks  awaiting required integration check
Integration    behind · likely overlap with #198
Landing        queued fourth · managed by platform merger
Attention      no action for owner
```

Track the required evidence separately from attempts to produce it. A reader
leaving does not erase an approval or satisfy an unfinished obligation.

- **Participation** can be self-review, peer, independent or cold.
  Specialization is a qualification that can constrain any participant.
- **Scope** can be full, delta since a known reviewed revision, conflict resolution or
  a targeted finding. A fresh cold reader examines the entire proposed change
  after ordinary findings clear, normally without rerunning tests.
- **Round** counts a distinct revision submitted for review. Parallel readers and
  a final cold phase on the same revision share a round. Count individual reads,
  correction cycles and distinct participants separately.

### Tests belong to the PR

Each PR has a test record alongside its review record. Track each suite
separately. A unit pass can coexist with a failed integration run and a
pending regression check. Show the same assessment in `aos pr status`,
review briefs, scoped reports and landing. Wake the responsible participant
when a result changes what they need to do.

| Question | What to report |
| --- | --- |
| What did we need? | Suite, scope and why it applies, including intentionally deferred work |
| What ran? | Provider, run and attempt, suite definition, environment, completion time and result |
| What was tested? | Repository, tested head, relevant inputs, and base and candidate tree for integration |
| Can we use it now? | Publisher, matching inputs, current coverage and reason for any gap |

Keep run outcome separate from current applicability. A passing run stays in
history after a new push even when it no longer covers the candidate. Distinguish
failed, pending, skipped, missing and unknown results. Never turn an absent
test into a pass or count the same run twice.

#### Publish a PR comment from the runner

The test-broker plugin owns `aos test-broker publish 203`. It resolves the PR
head through the adapter and queries the local broker for matching completed
runs. Report missing results without running tests. The same operation can run
from a repository test recipe or the hooks below. The plugin hands
one structured result per suite and attempt to the shared AOS comment writer,
which publishes through the forge adapter.

Prefer publishing from the runner on completion, including failures and runs
that finish after review starts. A runner can also post pending at start.
Hooks on `aos pr ready`, `aos pr approve` and `aos pr request-changes` backfill
missing results without starting tests. Other providers use the same writer
and reader. Always use the revision the runner actually tested.
Never relabel an older run with the current
head. No empty commit, branch push or change to the reviewed head is involved.

For example, a PR comment with optional attribution fields omitted looks like this.

```text
<!-- @aos action=test skill=pr-implementer agent=builder provider=test-broker repo=example/app pr=203 head=a13be420123456789abcdef0123456789abcdef0 suite=unit run=4821 attempt=1 started=2026-12-17T18:30:00Z result=passed total=1284 passed=1284 failed=0 skipped=0 v=2 -->
Unit tests passed · 1,284 passed · test-broker run 4821 · a13be42
```

Use the normal public attribution settings. Start the comment with one
structured tag line per retained result, followed by the readable summary. Encode field values so whitespace and comment delimiters cannot
break the tag. Include environment and input identifiers where relevant, plus
base and candidate tree for integration. Omit unavailable counts rather than
guessing. Keep private logs, paths and credentials out of comments.

Default to one editable comment per PR and provider from each publishing
account. Batch suites in one update to reduce watcher noise. Keep the latest
attempt per suite and test context for the current head plus a short history.
Trim history first. Indicate any omitted coverage explicitly.

Merge results by tested head, candidate, suite, environment, run and attempt.
Preserve unrelated suites. A pending record can advance to its final outcome.
Skip unchanged writes. Coordinate concurrent updates through the provider’s
publisher. After a lost reply or conflicting edit, reread and reconcile before
retrying. If the writer cannot confirm publication, show the gap and the exact
retry without interrupting the PR action.

Only update the publisher’s own report. Collapse identical duplicates from
the same publisher on read. Preserve distinct publishers and edit metadata.

```console
$ aos test-broker publish 203
#203 · unit · passed · reported on a13be42 · run 4821

$ aos pr tests 203
unit          passed  test-broker 4821 · 1,284 passed on a13be42
lint          passed  GitHub Actions · required
e2e           pending GitHub Actions · attempt 2
integration   missing test-broker 4802 · stale pass, target moved
Next  Run integration on the current candidate before landing.
```

#### One view of hosted CI and published tests

By default `aos pr tests 203` combines hosted CI from the forge adapter with
structured test comments from all providers. Resolve the PR head once for both
reads. Keep a broker pass and a failing hosted check visible side by side even
when their suite names match. Count a hosted job mirrored as a check once
when the adapter can establish the same identity, using the check as primary.
Show the latest attempt, including a pending rerun. Keep earlier revisions
in history. A head match alone cannot establish integration tree equivalence.

Use the same per-suite summary in JSON, PR status, scoped reports and landing
advice. After filtering, retain each source row and apply the first matching
rule to current evidence.

1. Any failure gives `failed`. Otherwise any active attempt gives `pending`.
2. An incomplete read or ambiguous result gives `unknown`.
3. An expected check with no matching run gives `missing` and appears as
   `required · not reported`. An empty selection also gives `missing`.
4. All passes give `passed`. Show skipped results separately and label a
   suite with only passes and skips, including at least one skip, `skipped`.

Show stale-only results as missing with a reason such as head or target
movement. Show pending age so an abandoned run is visible until superseded.
Map timed-out runs to failed, cancelled runs to unknown and neutral conclusions
to skipped. Keep the original conclusion available.

Always show coverage gaps alongside known results. Incomplete pagination,
permissions or rate limits leave the affected source’s coverage unknown.
An unknown required set prevents an all-clear for hosted coverage even if
all visible suites passed. A failed read never hides another source’s failure.
Reading never dispatches CI, waits for completion or contacts a test runner.

#### Read from GitHub alone

A workflow can parse the tag directly or use the shared reader with ordinary
PR read access. Neither path needs a broker connection, plugin, fleet or local
history. Supply the expected PR head from the job context and add
`--candidate "$CANDIDATE_TREE"` for integration.

```sh
aos pr tests 203 --source test-broker --head "$PR_HEAD_SHA" --suite unit --json
```

`--source` selects a provider ID. Reserve `hosted` for the adapter’s CI feed.
Plugin IDs such as `test-broker` select only that provider’s comments, even
without the plugin installed. This query needs no hosted CI access. In a
combined query from CI, show the calling check separately and exclude it
from the suite summary only when its exact identity is known. Keep its actual
required status visible. Resolve the check ID through the adapter using CI
run, attempt and job identity. Never guess from a job name.

Read all pages of PR comments. Parse only the leading block of test tags, never
quoted examples, display text or executable input. Match repository, PR,
full head and requested suite and candidate. Return versioned JSON per suite
with the reported result, counts, scope, attempt, comment link, forge author
and edit time. Show missing or stale coverage explicitly.

Within each provider, suite and test context, use the latest published run
by run start time, then the highest attempt for that run. A delayed repost of
an older pass cannot hide a newer pending or failed attempt. Report unknown
for conflicting terminal results, ambiguous ordering, malformed relevant
records or incomplete reads. Never fall back to an older pass in those cases.

The tag records a claim. Comments can be edited or deleted, and an unpublished
rerun is invisible. AOS provides no authenticity guarantee. A repository
workflow decides which reports it accepts, whether to run more tests and
what check to publish. For example, it can accept a unit pass from a designated
publisher for the expected environment and head, then run integration itself.
A successful query alone says nothing about the tests. A provider plugin can
later sign results for a workflow to verify with a public key. Core needs no
keys, test-runner calls on read or trust policy.

### What counts as independent

Accept the agent's declared participation by default. Use the ordinary brief
and verdict plus available harness, contribution and PR records. No identity
challenge, lineage reconstruction or separate attestation command.

Assess independence when counting the verdict. A reader who authored part of
the assessed change cannot independently approve it. Count a resumed or renamed
reader only once. Distinct participants may share a GitHub account. A cold
reader additionally declares no earlier involvement or inherited working
conversation on this PR. Omit previous findings and verdicts from their brief.

Show the basis for credit. Two distinct declared readers with no contrary
evidence can satisfy the default count, marked “2 declared” rather than
“2 verified”. Missing harness data alone does not trigger another review.
The absence of a recorded commit alone cannot verify independence. With
conflicting evidence, show the discrepancy and the affected coverage. A
repository may request stronger evidence for particular requirements. An
unmet requirement remains visible without preventing work or publication.

A handoff, lost seat or replaced reviewer does not change credit. Assess late
results on their merits for the revision actually read. Do not count the same
participant twice. Recover published revision, scope, attribution and verdict
from the forge after board loss. Preserve declarations as declarations. Mark
unresolvable evidence “published, coverage unknown”. Never infer failure or
automatically dispatch replacements solely because records were lost. Group
uncertainties into one scope report and continue ordinary work.

### Completing a review

`aos pr review 203` suggests an opening and supplies its brief even without a claim. Publish
review start, findings, verdict and final signoff with revision and attribution.
Approval and change requests refer to the assignment if present, scope and revision
supplied to that reader. Never infer the reviewed revision from the latest head.
AOS computes review carry automatically under §6. A handoff alone preserves coverage.
If the head moves, compare the actual reviewed scope. If the reviewed revision
is unclear, retain the findings and identify the missing evidence. Never require
a human carry decision for an unchanged requirement.

`aos pr request-changes 203 --body-file findings.md` routes material findings
to the original implementer where possible. Collect related problems and likely
side effects in one pass. On resubmission the implementer examines the whole fix,
related callers and test coverage before `aos pr ready 203`. Keep unresolved
findings visible across revisions. Return to the qualified reviewer for a delta
when the earlier scope and intervening changes are verifiable. Otherwise explain
why a full read is needed.

### Reviewer judgment and corrections

The goal is correctness. Give the reader reported test results and explain
what they establish. When requested by policy, surface a regression test
failing before the fix and passing after it, or relevant mutation results
including surviving mutations. Reuse existing evidence. No blanket retest.

Recommend a peer check for a behavioral correction. A repository may request
it in the review guide or through the requirements hook. Show the owner
the exact delta command. The reviewer classifies their correction.
Show behavioral or uncertain edits without a peer check in the merge summary
as advice. Let the reviewer judge minor corrections.
Use actual contribution evidence, never the review interval alone, to name an
author. Uncertain attribution stays visible.

The reader can return findings, make a correction and approve it, ask a
subagent for a quick delta read, or request a broader assessment. Apply the
repository's guidance on risk and editing. A comment correction ordinarily
needs no new reader. For a behavioral fix the reviewer can send the printed
delta command directly to a peer. That peer can approve the scoped change
without a handoff, queue entry or repeat of the full review. The owner can
still schedule a specialist when appropriate.

`aos pr approve 203` records what the reviewer inspected and which corrections
they contributed. Derive this from commit attribution and the review interval.
No self-review flag or extra confirmation. A repository can request a brief
rationale or explicitly enforce one through its own plugin. Preserve review
credit for untouched work. A self-approved correction counts toward collaborative
signoff and remains distinguishable from an independent check of that correction.
Show uncertain attribution to supervisors. Do not dispatch another reader just
because a reviewer edited the PR.

Editing ends cold status. A returning cold reader can verify a narrow fix to
their own finding as a delta. Preserve the original cold verdict and record the
follow-up separately. Request a new full cold read for a substantive change in
scope, an explicit policy requirement or the reader's recommendation. Compute
signoff from applicable evidence and unresolved findings.

### Commit and comment attribution

Use one attribution schema and one disclosure policy. Render plain Git
trailers on commits and v2 AOS comment tags on the forge. Attach trailers
automatically on supported commit paths. The commit itself supplies the action
and revision. Include `AOS-Round` only when the review round is known.

Repository-wide publication choices live in tracked
`.aos-pr-skills/config/config.json`. These are the proposed defaults.

```json
{
  "signatures": {
    "footer": "– From {SKILL} | {MODEL} on {EFFORT} | {AGENT_SHORT}",
    "tagFields": ["runtime", "harness", "model", "effort"],
    "contributors": true
  }
}
```

An empty footer hides the human signature on forge posts. An empty field list
omits optional actor metadata. Contributor attribution follows the same disclosure
rules when enabled. Keep the core action and public participant reference.
Neither a session environment nor a local override changes the repository's
publication choices. Use the trusted project config across worktrees. If it
cannot be read, omit optional disclosure and warn without blocking the action.

Add `machine` to `tagFields` to publish `AOS-Machine` on commits and
`machine=` in forge tags. Include `{MACHINE}` in the footer independently.
Both use the explicitly configured public machine alias. Never infer it from
a hostname, account, path or fleet identifier. Omit it when unavailable.
Machine disclosure defaults off. Keep the model tuple at four positions with
empty slots for hidden values. Omit the tuple when all four fields are disabled.

For example, with only model and machine disclosure enabled, a correction
during round two ends with these trailers.

```text
AOS-Skill: pr-reviewer
AOS-Agent: reader-auth
AOS-Round: 2
AOS-Model: ::opus:
AOS-Machine: build-west
```

The corresponding v2 review tag includes `skill=pr-reviewer agent=reader-auth`
and `model=::opus: machine=build-west`. Both formats are visible to anyone
who can read the underlying text. Changes apply to future publications only.

Read recognized keys only from Git's final trailer block. Use `AOS-Skill`
and `AOS-Agent` together for attribution. A lone field or conflicting values
leave attribution uncertain. Never infer authorship from examples in prose.
A display may hide recognized fields while preserving the body, unrelated
trailers and sign-offs. Preserve native signing. Trailers are declarations,
independent of cryptographic proof. Never rewrite published commits to improve
attribution. On amend, rebase or cherry-pick, preserve original contributions.
Never attribute a replayed patch to the person running Git. Identify new
conflict edits separately when supported and mark uncertainty otherwise.

Use a public participant alias. Commit messages are durable and may outlive repository settings. Never include
credentials, private routes or local execution identifiers. Accept older
supported tags during mixed-version work. Preserve unknown evidence as unknown.

### Published reviews and revision history

Publish approvals and requests for changes as native reviews where supported.
If the caller is a known contributor approving their own work, recommend
a signed comment and a peer review. Never automatically switch accounts to
obtain approval. When a shared account cannot review its own PR, publish its verdict
as a signed comment. Label the result as a comment and show any unsatisfied
native requirement. Never substitute a comment for a required forge approval.
Check an uncertain result before posting again. Native passthrough commands
keep their native behavior. Use the PR actions for automatic signed publication.

Include reviewed revisions, contributor references and correction summaries
in the published verdict so squash merges do not erase the review record.
A round records the submitted head and comparison base. Each verdict records
the actual reviewed head, scope, contributor references and outcome. A later
correction does not move an earlier verdict. A new submission starts a round.
Several reads and a final cold phase can share the same revision. Retain full
object IDs in structured records and forge links. Display unambiguous prefixes
with subjects and give copyable commands in reports.

```text
$ aos pr reviews 203
Round 1  5a80bc7 → bc92ed1  changes requested
Round 2  bc92ed1 → dd56ae1  collaborative approval
  ca346f8  reader-auth  Clarify the expiry example · self-approved
  dd56ae1  reader-auth  Handle missing token · delta approved by reader-2
Final    dd56ae1  cold security approval
Inspect  aos pr diff 203 --round 2
Inspect  aos pr diff 203 --reviewer-changes
Commit   aos git show ca346f8
```

`aos pr diff` adds PR context. A round selects its submitted delta. Reviewer
changes show attributed commit patches with any later independent coverage,
excluding unrelated interleaved work. A brief for a single correction can
pair `aos git show dd56ae1` with `aos pr approve 203 --commit dd56ae1`.
The latter records only that correction. Keep arbitrary ranges and all native
diff options in `aos git diff`. Preserve two-dot and three-dot semantics.

After a rebase, distinguish the original submitted delta from changes inherited
from the target. When history is unavailable after a squash or force push,
recover summaries from published tags and report missing objects. Never present
the current diff as the missing historical one.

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
A normal merge request submits immediately when ready. If waiting for routine
checks or queue order, it returns the position or pending condition and names
who acts next. Where automatic landing is explicitly requested and available,
the queue submits the pinned request when ready. Otherwise wake the requester
with the exact pinned merge command. Never silently enable later submission.
If queue storage fails, say “not queued” and offer immediate submission and
a watch command. A changed head or destination always needs a new merge request.

When only a designated lander can submit, route the pinned request to that
role and name it in the result. Do not try the builder's credentials first.
When a hosted merge queue is enabled it owns final order. Report enqueue and
actual landing separately.

Prepare the candidate and reuse validation. The repository owns its CI
workflows, labels and spending decisions. Core reports observed checks and
missing evidence. It does not need a billing model, a list of paid labels
or a role-by-workflow permission matrix.

A short repository instruction usually suffices. For example, “Reuse the
broker result if it covers the candidate. Ask the director before applying
`ci-signoff` because it starts paid CI.” Include that guidance when the agent
is deciding how to validate. A merge request or override never adds a trigger
label or explicitly starts a hosted workflow by itself. Ordinary forge actions
may still trigger workflows according to repository rules.

A repository plugin may inspect deploy risk, suggest a label, arrange an
authorized dispatch or enforce a local rule. Keep these actions separate from
read-only policy evaluation. For guarantees across all clients, enforce at
the forge or in the workflow. AOS observes the result either way.

Bind every landing request to the destination repository, PR, target branch
and full head ID. Include all four in deferred work, handoffs and printed
retries, including overrides (§1). Resolve any omitted values on the first
call. Neither an override nor `--new` silently changes that intent.

Immediately before submission recheck the destination, head and evidence.
If the PR was retargeted or its head changed, retire the old request and show
a fresh command naming the new destination and head. Never infer consent from
carried approvals, including after a stacked PR retargets. An advance of the
same branch simply calls for reassessing the candidate.

Pass the expected PR head to the forge. Where the forge cannot atomically
check the destination or integrated tree, disclose the remaining race.
After landing verify the actual destination too. Report any mismatch immediately
to the owner without an automatic second merge or revert.

After the forge confirms the merge, compare the landed tree with the tested candidate.
A different or unknown tree cannot inherit a full integration pass. Show both identities
and one follow-up for the owner to validate the landed result. Never revert
automatically. Coalesce target changes during a run and reassess the latest
candidate once. Report repeated rebuilds and recommend moving costly work later.

Treat a human merge, another owner landing out of order and a simultaneous
target update as ordinary inputs. Refresh the queue, drop completed items,
check issue outcomes and report the evidence changes to affected scopes.
If a reply is lost, inspect the forge first. Return a confirmed result without
repeating it. If still uncertain, warn about duplicate effects and offer explicit
proceed and inspection commands. Never blindly resubmit automatically.

Default to a clean three-way merge against the current target. Validate the
resulting candidate without rewriting the PR branch. Bring forward only for
conflicts, an explicit integration requirement or a forge constraint. A repository
can recommend an up-to-date head or strict order. Only external enforcement
makes those binding. Show the extra validation cost of that choice.

### Apply landing policy to the candidate

Show applicable hosted checks and any extra evidence supplied by the
repository. For example, a deploy plugin may report `deploy check · not
required (no path match)` or `required · passed on candidate c88e01f`. If the
plugin cannot evaluate the change, report uncertainty. Never infer that an
absent check passed. Honor required forge checks.

Use the PR test record in §5 to avoid duplicate runs. Report the status of
required forge checks separately, even when they consume that same evidence.

Directors can adjust ordering, timing and assignments in one board action.
Infer scope from the work, report affected PRs with the result and notify only
affected participants. Reasons, previews and expiry are optional for ordinary
rulings. A ruling cannot weaken external checks or invent evidence.

### Decide separately for every review requirement

At each change of head, target, scope or policy, compare the reviewed and current
change against the dependency boundary declared in trusted policy for that
requirement. Include shared contracts and other inputs outside the edited paths.
Apply the defaults below unless a repository carry hook supplies a more
specific assessment under §4. Show the decision in `aos pr status`.
Where effects overlap, combine the affected scopes and apply the strongest
requirement. Never let an unchanged patch mask a relevant base change.

| Change | Default review action |
| --- | --- |
| Same patch and unaffected context | Carry valid verdicts. No reader turn. |
| Base moved inside the boundary | Route the affected base delta and its interaction with the PR to a qualified returning reader. Retain cold approval unless the boundary is cold-sensitive. |
| Conflict resolution | Isolate the resolution and affected behavior for independent delta review. Only a verified mechanical resolution explicitly permitted by policy is exempt. |
| Author change | Prefer returning readers for the delta. Apply the cold follow-up rules in §5. |

A narrow delta requires a verified comparison. A patch fingerprint alone cannot
establish equivalence. Without declared boundaries, estimate review scope from
changed packages (otherwise top-level directories), root inputs and known shared
contracts. Show this as an inferred boundary. Carry an unchanged patch across
unrelated clean target movement. Batch uncertain interactions into a focused
base delta at landing. Never infer cold sensitivity from missing configuration.
Request a fresh full read only for substantive affected changes, explicit policy
or reader judgment. A repository may declare whole-tree sensitivity. This
heuristic cannot establish test equivalence. Validation still uses the evidence
rules below.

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
| Scoped test | Same reported suite, environment, configuration and complete declared inputs including dependencies. Without a trusted input boundary require the same tested tree. |
| Integration test | Same resulting integrated tree and test conditions. If policy requires an exact head or base, those must match too. |
| Hosted required check | The forge accepts it for this candidate under the current target rules. |

Without a declared input boundary, an unchanged inferred package may justify
recommending that the owner skip a redundant optional local unit run. Label
that advice “inferred”. Never upgrade it to a verified pass for a different
tree or use it to satisfy an integration or hosted requirement.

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
An uncertain merge defers automatic landing on that target. Explicit overrides
remain available.

By default prepare one expensive integration candidate per target at a time.
Directors may allow a bounded lookahead for independent candidates or test an
anticipated result including predecessors. Discard only predictions whose inputs
changed. When the forge restarts a mandatory suite after every base change, show
the resulting throughput limit and avoid buying speculative runs it cannot accept.
Group related issues before review. Combining separately approved PRs into a
single merge is outside this design.

## 7. Design tests

For each explicit issue and PR action, repeat the ordinary scenario with no seat, a stale
seat, contradictory assignments and an unreadable board. With the same explicit
inputs and external permissions, the action remains available directly or with
one override. No operator intervention, repair or alternate CLI is needed.
Do not count missing credentials as a coordination failure.

### Advisory behavior and recovery

| Scenario | Passing observation |
| --- | --- |
| Ordinary PR | Owner implements, one regular reader approves, owner merges. No administrative turns, duplicate tests or manual completion signal. |
| Multiple issues | A batch spans two PRs. Only explicit closures are intended. An unexpected closing link is flagged inline without a separate turn. Open intended closures remain visible afterwards. |
| Warning cost | An overlapping claim or missing seat costs zero override turns. A known pending required review plus a live competing merge costs one combined decision. |
| Board loss | Published declarations survive. Unknown coverage alone causes zero replacement dispatches and zero mandatory overrides. |
| Whole fleet state lost | With the forge available, create, comment, review and request merge using explicit targets. No binding or repair. Unknown results stay unknown. |
| Conflicting advice | Combine a live lease, stale hold, missing review and failed audit write. One override reaches the forge. Report the evidence gap and unsaved receipt. No duplicate write. |
| External refusal | Repeat with a required hosted check failing or an enforcement plugin refusing. Name the source. Never claim success or bypass the external decision. |
| Deliberate repeat | Inject a stale publication receipt. An ordinary retry checks the destination. An explicit new attempt reaches it without editing history. |
| Exit during pause | A supervisor with active descendants settles without permission or deletion. Outstanding work remains visible wherever records survive. |
| Orphaned pause | End the participant who paused a lane. A different participant can inspect, watch, override one action or resume with a reason. No supervisor handoff is necessary. |
| Pause origin | Show the user pause and condition. Recommend asking the setter. An exception appears privately to supervisors and never resumes the fleet. |
| Drain | One scope action settles 100 confirmed ended descendants with expired claims. One uncertain writer remains visible and keeps the drain report incomplete. No branches, worktrees or state are deleted. |

### Native tools and attribution

| Scenario | Passing observation |
| --- | --- |
| Native passthrough | Compare wrapped and direct calls for stdin, both output streams, native flags, interactive prompts, signals and exit codes. Compare with matching identity and account for explicitly added trailers. No implicit retry. |
| Single account | With no board or seat, a failed push and successful retry appear as two attempts. Link observable child calls to their AOS action. No visibility into native grandchildren is assumed. No extra model turn. |
| Private events | Supply synthetic sensitive values through arguments, environment, stdin and output. None appear in events or reports. |
| Event loss | Test unavailable storage and, separately, interruption after a recorded start. Native behavior is unchanged. A missing completion is never counted as success or retried. |
| Wrapper failure | Fail before native invocation with the intended account available. Native command runs exactly once. Never silently substitute another account. |
| Stacked policy | A parent PR changes the RPC hook and account map. Use its code as the comparison base and the trusted integration branch for both policies. |
| Launcher location | From a subdirectory retain the caller’s working directory. In a worktree missing the runtime, offer native fallback only on known non-launch with matching identity. |
| Trusted source | A PR edits its own account map, security requirements and disclosure fields. None take effect. Claiming the merger role never selects its credentials. |
| Lost wrapper result | Simulate a successful push followed by wrapper interruption. The agent inspects the remote before any retry. No second push on confirmation. |
| Commit hooks | A rejecting hook runs once. An unchanged-message amend and cherry-pick retain their attribution. |
| Account routing | Run concurrent builder and reviewer calls. Verify intended API and remote identities, unchanged shared login, and no credential fallback when a mapped account is missing. |
| Shared login | An attributed comment records the verdict when native self-approval is unavailable. A required native approval remains outstanding. |
| Signature parity | Render a commit and comment from one actor. With model and machine selected both show the same four-slot tuple and public alias. Hide the footer, remove the alias, then disable optional fields. Neither surface leaks omitted values. |
| Commit evidence | Read plain AOS fields only from the final trailer block. Ignore examples in prose and preserve unrelated sign-offs. Recover round heads after board loss and report missing diffs after history loss. |

### Reporting and routing

| Scenario | Passing observation |
| --- | --- |
| Missed wake | Drop the ready event, restart the watcher and replace the coordinator. The next report finds the old PR with original age. Watch surfaces it without another PR event. |
| Lost result | Known loss redelivers on rearm. Unknown delivery resurfaces by deadline. Rearm after confirmed delivery waits without an acknowledgment or board write. |
| Deferral | No duplicate wakes during a deliberate wait. Either predecessor completion or deadline restores attention. A stuck predecessor cannot hide its dependents indefinitely. |
| Unsaved deferral | Disable board and local writes. The supplied watch command waits past the unchanged decision, wakes on unrelated urgent work and surfaces the decision again at its deadline. |
| No alert surface | Before a standalone owner leaves, show the coverage gap. The next report finds missed work without a new event. |
| Missing session | Rearm using the printed command. Unchanged work does not spin. New work and overdue reminders still arrive. |
| Board outage | A monitored fleet alerts on loss, rechecks by the next interval and recovers after the pause clears. Explicit work remains available throughout. |
| No watcher | With independent monitoring and an alert surface, stop all waits with a scope open. Coverage loss reaches its supervisor without a manual report. |
| Standalone loss | With independent monitoring and an alert surface, end the only owner with work open. The initiating user receives the outstanding decision without a second agent polling. |
| Owner settlement | Merge into a nondefault target with an intended closure still open. The next supervisor report shows the follow-up even after owner settlement. |
| Abandoned claim | End an active reviewer, then time out a busy replacement. Surface both, allow direct reassignment and keep late findings on the earlier scope. |
| Lost coverage | Remove a review coordinator while two supervisors respond. Normally recommend one assignment. Surface duplicates without stopping either participant. |
| Specialist reuse | One reviewer serves two PRs across compaction. Correct guidance and findings reach each. A new area adds coverage. Closing one PR leaves the other active. |
| Parked decision | A four-hour question delays no unrelated classifications. A parked PR produces no repeated stall wakes. A raised class reaches its delivery owner. |
| Intervention | Repeated rereads and CI invalidations surface to the director with affected PRs. A scoped ruling changes affected recommendations only. |

### Review and evidence

| Scenario | Passing observation |
| --- | --- |
| Shared account | Two distinct declarations can count without binding. Show their evidence level. One resumed reader never counts twice. An author’s approval cannot fill an independent opening. |
| Shared coverage | One qualified reader covers auth and gateway, followed by one fresh high-effort security reader. Adding a redundant label adds zero sessions. An explicit separation rule changes the plan. |
| Correction | A trivial reviewer edit needs no extra agent. A peer checks a behavioral fix directly. Report both commits and credit only the latter with peer review. |
| Sensitive change | One reader approved, one active and one needed all appear together. Explicit independence policy calls for a peer check of a substantive reviewer edit. Final cold read starts fresh only after fixes. |
| Review costs | Three compatible final rules share one cold read. A third necessary read after new fixes proceeds with a cost warning while the supervisor is offline. |
| Stale verdict | Replace the reader mid-read. Their result still counts on equivalent scope. Change the code and require assessment before carrying it. |
| Repository hooks | Reformat an RPC schema, then add an unauthenticated method. Keep the first approval and request fresh security review for the second. Ready, report and landing agree without duplicate dispatch. |
| Hook unavailable | Fail one policy hook. Mark its coverage unknown, preserve unrelated approvals and keep explicit actions available. |
| Automatic carry | Hand off delivery and change policy wording without changing its meaning. No reader or supervisor turn. |
| Unconfigured queue | Five unrelated target merges, unchanged security patch, two approvals plus a cold read. At most one focused delta and zero new cold reads. |
| Moving target | A docs-only predecessor preserves scoped auth results. A changed RPC dependency invalidates them. Required hosted reruns remain mandatory. |
| Carry | With two security approvals and one cold approval, rebase over unrelated docs outside declared boundaries. Zero reads. Move one shared boundary requiring one delta and no cold renewal. Exactly one delta, zero full reads. |
| Stack and ruling | Retarget after a squash with verified equivalent dependent changes. Keep the numbered ruling and approvals. A changed contract reopens only affected requirements. |

### Landing and validation

| Scenario | Passing observation |
| --- | --- |
| Queue fallback | Return who submits next. With no automatic landing, wake the requester. A new head cannot be submitted by the old request. |
| Lost enqueue | With independent monitoring and an alert surface, drop the enqueue signal. The landing coordinator discovers the PR by its next scheduled evaluation without a manual queue inspection. |
| Contended landing | An overlapping pair and an isolated PR share a target. Avoid premature CI on the dependent change. Ordinary clients take turns. A lost reply causes no automatic duplicate. |
| Failed front | Fail the first candidate's CI. An independent successor proceeds while a dependent successor stays queued. |
| Delayed override | Warn on head A, lose the board and push B. The printed override still names A. Never merge B on that request. Show a fresh command for B and its evidence gaps. |
| Outside merge | Move the target by hand while landing is pending. Reassess affected candidates and avoid duplicate merges, with no queue repair. |
| Submit race | Advance the target during submission. A different landed tree gets one follow-up and no false integration pass. |
| Pending validation | With a recommended suite still running, an override reaches the forge immediately. Hosted protections remain effective. |
| Retarget | With unchanged head, retarget development to release. Neither the queued request nor a copied retry after board loss submits to release. Show a fresh request. |
| Deploy gate | A deploy plugin skips unrelated paths, reports unknown on missing inputs and reuses a matching result under repository policy. A required forge check still applies. |
| CI guidance | With a director-only trigger in the guide, surface the instruction. Report, merge and override add no trigger label or explicit hosted dispatch. |
| CI plugin | A repository plugin dispatches one authorized run. Retries reuse it. AOS observes its result without needing a workflow-specific setting. |
| Adapter boundary | Substitute a fixture adapter for GitHub. The same PR report shows reviews, tests and landing advice without invoking GitHub. Unsupported required-check discovery appears as unknown. |
| Combined tests | A broker pass and same-suite hosted failure summarize as failed. Starting a new hosted attempt changes the summary to pending. A job mirrored as a check counts once. Losing hosted access preserves comment results with a warning. A broker-only query makes no hosted CI calls. |
| Required checks | A required check with no run shows required · not reported despite a broker pass. Undiscoverable requirements show unknown coverage. A partial comment read preserves a hosted failure. |
| CI self-read | A known caller sees its pending check outside the suite summary. Another check of the same name still counts. A broker-only read works without either check. |
| Publisher identity | Identical tags from different authors retain both identities. A retry never edits another publisher’s comment. |
| Quiet publication | Two suites finish after ready, one reruns and review backfills. One provider comment retains both latest results. An unchanged retry makes no edit. A conflicting write is reconciled or visibly reported. |
| Broker round trip | Ready attaches a run. Review and a retry after a lost reply reuse its comment. The PR head stays unchanged. With no broker access or local state, status, the review brief and CI reading GitHub alone agree on suite, counts and outcome. |
| Failed rerun | A passing run followed by a pending and then failed attempt yields pending and then failed. The earlier pass never masks the rerun. |
| Comment provenance | The reader exposes publisher and edit time. A copied tag for another PR or stale candidate cannot cover this request. CI decides whether to accept a matching report. |
| Comment readback | A second provider uses the same format. A later page contains a failed rerun. A delayed older pass never wins. Incomplete pagination or conflicting outcomes return unknown. |
| Partial coverage | Unit passes and integration is missing. A unit-only query can satisfy the unit check. A combined query cannot satisfy both. Required hosted checks remain visible. |
| Validation | A matching broker result accepted by CI avoids a redundant suite. Wrong head or environment cannot satisfy it. Required hosted checks still run. |

### Operating costs

| Scenario | Passing observation |
| --- | --- |
| Forge cost | For three lanes and ten unchanged open PRs over an idle hour, target at most 500 fleet monitoring requests. Ten observers must cost no more forge calls than one observing the same scope. |
| Active forge cost | For three lanes, ten active PRs and one update per PR every five minutes, target at most 1,000 monitoring requests per hour. Measure writes separately. |

Report forge requests per merged PR, full rereads by cause (author change, integration, policy or handoff),
hosted CI runs, overrides and supervisor turns per merged PR, repeated warnings by cause, and maximum age of a ready
PR awaiting review. In the three-PR example with no failures, one required
candidate suite and no compulsory head refresh, expect three runs total and
zero full rereads caused solely by queue movement.

For lightweight native reads, target at most 50 ms added p95 latency on the
same host, at most two command events per invocation, zero coordination writes
and zero additional prompts with equivalent harness permissions. Measure cold
startup separately. These are proposed budgets, not observed results.

### End-to-end benchmarks

For each benchmark workload, run at least five matched pairs against ordinary
agent tools. Hold models, review requirements, CI and task complexity constant.
Include failed attempts, all agents,
supervisor turns, paid keepalives, recovery and cleanup. Report calls, tokens and
cost, elapsed time to merge, interventions and missed obligations. For simple work
require lower median total model effort measured by tokens and no slower median
landing, with no loss of required evidence or reliability.

At scale replay the same backlog with the same capacity and issue acceptance
criteria. Require at least as many resolved issues
per hour, no higher cost per resolution and no greater maximum stalled age, with
a strict improvement in at least one measure. Count unfinished work at cutoff.
A faster director alone does not establish a win.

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
