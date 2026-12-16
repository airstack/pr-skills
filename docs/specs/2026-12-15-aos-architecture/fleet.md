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
| Wait | Fleet, execution, scope, opaque cursor and delivery ID | Socket, pipe or other transport |
| Service | Fleet, service name, generation and supported contract | Host, process handle and launch mechanism |

Keep existing seat short codes and machine aliases for people. Resolve them
to verified identities before acting. A path, hostname or PID cannot prove
authority. Resolve the enrolled host ID from a machine-local location configured
at setup, outside checkout and fleet backups. Pass the same absolute location
to sandboxed callers regardless of their home directory. Compare the ID
with the enrollment in the store before writing.
Refuse missing or mismatched IDs on an existing fleet. Never enroll a copied
store automatically. v0.9.0 accepts one machine per fleet. A full host
clone can copy the ID too. Treat clones as offline until re-enrollment.
When a board is active, verify its fleet and authority epoch before resuming
writes. Standalone work requires no board.
A conflicting claim blocks activation. Identical clones cannot be distinguished
by copied data alone. Require shutdown proof before activating a restored copy.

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
3. **Wait.** All callers use `wait(scope, cursor, timeout)` through core.
   Verify the execution and derive its permitted scope. Check pending work
   and arm the wait without a gap. Return bounded hints and a cursor, a
   timeout or a typed failure. A stale cursor causes a rescan. Never hold
   the writer while waiting. The watcher shares forge reads and checks
   indexed changes. A slow client cannot delay another wait.
4. **Acknowledge.** Call `ack(delivery)` on the same API. Bind the delivery
   to the fleet epoch, execution, scope and exact reason revisions. Repeating
   an acknowledgment is harmless. Acknowledging a hint cannot complete the
   domain action. Keep unacknowledged work recoverable after a lost reply.
5. **Recover.** State holds the current service generation and expiring lease.
   Renew only while the local loop progresses. On loss, clients race through
   the same ensure operation with bounded backoff. A replacement gets a new
   generation. Reject old publications, cursor advances and stale connections.
   Resume from committed cursors. No shutdown signal or final write is assumed.
6. **Idle.** Release a wait when it returns, disconnects or reaches its
   deadline. Keep collecting for a bounded grace after the last wait.
   Recheck active waits before exit. A racing call attaches or restarts.
   Catch up on the next arm. Keep the independent safety check.

```mermaid
sequenceDiagram
    participant A as Seat A
    participant B as Seat B
    participant C as Fleet authority
    participant W as Watcher
    A->>C: Wait
    C->>W: Ensure and wait
    B->>C: Wait
    C->>W: Wait
    Note over A: T3 settles the thread without warning
    W-->>C: Pending work for B
    C-->>B: Return scoped hint
    Note over W: Watcher dies before acknowledgment
    B->>C: Wait again with cursor
    C->>W: Ensure replacement and check pending work
    W-->>C: Unacknowledged revision
    C-->>B: Redeliver
    B->>C: Acknowledge revision
```

`aos service watcher status` is read-only. Report generation, version,
heartbeat age, active wait count, gaps and next action. Hide private routes.
`aos service watcher start` uses the same ensure path. An authorized
`aos service watcher stop` fences that generation and informs clients.
A normal stop sends current waits to fallback and permits the next wait to
restart it. For an upgrade or sustained opt-out, inhibit starts first. An explicit start cannot override that control.

**Acceptance.** Race first starts, kill the initiating T3 thread without a
signal, then delete its linked worktree. The other wait must receive a new
order under the same service generation. Separately kill the service, race
reconnects and inject a late old result. Require one valid replacement,
no lost work and no duplicate effect. Repeat with a paused lane, a stalled
forge, a slow client, idle shutdown, history off and incompatible versions.

Kill a seat after delivery but before acknowledgment. Redeliver outstanding
work to its verified successor and refuse the old token. Also settle a root
mid-merge. An authorized replacement supervisor or operator must confirm
shutdown and reconcile the PR before permitting another grant. Alert the
next supervisor or, for a lost root, the operator. Keep queued owners informed.

## Future multi-machine fleets

Both models below come after v0.9.0. Preserve the same commands in each.

### One distributed fleet

A future transport plugin can route the same typed operations to one
authority over a private network. The watcher stays with that authority.
The authority handles mutations. Local worktree actions run where the
checkout lives and return verified evidence through the API. Authenticate
peers and verify permissions at the authority. A disconnected caller can
inspect stale views and report the outage. It cannot issue local grants
or use fallback monitoring to bypass an authority check.

### Independent fleets in one repository

Scope portable IDs by repository, fleet and epoch. Treat board issues and
tags that cannot be bound to this fleet as hints. A comment alone cannot
serialize a reservation or merger grant. Defer the coordination model,
including whether one director handles triage, to a later design.

### Board identity

Identify an order by its verified operation marker within the repository
and originating fleet. Preserve the marker across retries and board rotation.
For unmarked orders use the original comment node ID and retain that mapping
on rotation. Treat a conflicting payload as a discrepancy. Flag edits after
acceptance and require an explicit superseding order. Keep receipts per target.

An account can represent multiple seats. Verify the issuing execution,
epoch and scope against fleet state. An author name alone grants nothing.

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

Run a client and authority in isolated processes with separate working
directories, homes and environments. Deny the client direct store access.
Round-trip typed operations, including blocking waits and acknowledgments,
over a JSON pipe. Compare results with local calls. Carry version, actor,
scope, deadline budget, cause and expected revisions explicitly. Verify
permissions at the authority. Never depend on ambient client state.

Test a sandboxed home, incompatible request, copied store, lost reply,
duplicate order, stale acknowledgment and retry after pruning. Keep local
lease, crash and concurrent writer tests. Defer network partitions, simulated
remote clocks, multi-host upgrades and cross-fleet policy to a later spec.
