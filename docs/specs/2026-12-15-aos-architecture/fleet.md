# Fleet identity, services and placement

[Overview](README.md) · [Plugin contracts](plugins.md) · [State](state.md)

## What travels

The fleet ID identifies a coordination group across checkouts and machines.
The repository ID identifies its work. One repository can host distinct
fleets. Moving a checkout or renaming a machine cannot create a new fleet.

| Scope | Stable contract | Local detail |
|---|---|---|
| Fleet | Fleet and repository IDs, authority epoch, contract version | Primary checkout, database paths and installed release |
| Participant | Stable machine ID, seat ID, execution ID and route generation | Display alias, process ID, harness handle and worktree path |
| Mutation | Actor, scope, operation key, expected revision and cause | Invocation process and local lock |
| Subscription | Fleet, execution, scope, opaque cursor and delivery ID | Socket, pipe or other transport |
| Service | Fleet, service name, instance ID, generation and supported contract | Host, process handle and launch mechanism |

Keep existing seat short codes and machine aliases for people. Resolve them
to verified identities before acting. A path, hostname or PID cannot prove
authority. v0.9.0 accepts one enrolled machine only. Reject accidental use
of a copied store on a different machine. A verified move advances the epoch,
invalidates old routes and reconciles pending effects before activation.

## Service lifecycle

One dedicated watcher runs per opted-in fleet. Each agent owns just its
background wait. The service command shape leaves room for other named
services. New plugins should share the watcher for event sources.
Give each registered source a bounded read budget, a durable cursor and a
domain operation for verifying observations. A failed source cannot advance
past unverified work or delay unrelated sources. Route recovery guidance to
affected clients only.

1. **Ensure.** Resolve the fleet and approved primary installation. An enabled
   `aos watch` checks the service identity and compatible protocol. Concurrent
   first calls share one start reservation. A starting process must establish
   readiness before clients rely on it. Bound the startup wait.
2. **Own the lifetime.** Launch through a host facility that survives the
   initiating thread and its worktree. Use a stable working directory and a
   fleet-scoped read identity. Never depend on the caller's terminal, seat
   exports or cleanup callback. Prove survival in each harness. If unsupported,
   use conventional monitoring and explain why.
3. **Subscribe.** Verify the bound execution and derive its permitted scope.
   Cover outstanding work and new changes without a gap between initial read
   and registration. Use a cursor tied to the fleet epoch and scope. If it
   expires, rescan pending work. Coalesce repeated hints for the same revision.
   A full client buffer must never stall other subscribers.
4. **Deliver.** Waits block on the subscription and check service health.
   Only the watcher checks indexed local changes and shares forge reads.
   Never send a client the whole fleet stream. Pass bounded IDs and reason
   codes. An authorized seat rereads the source. Distinguish transport receipt
   from completing a domain action. An interrupted or unacknowledged delivery
   remains recoverable, even if its wait already exited.
5. **Recover.** State holds the current service generation and expiring lease.
   Renew only while the local loop progresses. On loss, clients race through
   the same ensure operation with bounded backoff. A replacement gets a new
   generation. Reject old publications, cursor advances and stale connections.
   Resume from committed cursors. No shutdown signal or final write is assumed.
6. **Idle.** Drop disconnected subscriptions or expire them after missed
   heartbeats. Keep collecting through a bounded idle grace while agents
   work. Recheck active subscribers before exit. A simultaneous new wait must
   either attach or restart. After idle shutdown, catch up on the next arm.
   Retain the independent safety check for seats that never rearm.

```mermaid
sequenceDiagram
    participant A as First wait
    participant W as Fleet watcher
    participant B as Second wait
    participant S as Core state
    A->>W: Ensure and subscribe
    B->>W: Subscribe
    Note over A: T3 settles the thread without warning
    W->>S: Read pending work for B
    W-->>B: Deliver scoped hint
    Note over W: Separate failure kills watcher before acknowledgment
    B->>S: Ensure replacement on rearm
    S-->>B: New service generation
    B->>W: Reconnect to replacement with cursor
    W->>S: Recheck outstanding work
    W-->>B: Redeliver if still pending
```

`aos service watcher status` is read-only. Report generation, version,
heartbeat age, subscriber count, gaps and next action. Hide private routes.
`aos service watcher start` uses the same ensure path. An authorized
`aos service watcher stop` fences that generation and informs clients.
A normal stop sends current waits to fallback and permits the next wait to restart it. For an upgrade or sustained
opt-out, inhibit starts first. An explicit start cannot override that control.

**Acceptance.** Race first starts, kill the initiating T3 thread without a
signal, then delete its linked worktree. The other wait must receive a new
order under the same service generation. Separately kill the service, race
reconnects and inject a late old result. Require one valid replacement,
no lost work and no duplicate effect. Repeat with a paused lane, a stalled
forge, a slow client, idle shutdown, history off and incompatible versions.

## Future multi-machine fleets

Keep two narrow interfaces available to bundled plugins from the start.

- **Operations.** Route a typed request to the fleet authority. It verifies
  identity, policy, epoch and expected revision and commits changes with
  obligations. Return a typed result or an explicit unknown outcome. A retry
  keeps its operation key across machines. Local worktree operations run on
  the owning machine and return verified evidence through this API.
- **Subscriptions.** Open a scoped stream, resume from a cursor, acknowledge
  a delivery or close. A remote transport can forward these calls to the same
  watcher. Service discovery resolves the configured fleet endpoint. Only the
  designated host may start the service. A disconnected client must never
  create a competing fleet or local grant.

In v0.9.0 both calls stay in the local installation. Keep SQLite private to
the authority. A future transport plugin can call that authority remotely
without changing commands, skills, domain rules or opening SQLite over a
network share. Remote calls require authenticated peers, scoped permissions
and protected transport. Revalidate on the authority side. Defer network
protocols, credential provisioning and host failover to a separate design.

A GitHub board plugin can carry directives, reports and acknowledgments.
Verify repository, board, author, scope and source revision at ingestion.
Reconcile edits, duplicates, rotation and echoes through the existing domain
rules. Concurrent machines may observe the same order. Derive one operation
key from the shared source identity and revision. Each target has its own
receipt. A comment alone cannot serialize a reservation or merger grant.
Any alternative authority must prove atomic conditional writes and fencing
before it can replace the current owner.

During a partition, label cached views stale. Block new claims, renewals and
external writes that cannot verify authority. Use the authority's clock for
lease expiry. Never reclaim an uncertain external effect by timeout alone.
Reconcile it with the destination on reconnect. A new host must fence the
old authority before serving writes.

**v0.9 design check.** Use two simulated machine identities behind a fixture
transport, with one authority. Run the same command and stream tests locally
and through the fixture. Race claims, duplicate an order, lose a reply after
commit, disconnect during a hold, replace a receiver and skew client clocks.
Require one grant, one effective order, no stale acknowledgment and no write
during loss of authority. Keep this test isolated from production enrollment.
No network listener or distributed deployment ships in v0.9.0.
