# AOS on one machine

Proposed 0.9 changes are in the [CLI and repository plugin design](docs/specs/0.9-cli/README.md). Examples there describe the target behavior.

A Git common directory selects one enrolled fleet. Its authority lives in
`aos/state.sqlite`. Each checkout supplies a pinned runtime. A trusted
local operator enrolls a host and repository. Seat commands specify the
logical seat and current execution, and the authority checks their binding.
The offline workspace replaces enrollment with a private development directory.

## Trace a command

```mermaid
sequenceDiagram
    participant C as CLI or SDK
    participant D as Dispatcher
    participant P as Bundled provider
    participant S as State
    participant H as Diagnostics
    C->>D: Versioned operation and caller
    D->>D: Check envelope, slot, payload and authority
    D->>P: Plan from current resources
    P-->>D: Changes, required notifications and result
    D->>S: Recheck reads under one writer lock
    alt Current
        S->>S: Commit changes, receipts and pending work
    else Changed
        S-->>D: Conflict, no partial writes
    end
    D-->>H: Optional bounded trace after result
    D-->>C: Outcome, code and data
```

Follow a CLI route from [the lazy command table](aos/routes.py) to its
command module. A domain command supplies arguments to the same
[engine](aos/core/engine.py) as [the SDK](aos/sdk.py). Some commands
also orchestrate local Git, files or forge reads. The [registry](aos/core/registry.py)
resolves the [selected slots](aos/plugins.json) against [bundled code](aos/bundle.py).
Run `aos schema` for actual operation versions, access rules, types and
hook bindings. Adding a provider requires code review and a new pin.

[State](aos/core/state.py) owns transactions. A planner records the keys
and ranges it reads. An unrelated write can advance the fleet revision
without invalidating that plan. Required wake obligations survive deleting
[diagnostic history](docs/history.md). Retired execution fences and evidence
needed for reviewer independence remain current constraints.

## Trace a wake

```mermaid
flowchart LR
    A[Bound seat] -->|watch| C[Waiting client]
    C -->|Ensure once| W[Shared watcher]
    W -->|Bounded observations| P[Provider operations]
    P -->|Atomic changes and wakes| S[(State)]
    S -->|Version changed| W
    W -->|Scoped delivery or fallback| C
    C -->|Hint| A
    A -->|Read subject and act| P
    A -->|Ack exact delivery| P
    I[Independent switch] -->|Inspect obligations| S
```

The [service](aos/worker.py) runs separately from the waiting seat. It owns
no director or merger grant. An interrupted wait leaves current work
pending. A successor receives new delivery IDs. Acknowledging a wake
does not acknowledge mail, approve a PR or authorize an external effect.
The [independent switch](docs/supervision.md) works without the worker.
A harness must still turn process completion into a model turn.

## Trace a public action

The responsible actor prepares durable intent before an external write.
Forge I/O occurs outside the state transaction. A missing reply requires
destination evidence before retry. See [board publication](docs/board.md),
[tag verification](docs/tags.md) and [landing](docs/review.md) for their
specific evidence. Polling cannot issue grants.

The [pipe probe](scripts/check-boundary.py) gives a separate client no
access to the store. It tests the operation boundary for a future remote
transport. Network authentication, remote enrollment, host failover and
coordination between independent fleets remain separate designs.
