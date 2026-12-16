# State management and repair

[Overview](README.md) · [Plugins](plugins.md) · [Parity](parity.md)

## One owner for each guarantee

| Owner | Contract |
|---|---|
| Core state manager | Identity, approved writer pin, revision checks, one serialized commit, fences, atomic obligations, repair planning and recovery |
| Storage adapter | Consistent snapshots, indexed reads and atomic conditional writes across processes. Report conflict or failure without partial changes |
| Domain plugin | Resource schema, invariants, supported operations, required notifications and reconciliation rules |
| CLI and Python SDK | Call the same authorized operations and return the same typed results |

Ship one local SQLite adapter. Keep its API private to the state manager.
A test adapter must pass the same transaction and conflict cases without
changing domain code. Do not make a new backend reimplement seat fencing,
review policy or landing. Verify compatibility or migrate offline before
switching stores. Never treat a missing store as an empty live fleet.

## Validation

Use one schema validation library at CLI, SDK and plugin boundaries. Reject
unknown or malformed mutations. Return field paths and stable error codes.
Reuse validated types across the call. Choose the library after measuring
startup cost, validation throughput, error quality and packaging on supported
machines. Include a small standard-library implementation in the comparison.

1. Decode the request and verify the actor. Read a committed snapshot and
   identify the affected records. Gather external evidence outside the lock.
2. The domain proposes one bounded change set, including required deliveries.
   Run schema checks, domain checks and bundled pure sync hooks before locking.
3. Acquire the single writer. Recheck fleet identity and epoch, approved pin,
   relevant revisions, current authority, execution, controls, expiry and
   duplicate operation key. Include negative reads such as an absent lease.
   Compare the fleet revision if narrower checks cannot prove consistency.
4. If anything changed, unlock and refuse or replan with a bounded retry.
   Never reuse a stale authorization. Otherwise commit all changes together
   and release the writer. Run no plugin callbacks under the lock.
5. Notify waiting clients and dispatch required work from committed state.
   External writes still need current authority and the appropriate head or
   destination precondition at the write boundary.

## Complete access without SQL

Every durable resource must be discoverable, inspectable and repairable through
the CLI or SDK. This includes the core's own metadata and plugin-owned state.
No operational field may require manual database editing. A supported repair
may recompute, invalidate or reissue a value instead of accepting an arbitrary
replacement. In particular, never set an execution live or invent a receipt
by editing a row.

| Resource group | Required repair capability |
|---|---|
| Fleet identity, configuration pin, revisions and fences | Verify identity, migrate the pin, rotate epoch and invalidate stale claims |
| Seats, executions, routes, assignments and reservations | Reconcile actual receivers, fence or rebind, release a verified abandoned reservation |
| Board, orders, lanes, inbox, acknowledgments and controls | Import validated facts, correct scope, reconcile an unread order, explicitly release a named control |
| Plans, attestations, classifications and decisions | Invalidate and replan, supersede or reconcile under the original actor rules. Never manufacture an approval |
| Queue, offers, leases, effects and deduplication keys | Withdraw, reselect or reconcile against external proof. Refuse an ambiguous retry |
| Collector lease, subscriptions, waits, pending notifications and mirror cursors | Fence a lost collector, repair delivery, reset a cursor and rescan without repeating an external write |
| Derived data and new plugin resources | Rebuild indexes or cached facts. Each plugin declares inspection and repair operations before it can own state |

An authorized agent can use these operations within its existing scope.
Changing fleet identity or authority, breaking a lease or importing across
domains requires an operator and a quiescent affected scope. Ordinary repairs
must not silently expand a seat's powers. Return the missing permission or
evidence on refusal.

### A repair session

1. Use `aos state describe` to find the resource, schema, revision and supported
   operations. Inspect just the affected scope. Sensitive fields stay restricted.
2. Use `aos state plan FILE` to preview typed operations, changes, dependent
   invalidations, unresolved evidence and notifications. Planning writes nothing
   to operational state. A plan conveys no authority.
3. Use `aos state apply PLAN` to verify the actor, scope, plan contents and
   revisions again. Refuse a stale or partial plan. Return the resulting revision
   and a redacted summary. On interruption, check the operation key before retry.
4. Read the affected scope back and verify invariants. Emit normal committed
   facts with repair provenance. Never resend an external effect just because
   its receipt was imported.

Acceptance requires a round trip through a public operation for every resource
in the [store map](parity.md). Exercise success, refusal, stale preview and
retry with history disabled. Compare CLI and SDK outcomes. A new plugin with
unrepairable persistent fields fails the contract check.

## Recovery

Stop writers and verify a backup of current state. Restore to an isolated
location and reconcile external operations, holds and receiver shutdown.
Require explicit activation and a new fence before resuming. History can be
absent throughout.

For a fresh rebuild, an operator can use the same SDK to populate an empty,
paused fleet from external evidence. Start with a separate target. Preserve the
original until verification succeeds. Missing evidence stays unknown and
blocks affected actions. Test with a small script that reconstructs a board,
assignments and a hold without SQL or outgoing publications. No general
GitHub or Linear restore plugin is required in v0.9.
