# AOS architecture for single-machine fleets

**Status:** Draft

**Issues:** #179 (release), #105 (watch), #167 (handoff), #174 (measurement), #249 (CLI), #294 (capture).

**Tag:** v0.9.0

## Summary

Give users and agents one entry point, `aos`. Give each question one authoritative
answer. Let any number of plugins react to a fact. A repo should be able to change
where it publishes board updates without editing a skill or replacing its scheduler.

This is a design review. The commands and configuration below illustrate behavior.
We still need agreement on the [open decisions](#decisions-for-review) before writing
an implementation spec. Keep v0.9.0 on hold.

| Read next | What to review |
|---|---|
| [Plugin contracts](plugins.md) | Routing, Python calls, sync and async hooks, board mirrors and validation |
| [Events and recovery](events.md) | Names, causality, transactions, retention, diagnostics and telemetry |
| [Event inventory](inventory.md) | Proposed subscriptions mapped to the messages that flow today |
| [State management](state.md) | Storage boundary, repair API and recovery without SQL |
| [Pre-cutover spike](spike.md) | Shadow capture, coverage and proposed budgets |
| [Command consumers](consumers.md) | Which seats use each command |
| [Parity map](parity.md) | Existing rules and stores, future owners and removal criteria |
| [Current interfaces](interfaces.md) | Source-linked snapshot of 58 CLI routes, public tags and runtime operations |

## Start with the CLI

In this release `aos` means the checkout's `.aos-pr-skills/aos`. A user or agent
never needs a Python import, direct database access or a provider-specific command
to do ordinary work.

| Example request | Expected behavior |
|---|---|
| `aos board show` | Ask the configured board provider. The default reads the local board. |
| `aos board directive --lane deploy …` | Commit one directive. Notify the lane. Publish to each configured mirror independently. |
| `aos watch` | Wait for work for this execution. Select the monitoring method from config. |
| `aos events trace ID` | Show what caused an action, who handled it, what failed and any known gaps. |
| `aos events read --after CURSOR` | Return a bounded page for an authorized reader, including pr-telemetry. |
| `aos plugin explain board` | Show the selected provider, pin, source and subscriptions. |
| `aos plugin run github-board status` | Ask a named plugin about its own sync state. |
| `aos state describe` | Discover all operational resources and allowed repairs. |
| `aos state plan FILE` | Preview a validated repair with its preconditions and affected resources. |
| `aos state apply PLAN` | Apply an authorized plan against the expected state revision. |

The CLI and Python SDK expose the same operations. An operator can build a
one-off importer with these calls. We defer a general external restore command.

## Why change the candidate?

On one Airship snapshot, `fleet.json` was about 1.2 MiB. It contained 477 seats,
391 completed, and 322 completed effects. A normal transaction reads and rewrites
the whole document. The candidate adds a fourth SQLite file and lets waiting
clients repeatedly acquire the fleet lock. Its watch implementation also reconstructs
some review decisions independently. Those costs grow with past work or seat count.

In a separate incident, four board directives reached no idle coordinator through
the PR monitors. A finished review could also leave the PR head unchanged.
Local operations should record who needs to act when the operation commits.
External observations still need reconciliation.

## Architecture

```mermaid
flowchart TD
    U[User or agent] --> CLI[aos CLI]
    CLI --> Core[AOS core — routing, contracts and event dispatch]
    Core --> History[(Optional events database)]
    Core --> State[Core state manager and single writer]
    State --> Backend[Storage adapter]
    Backend --> Current[(Current state and pending obligations)]
    Core --> Board[Local board provider]
    Core --> Work[Inbox, review, landing and other plugins]
    Board --> State
    Work --> State
    Core --> Watch[Watch plugin]
    Core --> Hooks[Async subscribers]
    Hooks --> GH[GitHub board mirror]
    Hooks --> Other[Repo plugins and experiments]
    GH -. external observations .-> Core
    Telemetry[pr-telemetry] -->|read through CLI| CLI
```

Core owns routing, schema validation, causal dispatch, the state manager and
optional diagnostics. Domain plugins own rules. One storage adapter implements
the core transaction contract. Ship SQLite and prove substitution with a test
adapter. The watcher and CLI call the same domain APIs as the other plugins.

The default distribution has two databases per fleet. Linked worktrees share the
primary checkout's state. Plugins use the state API for durable work such as a
mirror's last remote revision. Adding a plugin must not require another database,
daemon or writer library. Private configuration and disposable process locks are
separate from both databases.

### One directive and two destinations

```mermaid
sequenceDiagram
    actor D as Director
    participant A as aos board
    participant S as Core state manager
    participant W as Coordinator wait
    participant M as Board mirrors
    D->>A: Issue deploy directive
    A->>S: Validate proposal before locking
    alt Refused or failed
        S-->>A: Roll back the whole change
        A-->>D: Refusal or failure with recovery guidance
    else Committed
        S->>S: Recheck revision and commit directive, wake and publication work
        S-->>A: Return directive ID and revision
        A-->>D: Committed locally, publication pending
        S-->>W: Wake for this revision
        W->>A: Read directive and acknowledge it
        A->>M: Deliver after commit
        M-->>A: Report remote IDs or pending retry
    end
```

The local board is authoritative in this example. A remote outage cannot hide
the directive from the lane. Publishing it to two destinations cannot create two
orders. A team that requires confirmed publication before dispatch needs an
explicit pending condition in state. A background callback cannot retract a commit.

## Monitoring without a director

A seat's normal instruction can be **Run `aos watch` in the background and follow
its output.** The tool explains the active mode, timeout and recovery reference.
Keep normal output short. Put failure instructions next to the failure.

```mermaid
flowchart LR
    Seat[Any bound seat] --> Wait[aos watch]
    Wait --> Choice{Opted in?}
    Choice -->|No| Existing[Use role fallback]
    Choice -->|Yes| Ensure[Find or start one collector]
    Ensure --> Client[Wait locally for this seat]
    Forge[External PR and board changes] --> Collector[Shared collector]
    Ensure -. first caller starts .-> Collector
    Collector --> Queue[Pending wakes in state]
    Local[Committed local changes] --> Queue
    Queue --> Client
    Client -->|Work| Wake[Reconcile, acknowledge and rearm]
    Client -->|Safety timeout| Check[Check authoritative sources]
    Client -->|Failure| Existing
```

- `AOS_UNIFIED_WATCH=yes` opts in. Otherwise use the role's conventional wait.
  No separate collector command, per-seat pilot enrollment or calendar gate.
  An experimental subscriber can observe events without delivering anything.
- Any eligible seat can start the collector, including a standalone owner or queue.
  Core state holds a collector lease and fencing token. Simultaneous callers
  elect one winner. Every publish checks the token. A replacement fences the
  old collector.
  The collector holds no seat authority. It survives director rotation and stops
  when unused. Allow one persistent process per fleet and one lightweight blocked
  wait per agent. No per-seat polling of fleet state or GitHub.
- Wake on committed local changes. Share bounded external reads across seats.
  A slow source cannot delay local delivery. Keep last good evidence on partial
  reads. Reconcile after restart. No repeated wake for the same acknowledged
  revision. A changed revision remains pending across acknowledgment and handoff.
- Recheck execution, scope, pause and holds at delivery and before action.
  A wake is a hint. Acknowledging it cannot accept a directive, lift a hold,
  claim a PR or complete a merge. Direct messages remain available for recovery.
- Propose `AOS_WATCH_TIMEOUT_MINUTES=30` during trials. On expiry, wake the agent
  once with a role-specific manual check and a recovery link. Quiet time alone
  does not prove missed work. Let a seat opt out locally and a supervisor opt out
  for the fleet within its authority. Report a confirmed miss and give the exact
  fallback action. A local setting of zero removes only the periodic safety wake.
  Collector failure detection and fallback must still work.
- If the collector fails, a waiting client must detect the failure on its own.
  Try bounded recovery and return to conventional monitoring with an explicit
  diagnostic. Keep undelivered work. When unified watch is off, committed required
  hook work must still have a drain path through ordinary CLI calls.
  Best-effort observers never run inline.

## How to get there

First measure 0.8.x with [isolated capture](spike.md). Use the seat and code maps
to identify necessary behavior. Test undocumented paths before removing any.
Then wrap existing commands as bundled plugins and make their inputs and
outcomes observable. Establish one owner for each rule before changing storage.
Test through the CLI against disposable fleets. Substitute a second board
provider and run an observer that has no write authority. Use those exercises
to simplify the Python APIs before stabilizing them.

Rehearse conversion from the last released patch with all old writers stopped.
Compare effective permissions, controls, assignments and pending deliveries
before resuming. Refuse a mixed set of writers. Keep a verified pre-cutover
backup. Do not require consumers to install an intermediate build or operate
two authorities in parallel.

## Release boundary

v0.9.0 must support current single-machine fleets at least as well as the last adopted
0.8.x patch. Cover linked worktrees, standalone work, parallel lanes, direct assignments,
review independence, human CI policy, pause and holds, landing exclusivity,
recovery and reporting. Preserve GitHub PR and issue workflows. A local board can
replace the coordination issue only if operators can still inspect, direct, hand off
and recover that work. Identify external board dependencies before removing it.

Keep AOS and the bundled plugins here. Wrap existing behavior where practical.
Replace duplicate readers and writers behind those wrappers. Iterate on Python
contracts with bundled and repo-local providers before promising public stability.
A future 1.0 could move the CLI and core to their own repository and machine-wide
install. Skills and versioned plugins could stay here. Defer a package registry,
distributed writers, network consensus, general-purpose message brokers and
community plugin support.

If accepted, this proposal revises the storage and rollout portions of
[fleet supervision](../2026-12-15-fleet-supervision.md), the persistence choices in
[operational activity](../2026-12-15-operational-event-log.md) and
[scoped inboxes](../2026-12-15-scoped-inboxes.md), and the reader boundary in
[telemetry integration](../2026-12-14-telemetry-integration.md).
Preserve the [fleet roles](../2026-12-15-fleet-roles.md) and
[checkout launcher](../2026-12-15-aos-cli.md). The earlier designs remain in force
while this is a draft.

## Acceptance scenarios

| Exercise | Evidence required before release |
|---|---|
| Upgrade a paused fleet from the last 0.8.x release | Inventory every live seat, claim, hold, unread message, ruling, review and queued landing. Reconcile unknown external effects. Preserve authority and refuse old writers after cutover. |
| Abort the upgrade | Test a matched backup and clean rollback before any new write. After a new write, require reconciliation and a verified recovery plan. Never revive a fenced execution. |
| Compare a small fleet and one with a long completed history | Measure write latency, lock wait, disk use, idle CPU and external calls. Fixed live work should cost roughly the same after pruning. |
| Post four directives with unchanged PR heads and finish a review | Each affected seat wakes for its work without manual hints. Other seats stay asleep. Repeat with a busy seat and a replaced receiver. |
| Start simultaneous waits without a director, then lose the collector | One collector wins. Surviving waits recover or return actionable fallback. No duplicate external write. |
| Replace a provider and add two mirrors | Same CLI and result contract. One local change, two publications, zero echo orders. Disabling a mirror leaves the other working. |
| Fail a sync hook or interrupt asynchronous publication | Atomic local refusal or durable pending work. Verify retry against receipts. See [failure cases](plugins.md#failure-cases). |
| Disable or clear history and exhaust its quota | No lost control, pending wake, required delivery or deduplication guarantee. Reports mark unavailable data. Verify [repair without history](state.md). |
| Compare CLI traces in a disposable repo | Assert causal events and final state for success, refusal, retry and restart. Confirm telemetry has read-only access and no transcript content enters events. |

## Alternatives

| Alternative | Decision for this draft |
|---|---|
| Reconstruct production from event history | Use backups and the repair API. A disposable diagnostic stream can omit entire intervals. |
| Make each state plugin own locks, authorization and recovery | Centralize those guarantees. Swap storage through a narrow adapter. |
| Run arbitrary synchronous scripts under the writer lock | Validate proposed changes before locking. Keep external effects asynchronous. |
| Add a public plugin installer and hosted board restore | Use pinned checkout code and a complete local SDK. Defer distribution and external restore. |
| Require a week of shadow monitoring after upgrade | Measure before cutover. Offer one opt-in watch with immediate fallback. |

## Decisions for review

- Does any live operator workflow require a GitHub coordination issue at cutover?
  Start local unless a documented consumer needs the mirror.
- Which undocumented routes remain necessary after comparing prose, code,
  external adapters and the 0.8.x observations?
- Do the [provisional budgets](spike.md#provisional-budgets) fit a small VPS?
  Which additional bounded result fields are necessary to explain differences?
- Does every state resource have a safe, complete repair operation? Which
  repairs require a paused fleet and an operator?

Agree on these requirements first. The next spec can choose exact schemas,
flags, packaging, validation library, benchmarks and migration steps.
