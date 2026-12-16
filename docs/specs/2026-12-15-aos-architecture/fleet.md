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
| Service | Fleet, service name, generation and supported contract | Host, process handle and launch mechanism |

Keep existing seat short codes and machine aliases for people. Resolve them
to verified identities before acting. A path, hostname or PID cannot prove
authority. Read a host ID from local user state outside the checkout and
fleet backup. Compare it to the enrollment in the store before writing.
Refuse missing or mismatched IDs on an existing fleet. Never enroll a copied
store automatically. v0.9.0 accepts one machine per fleet.

A move is manual. Prove the old authority stopped, verify the destination,
advance the epoch, invalidate old routes and reconcile pending effects before
activation. A timeout cannot authorize a move. Defer automatic failover.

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

Kill a seat after delivery but before acknowledgment. Redeliver outstanding
work to its verified successor and refuse the old token. Also settle a root
mid-merge. An authorized replacement supervisor or operator must confirm
shutdown and reconcile the PR before permitting another grant.

## Future multi-machine fleets

Both models below come after v0.9.0. Preserve the same commands in each.

### One distributed fleet

Prioritize one authority with its watcher on the same host. A plugin could
route calls over a private network such as Tailscale. Use one operations API,
including blocking `wait(scope, cursor, timeout)` and `ack(delivery)`. The
authority ensures its watcher is running. Only the authority accesses SQLite.
A delivery binds the execution, subscription and exact reason revisions.
A lost connection cannot create a second authority.

Carry contract version, fleet, epoch, authenticated actor context, scope,
deadline budget and cause explicitly. Verify identity and permissions at
the authority. Keep requests independent of the caller's environment and
filesystem. Use protected transport and authenticated peers. Defer network
protocols and credential provisioning. Launch children on their supervisor's
machine until scoped remote execution exists. The owning machine must answer
liveness probes. An unreachable machine leaves its effects unresolved.

### Independent fleets in one repository

Two directors can run separate lanes with separate stores and watchers.
A coordination plugin can exchange orders, reports, landing requests and
receipts through a GitHub issue. Configure disjoint lane ownership, accepted
peers and exactly one landing fleet per shared target. Scope discovery,
tags and board rotation by repository and fleet. A shared board must name
each intended recipient. Never assume one director per repository.

Only the landing fleet can issue grants for that target. Other fleets submit
the PR, exact head and evidence for revalidation. Apply this rule to every
participating merge path, including standalone admission on the shared target.
Uncoordinated repositories keep ordinary standalone behavior. If ownership
is ambiguous or the landing fleet is unavailable, keep the request pending.
Changing owners requires a coordinated stop, reconciliation of outstanding
grants and agreement on a new ownership epoch. No election by comment or
timeout. Defer peer trust and enforcement details to the plugin design.

### Board identity

Use the repository and stable comment node ID to identify one order. Keep
the source revision separately. After acceptance, flag edits for review and
require a new explicit superseding order to change instructions. Repeated
observations or board rotation cannot execute an order twice. Track each
recipient's receipt separately.

A GitHub account can represent several seats. Filter by account, then verify
the originating fleet, epoch, execution, lane and authority against the
issuer's records or a trusted peer attestation. A tag alone proves nothing.
Treat unverifiable orders as hints. Keep local policy and holds in force.

### Lease loss and uncertain writes

Use one injectable clock interface. The authority grants a duration and
generation. The holder measures from request **send** on its monotonic clock,
subtracts a safety margin and stops on expiry or uncertain clock continuity.
Reject delayed grants and writes whose bounded duration exceeds the time left.
Recheck controls and authority immediately before the effect. Refuse new
claims, renewals and writes while disconnected. Label cached reads stale.

Only the authority decides expiry. Before replacement require proof of
shutdown or expiry plus the maximum in-flight interval. In either case
reconcile every uncertain external effect first. GitHub cannot enforce a
local lease generation. A client timeout cannot prove a remote merge stopped.
Without a reliable bound or shutdown proof, hold the grant for operator
reconciliation. Fence old results while preserving evidence for reconciliation.

### Release gate for v0.9.0

Run two simulated clients and one authority in separate processes. Isolate
working directories, home directories and environments. Deny clients direct
access to the authority store. Exchange versioned JSON over pipes. Inject
independent clocks. Run the same operations locally and through this fixture.

- Mix two supported client versions. Refuse an unsupported request before
  mutation. Copy the store to another host and verify refusal.
- Race claims, partition a holder just before expiry and delay its merge
  response. Require one grant until reconciliation, even with skewed clocks.
- Lose a reply after commit. Retry before and after pruning. Require one
  effect. Observe two revisions of one order and require one acceptance.
- Disconnect during a hold, replace a receiver and reject stale acknowledgments.
  Check that a client cannot infer authority from its environment.

This gate exercises portable contracts. Production enrollment stays local.
Defer live networking and cross-fleet coordination to later releases.
