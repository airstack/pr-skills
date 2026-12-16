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
Test atomicity, contention and crash recovery with real SQLite processes.
Keep backend calls replaceable without changing domain code. Do not make a new backend reimplement seat fencing,
review policy or landing. Verify compatibility or migrate offline before
switching stores. Never treat a missing store as an empty live fleet.

## Validation

Prefer **msgspec** for typed requests, configuration, event envelopes,
plugin results and domain records, subject to the [offline comparison](spike.md#validator-comparison).
Use its typed decoding or strict conversion at input boundaries. Reject unknown
fields on mutations. Constructing a Python object alone is insufficient.
Use immutable records for accepted facts. Return stable error codes and field
paths without echoing private inputs.

Keep the schema contract independent of Python class names, object identity
and SQLite layout. Specify field types, bounds, required fields, versions and
unknown-field policy. Older readers may ignore explicitly optional additions.
Reject unknown versions of authority-bearing inputs. Use JSON examples as
cross-language fixtures. Defer binary encoding until profiling justifies it.

Validate shape before locking. Domain checks still own scope, eligibility
and permissions. A remote authority must validate inputs again on receipt.

1. Decode the request and verify the actor. Read a committed snapshot and
   identify the affected records. Gather external evidence outside the lock.
2. The domain proposes one bounded change set, including required deliveries.
   Run pure bundled checks as part of planning.
3. Acquire the single writer. Check the epoch, approved pin, authority,
   execution, controls, expiry, operation key and revisions of affected
   records. Recheck absence and membership predicates such as no active
   merger or no hold on this PR. The fleet revision orders commits only.
4. If stale, unlock and return a conflict. Otherwise commit once and release.
   No external calls, plugin callbacks or unbounded work under the lock.
5. The watcher can now read committed work. Only its authorized sender can publish.
   External writes still need current authority and the appropriate head or
   destination precondition at the write boundary.

Test a slow landing plan while unrelated seats commit continuously. It must
still commit. Inserting a relevant hold or competing grant during that same
read must block it. Return a typed conflict or lock timeout before mutation.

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
| Service lease, waits, pending notifications and source cursors | Fence a lost service, repair delivery, reset a cursor and rescan without repeating an external write |
| Derived data and new plugin resources | Rebuild indexes or cached facts. Each plugin declares inspection and repair operations before it can own state |

An authorized agent can use these operations within its existing scope.
Changing fleet identity or authority, breaking a lease or importing across
domains requires an operator and a quiescent affected scope. Ordinary repairs
must not silently expand a seat's powers. Return the missing permission or
evidence on refusal.

### A repair session

Use existing domain commands for ordinary repairs. Reserve plan and apply
for operator interventions such as rotating the epoch or breaking a lease.
Every resource supports inspection and a safe repair through one of these paths.

1. Use `aos state describe` to find the resource, schema, revision and supported
   operations. Use `aos state export` for a read-only snapshot of the authorized scope. Sensitive fields stay restricted.
2. Use `aos state plan FILE` to dry-run a batch of existing domain operations, changes, dependent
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

The API must cover all resources. Defer a fresh rebuild script and external
restore providers. If evidence is missing, block the affected actions.

### Fence old writers

Inventory all checkouts, processes, hooks and schedules. Quiesce them before
conversion. Test the old binaries against a disposable converted fleet.

| Old path | Required refusal |
|---|---|
| `fleet.json` | Leave an incompatible schema marker at every old location. Verify that the old loader refuses. |
| Mail SQLite | Replace the old path with a non-database tombstone after backup. Test open, create and migration paths. |
| Board JSON, landing files, seat records and independent hooks | No shared schema check exists. Isolate old directories and disable unguarded writers. Test writes including atomic rename from a linked worktree. |

A marker cannot stop an already open handle or an external GitHub write.
Require shutdown proof and disable old schedules and receivers before swapping
paths. Apply the [old writer gate](parity.md#old-writer-gate) per reachable
entry point. An open branch with a proven refusal can remain. Restore the
matched backup only before the first new write. After that, reconcile before
recovery.
