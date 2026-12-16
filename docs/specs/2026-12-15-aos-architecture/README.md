# AOS fleet architecture

**Status:** Draft

**Issues:** #179 (release), #105 (watch), #167 (handoff), #174 (measurement), #249 (CLI), #294 (capture).

**Tag:** v0.9.0

## Summary

v0.9.0 runs each fleet on one machine. Keep machine placement out of the
command and subscription contracts so a later plugin can route work remotely.

Give users and agents one entry point, `aos`. Each domain owns its rules
and commits pending work with the change that creates it. Keep GitHub as
the board in v0.9.0. Design the provider interface so a later replacement
requires no changes to skills or scheduling.

This is a design review. The commands and configuration below illustrate behavior.
We still need agreement on the [open decisions](#decisions-for-review) before writing
an implementation spec. Keep v0.9.0 on hold.

| Read next | What to review |
|---|---|
| [Fleet boundaries](fleet.md) | Service lifetime, remote subscriptions and authority across machines |
| [Plugin contracts](plugins.md) | Routing, Python calls, validation and publication authority |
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
| `aos board show` | Ask the configured board provider. The GitHub provider verifies the coordination issue. |
| `aos board directive --lane deploy …` | Record intent. Confirm one order on GitHub. Wake the lane. |
| `aos watch` | Subscribe for this execution. Ensure the watcher is running when opted in. |
| `aos service watcher status` | Inspect the current generation, subscribers and source health without starting anything. |
| `aos service watcher start` | Explicit, idempotent recovery for an authorized operator. |
| `aos events trace ID` | Show what caused an action, who handled it, what failed and any known gaps. |
| `aos events read --after CURSOR` | Return a bounded page for an authorized reader, including pr-telemetry. |
| `aos plugin explain board` | Show the selected provider, pin, source and subscriptions. |
| `aos plugin run github-board status` | Ask a named plugin about its own publication state. |
| `aos state describe` | Discover resources and allowed repairs. Use `aos state export` for a scoped snapshot. |
| `aos state plan FILE` | Preview a validated repair with its preconditions and affected resources. |
| `aos state apply PLAN` | Apply an authorized plan against the expected state revision. |

Reserve `aos service NAME ACTION` for every service. v0.9.0 ships only
`watcher`. Normal skills need only `aos watch`. Put diagnostics in an optional
director or assistant reference. Keep [all released command forms](plugins.md#cli-compatibility)
usable during a rolling skill update.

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

The snapshot establishes a growth problem. It gives no evidence about lock
latency. Benchmark pruning and the current writer before crediting SQLite
with a speedup.

## Release boundary

**Proposed v0.9.0 scope — stages A and B, one consumer cutover.** The stages
are engineering checkpoints. No consumer must operate an intermediate build.

| Stage | Work | Exit test |
|---|---|---|
| A. Rules and waits | Wrap existing domain logic behind the CLI and Python API. Define required wakes, subject retention and fallback. | Reproduce the four missing orders and unchanged-head review in fixtures. Exercise the same rules with watch off. |
| B. Atomic storage | Move current work into one SQLite transaction boundary. Separate optional history. | Crash and restart at every boundary. Verify one state change and its obligations survive together. Rehearse upgrade and rollback. |
| C. Later extensions | Multi-machine transport, local board authority, external plugin packages, outbound mirrors, two-way imports and restore tools | Design each against a real consumer after the bundled interfaces settle. |

Keep GitHub as the coordination board in A and B. The existing split files
cannot guarantee that a domain write and its wake commit together. Shipping A
alone would leave that failure window open. Ship neither stage until single-machine
parity holds against the last adopted 0.8.x patch. A future 1.0 could move core
and the CLI to a machine-wide install while this repo ships skills and plugins.

## Architecture

These diagrams describe the target design. The first two show where a request
goes. The rest show what survives failure and who can act.

```mermaid
flowchart TD
    U[Users and agents] --> CLI[Checkout aos CLI]
    CLI --> Router[Core router]
    Router --> Tools[Stateless tools]
    Router --> Domains[Bundled domain plugins]
    Router -->|Ensure and subscribe| Watcher[Dedicated watcher]
    Watcher -->|Submit observations| Domains
    Watcher -->|Scoped hints| Wait[Watch clients]
    Domains --> Manager[Core state manager]
    Manager --> Adapter[Private storage adapter]
    Adapter --> State[(Current SQLite state)]
    Router -. bounded diagnostics .-> Events[(Optional events SQLite)]
    Domains -. recorded outcomes .-> Events
    Domains <-->|Authorized board and PR operations| GH[GitHub]
    Events --> Read[aos events read]
    Read --> Reports[External observers and pr-telemetry]
    Native[Native transcripts] --> Reports
```

Linked worktrees share the primary checkout's two stores. One manager owns
all state access. Only the diagnostics writer appends history. The telemetry
companion keeps its own measurements outside AOS.

### Routing and composition

```mermaid
flowchart LR
    CLI[aos board show] --> API[Typed operation]
    Caller[Another bundled plugin] -->|Python SDK| API
    API --> Slot[Resolve board slot]
    Slot --> Board[GitHub board provider]
    Board --> Result[One typed result]
    Result --> Caller
    Result --> Render[CLI output and exit code]
    Inspect[aos plugin explain board] --> Registry[Bundled registry]
    Registry --> Slot
```

A slot has one provider. A fact may have several readers. Keep simple tools
as direct routes. See the [consumer map](consumers.md) for the proposed split.

### Commit and delivery

```mermaid
flowchart TD
    Input[Command or observation] --> Plan[Validate schema and plan with bundled rules]
    Plan --> Guard{Under writer lock, still authorized and current?}
    Guard -->|No| Stop[Unlock and refuse]
    Guard -->|Yes| Commit[Commit state and obligations together]
    Commit --> Release[Unlock]
    Release --> Wait[Watcher reads pending work through core]
    Release --> Publish[Authorized sender checks pending effect]
    Publish --> Receipt[Reconcile receipt in a new transaction]
    Release -. best effort .-> Log[Optional trace]
```

A wake identifies work to recheck. It confers no authority. Local checks
are synchronous. External delivery follows a commit and may remain pending.
A crash between databases can lose a trace without losing work.

### Board directive

```mermaid
sequenceDiagram
    actor D as Director
    participant B as Board provider
    participant S as State
    participant G as GitHub
    participant W as Lane wait
    D->>B: Order for deploy with operation key
    B->>S: Record pending intent
    B->>G: Post under verified director authority
    alt Confirmed or found by reconciliation
        G-->>B: Verified comment and revision
        B->>S: Commit receipt and lane wake once
        W->>S: Read pending revision
        W->>B: Read order and advance lane mark
    else Outcome unknown
        B->>S: Keep intent for reconciliation
        B-->>D: Check destination before retry
    end
```

External orders enter at the same verification step. Neither a lost response
nor a second observation creates another order. During a GitHub outage the
director sees pending publication. A direct message can flag the delay.

### Review and landing

```mermaid
sequenceDiagram
    participant R as Reviewer
    participant S as State
    participant O as Owner
    participant A as Assignment root
    participant M as Delegated merger
    R->>S: Commit verdict and owner wake at unchanged head
    O->>S: Check current plan, independence and evidence
    alt Ready and authorized
        O->>S: Enqueue once and notify root
        A->>S: Check controls and claim one exclusive grant
        A->>M: Delegate one batch
        M->>S: Recheck grant and head before each effect
        M->>S: Record results and stop
        A->>S: Confirm shutdown
    else Blocked or stale
        O->>S: Keep unresolved work or replan
    end
```

The supervisor confirms shutdown before another grant. Ordinary standalone
merges retain their existing admission path without creating a merger seat.

### Retention and recovery

```mermaid
flowchart LR
    State[(Current state)] --> Required{Still needed for a live rule or retry?}
    Required -->|Yes| Keep[Keep minimum proof with subject]
    Required -->|No| Prune[Prune retired data]
    State --> Backup[Verified state backup]
    Backup --> Restore[Restore in isolation]
    External[External evidence] --> Check[Reconcile and fence old writers]
    Restore --> Check
    Check --> Resume[Operator resumes]
    Events[(Diagnostics)] --> Clear[Prune or clear independently]
```

A retired implementer's identity can still disqualify a reviewer. Preserve
that proof for the PR. Recovery works with an empty history database.

## Monitoring without a director

The skill instruction can stay short. **Run `aos watch` in the background
and follow its output.** The tool explains the mode, timeout and fallback.

```mermaid
flowchart TD
    Client[Seat runs aos watch] --> Mode{Enabled and supported?}
    Mode -->|No| Fallback[Conventional role wait and direct hints]
    Mode -->|Yes| Ensure[Find or start the fleet watcher]
    Ensure -->|Subscribe with cursor| Service[One dedicated watcher]
    Service -->|Bounded reads| Forge[Board and PR sources]
    Forge --> Verify[Domain verifies observations]
    Verify --> State[(Current obligations)]
    Local[Local changes] --> State
    State -->|Indexed reads through core| Service
    Service -->|Scoped hint| ClientWake[Wait returns to harness or parent]
    ClientWake --> Recheck[Seat checks source and acknowledges]
    Ensure -->|Startup or recovery fails| Fallback
```

- `AOS_UNIFIED_WATCH=yes` opts in. Any bound seat can ensure the watcher
  exists, even without a director. Each wait is a short-lived subscription.
  The watcher has its own lifecycle and read identity. No agent elects a
  leader or spends a turn on routine maintenance.
- The watcher reads pending work through core and shares external reads.
  Keep slow GitHub requests off the local delivery path. It has no authority
  to post a directive, grant a merge or act as the seat that started it.
  Subscriptions work with diagnostic recording disabled.
- Settling a T3 thread can kill its wait without cleanup. Other subscribers
  must continue. If the service also dies, surviving clients recover through
  a fenced restart or return explicit fallback. Require the
  [service lifecycle tests](fleet.md#service-lifecycle) before enabling a harness.
- Always commit required work. Conventional and unified paths reconcile the
  same revision. Choose one delivery route per execution. A busy seat checks
  pending work on return. A parent forwards only an outstanding hint when
  direct completion is unavailable or overdue. Recheck scope and execution
  on delivery and action. An old acknowledgment cannot clear a newer revision,
  accept an order or release a hold. Handoff fences tokens and preserves work.
- Pause holds routine delivery and preserves pending work. Keep control and
  recovery notices visible. Rescan on resume. Inhibit auto-start, stop waits and
  fence the service before upgrading. A seat may opt out for its execution. An authorized
  supervisor may disable unified delivery fleet-wide. Both return to the
  conventional path immediately.
- Propose `AOS_WATCH_TIMEOUT_MINUTES=30`. A timeout returns a manual check,
  recovery link and opt-out command. Report confirmed misses separately from
  quiet periods. Zero disables only that timer. A failed watcher still
  triggers bounded takeover or fallback without waiting for a model turn.

| Runtime | How the model gets a turn | Required fallback |
|---|---|---|
| T3 | Track the background command and use its completion notice. Wait on its handle only while running. | Forward through a verified supervisor if the notice route is missing. |
| Claude Code | Use a background Bash task and its completion notice. Return a rearm instruction before the host limit. | Fall back on lost task or unavailable completion. |
| Codex, Grok, Antigravity and other adapters | Require a demonstrated background handle and post-turn completion before relying on direct wake. | Use a verified parent relay or conventional monitoring with explicit direct hints. |

The local latency target ends when the waiting process sees the revision.
Measure harness notification and model scheduling separately.
Test completion after the model yields, lost handles and parent loss per
adapter. A passing script test alone establishes no live harness guarantee.

## Placement across machines

```mermaid
flowchart LR
    A[Machine A CLI and waits] --> Route[One operations API]
    B[Future machine B CLI and waits] -. remote transport plugin .-> Route
    Route -->|Typed requests| Core[One fleet authority]
    Core --> S[(State and pending work)]
    Core -->|Wait and acknowledge| W[Co-located watcher]
    W -->|Read pending work| Core
    W -->|Observe orders| Board[GitHub issue board]
    Core -->|Authorized board operation| Board
```

The solid path runs locally in v0.9.0. A future remote client can use the
same operations, including waits and acknowledgments. Keep one authority for conflicting
claims even when board orders travel through GitHub. See the
[fleet contract and failure tests](fleet.md#future-multi-machine-fleets).

### Independent fleets after v0.9.0

```mermaid
flowchart LR
    A[Director A and platform lane] --> PA[Coordination plugin A]
    B[Director B and deploy lane] --> PB[Coordination plugin B]
    PA <-->|Requests and receipts| GH[Shared GitHub board]
    PB <-->|Requests and receipts| GH
    PA -->|Revalidate requests| L[Fleet A landing queue]
    L --> M[One merger grant for the target]
```

One distributed fleet is the first extension to design. Independent fleets
may be the more common deployment. Each keeps its own authority. Only the
[designated landing fleet](fleet.md#independent-fleets-in-one-repository)
grants merges for their shared target.

## Cutover and acceptance

Use the [spike](spike.md) before cutover. Inventory direct scripts, hooks and
external callers before removing a route. Rehearse with all old writers stopped.
Compare controls, review evidence, assignments, unread orders, rulings and
queued landings. Verify rollback before the first new write and reconcile
afterward. Test history loss, simultaneous waits, failed publication, lease
loss, mixed modes, receiver replacement and stale worktrees. Require the
[isolated multi-process gate](fleet.md#release-gate-for-v090),
[parity checks](parity.md) and [repair checks](state.md) with history off.

### Earlier designs

These changes apply only if this draft is accepted. Keep the [role rules](../2026-12-15-fleet-roles.md)
and [checkout launcher](../2026-12-15-aos-cli.md).

| Prior sections | Proposed change |
|---|---|
| [Fleet supervision](../2026-12-15-fleet-supervision.md) — Runtime contract, Rollout and acceptance | Replace separate collector startup, `watch.sqlite3` and pilot controls with one auto-started watcher service and one opt-in. Keep reconciliation, escalation and single-seat handoff. |
| [Operational event log](../2026-12-15-operational-event-log.md) — Storage and activation, Facts and delivery, Improvement loop and retention | Fold `activity.sqlite` into optional diagnostics. Required deliveries live only in state. |
| [Scoped inboxes](../2026-12-15-scoped-inboxes.md) — Delivery and cost, Persistence, rollout and verification | Move mail and controls into the state transaction. Preserve scopes and acknowledgments. |
| [Telemetry integration](../2026-12-14-telemetry-integration.md) — Ownership and failure boundaries, Read contract and rollout | One CLI diagnostic feed. Keep provider analysis external and verify adapter compatibility. |

## Alternatives

| Alternative | Decision for this draft |
|---|---|
| Keep JSON, prune and index | Benchmark it as the baseline. Pruning alone cannot make separate mail and fleet writes atomic. |
| One database file | Separate history so clearing it or reaching its quota cannot delete live work. |
| Elect one waiting process as collector | A merge can end its thread without warning. Give collection a separate lifetime so one seat can leave without interrupting the rest. |
| Reconstruct production from event history | Use backups and the repair API. A disposable diagnostic stream can omit entire intervals. |
| Make each state plugin own locks, authorization and recovery | Centralize those guarantees. Swap storage through a narrow adapter. |
| Run arbitrary synchronous scripts under the writer lock | Validate proposed changes before locking. Keep external effects outside the transaction. |
| Add a public plugin installer and hosted board restore | Use pinned checkout code and a complete local SDK. Defer distribution and external restore. |
| Require a week of shadow monitoring after upgrade | Measure before cutover. Offer one opt-in watch with immediate fallback. |

## Decisions for review

- Is one A+B cutover with GitHub authority the right release boundary?
- How long should the watcher stay warm after its last subscription expires?
- Which routes can become private after checking the last adopted patch?
- Do the [provisional budgets](spike.md#provisional-budgets) fit a small VPS?

Agree on the requirements before drafting schemas, flags and migration steps.
