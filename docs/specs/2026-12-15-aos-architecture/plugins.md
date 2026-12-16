# Plugin contracts and delivery

[Design overview](README.md) · [Events and recovery](events.md) · [Inventory](inventory.md)

## Route a request

A **slot** names a capability with one selected provider. A **subscription**
selects events for a handler. A plugin can provide a slot, subscribe, expose
private commands, or combine those roles. Installing a subscriber never changes
who answers a query.

| Request | Who answers | Rule |
|---|---|---|
| `aos board show` | Selected `board` provider | GitHub coordination issue and verified local cursor |
| `aos board directive` | Same provider | Validate the caller and expected revision, then commit once |
| `aos plugin run github-board status` | Named plugin | Private diagnostics can use provider-specific fields |
| `aos state plan FILE` | Core state manager | Validate each proposed repair with its domain owner |
| `aos events read` | Core | Read authorized history without loading observers or starting watch |
| `board.directive.created` | Every matching subscription | Readers see the same fact when history is enabled |

Reserve `state`, `events`, `service` and `plugin` for core. Use `plugin explain` for
routing and `plugin run NAME` for private commands. The watch slot owns
`aos watch`. Retire pilot and enrollment commands. Keep explicit status and recovery
operations. Migrate the earlier `aos events` telemetry writers to internal
recording. Preserve supported external adapters until clients have switched.
Reject collisions, missing providers, incompatible versions and cycles before
dispatch. Core diagnostics must work even if a plugin cannot load.

## CLI compatibility

Apply this contract to every released route, including pass-through tools,
private plugin commands documented for users, and service management.

- Keep existing command paths, positional arguments, flags, defaults, exit
  codes, stream placement and machine-readable records usable by earlier
  skills through an upgrade. Add optional flags or explicit new subcommands.
  Never reinterpret an existing positional argument as a new subcommand.
  Keep strict output layouts stable. Negotiate a new format explicitly.
- Route old forms through the same typed operations. Keep aliases through the
  supported upgrade window and document any later removal in migration notes.
  Never change a read into a write. Require new capabilities only when the
  caller asks for them. Unknown mutations fail before side effects.
- Use `aos service NAME ACTION` from the first release. Register service names
  uniquely. A provider declares lifecycle operations and compatible protocol
  versions. `aos watch` ensures `watcher` internally. A service name never
  occupies an existing verb or changes its default target.
- Before a bump, replay documented invocations from the last supported skill
  bundle against the new CLI, including errors and parsers. Test existing
  background waits and an older worktree. A compatible client can use the
  approved writer. An incompatible service or reader gets a precise upgrade
  or fallback action. CLI compatibility never permits stale code to write.

For a rolling update, publish the compatible CLI before skills that use new
operations. Let the installer verify required routes and protocol versions
before switching the skill bundle. A partial install must leave a runnable
matched pair. Rehearse interruption in both orders. Keep old invocations
working through the bump, including commands retained in compacted sessions.
A state format change still requires the coordinated cutover.

### Repository composition

Ship a static registry of bundled Python modules with the checkout. Keep the
selection separate from `pr-skills.env`, which supplies settings and policy.
No discovery, downloads or in-process repo scripts. For example,

```json
{
  "slots": {"board": "github-board", "watch": "fleet-watch"},
  "services": {"watcher": "fleet-watch"},
  "hooks": [
    {"sync": true, "match": ["review.plan.*"], "subscriber": "policy:validate"},
    {"sync": false, "match": ["board.directive.requested"], "subscriber": "github-board:publish"}
  ]
}
```

The hook rows document bundled calls. A synchronous hook is a pure domain
check. An asynchronous hook declares required work with an authorized sender.
Both can use ordinary Python functions. Defer a runtime registration system.
To test a replacement, bind a fixture provider to the same slot and run its
contract tests in isolation.

**Trust boundary.** Cooperating agents share an OS account. Guards prevent
mistakes and stale writes. They cannot isolate malicious code running as that
user. Load core and bundled plugins from the same checkout. Compare the
installed release and registry version against the writer pin for all code
that plans or commits authoritative changes. Pin changes require a coordinated
upgrade. A local CLI that writes directly must satisfy that pin.

Clients send a separate request contract version. The authority publishes
its supported range and rejects incompatible calls before mutation. Two
client releases can use one pinned writer during a rolling upgrade.

A stale worktree can still inspect versions. Print the current primary launcher
path and a retry that explicitly targets the original worktree. The approved
launcher verifies common repository, fleet, worktree, seat and execution,
then loads only its own modules. Test mail acknowledgment and PR tracking from
a pre-upgrade branch without rebasing or silently changing the target tree.
Refuse mismatched or unverifiable targets.

For a future remote deployment, resolve one fleet endpoint for all
operations through the [placement contract](fleet.md#future-multi-machine-fleets).
The local installation owns its worktree. Shared operations keep the same
typed inputs, authorization checks and result codes across transports.

## Python interfaces

Use a direct typed request when the caller needs one answer. Use an event when
others may react to a fact. Avoid waiting for a chain of subscribers to answer a query.

The example below shows the semantics of calls inside a plugin.

```python
board = context.require("board", api=1)
result = board.show(context, lane="deploy")
```

- The same operation serves CLI and Python callers. One handler owns validation,
  permissions, data shape and errors. Only the CLI renders prose and exit codes.
  Plugins do not parse shell output, import another plugin's private code or
  reach into its tables.
- Context carries the verified actor, scope, invocation, causal parent, deadline
  and snapshot revision. A nested call keeps those limits. A plugin
  cannot make itself the director by setting an event field.
- An interface lists its operations, required fields, supported revisions and
  whether each operation reads, changes state or requests an external effect.
  Queries have no domain side effects. Reject recursive calls and nested writers.
  A cooperating mutation must join the proposed change set or fail.
- Return a common result with outcome, stable code, typed data, revision or cursor
  when applicable, trace ID and optional next action. Distinguish empty data,
  unavailable evidence, refusal and committed work awaiting delivery. Preserve
  exit 0 for success, 1 for a policy stop and 2 for a broken read or operation.
  A caller must never retry an already committed command to fix publication.
- Require a versioned contract for any plugin capability used by another plugin,
  excluding the private storage seam. Optional fields may be added compatibly.
  Reject an incompatible major version before dispatch. A second provider must
  pass the same behavioral tests before it can own a slot.

## Hook semantics

1. Match exact names or dot-delimited families such as `pr.review.*`.
   Run pure bundled checks in the planner. No I/O, nested events or writes.
   A refusal cancels the proposal. Core rechecks authority at commit.
2. Commit each required obligation with its cause, scope, operation key,
   responsible actor and current preconditions. An obligation records work
   still owed. A lease identifies its current holder, expiry and generation.
   Reuse these two primitives for wakes, publication and landing. Each domain
   owns eligibility, expiry behavior and proof of completion.
3. Only the responsible actor's verified execution can publish. The originating
   command may continue immediately after commit. Before any write, recheck
   the actor, controls, destination, version and approved credential identity.
   Never borrow another caller's credentials. No automatic draining from
   unrelated CLI calls, a background reader or a collector.
4. On interruption, surface pending work to the responsible actor on its next
   check, including conventional monitoring. A replacement must first acquire
   authority through the normal handoff or reassignment rules. Reconcile
   uncertain outcomes against the destination before retry. Record a verified
   receipt and wake the target in one transaction.
5. Best-effort observers run independently through `aos events read`. They
   receive no command authority. With history off there is no observer feed.
   A prototype can compare predicted decisions without changing live work.

### Existing extensions

| Existing entry | Treatment |
|---|---|
| `AOS_WORKTREE_HOOK` | Explicit worktree operation after preparation. Report its outcome separately. |
| `AOS_TEST_USAGE_CMD` | Optional reporting input. Preserve unavailable coverage. |
| `AOS_GATE_RUNNER`, `AOS_VERIFY_CMD` | Run as explicit checks outside the writer. Bind evidence to the checked inputs and retain failure policy. |
| Required reads | Loader resolves configured files and reports missing required inputs before acting. |
| Seat hook | Harness adapter submits bounded inputs through core. Advisory failures cannot authorize a state change. |

### Later mirrors

A repo could eventually select a local board and subscribe GitHub and Linear
to its committed facts. Keep a separate acknowledgment per destination.
An imported revision would enter through the domain API with its original
operation key. Only the selected provider answers `aos board`. Defer mirror
conflict policy, external restore and third-party packages until that use case.

## Evidence for external effects

Bind intent to the actor, target, expected revision and operation key before
dispatch. Keep a destination-visible opaque marker where supported. Check
the destination before retrying any uncertain operation.

| Effect | Evidence to reconcile |
|---|---|
| `launch`, `cancel`, `monitor`, `wake` | Owning harness record for the exact task or delivery, execution and operation. For cancellation verify terminal status. |
| `draft`, `ready` | Target PR, head and observed draft state. Reconcile intervening changes before retry. |
| `post` | Destination comment with the operation marker and matching content digest. Keep the marker through edits. |
| `commit`, `push` | Verified commit and parent in the owning checkout, or exact remote ref and expected SHA for a push. |
| `update`, `merge` | PR identity, prior head, expected base and resulting head or confirmed merge commit and state. |

Classify outcomes as confirmed, absent or unknown. Absence requires a complete
authoritative read and proof no attempt can still complete. A missing marker,
moved ref, partial page or lost host alone leaves the effect unknown. Block
conflicting retries until reconciled.

## Failure cases

| Exercise | Expected result |
|---|---|
| Reviewer runs a query while a director order is pending | No publication or credential use on behalf of the director |
| GitHub accepted an order but the sender lost the response | Verify the existing comment and record one receipt. Keep ambiguous outcomes pending. |
| Sender loses authority before retry | Refuse the write. Expose the unresolved obligation for reconciliation. |
| Pure check fails or another writer changes the snapshot | Commit nothing. Return a typed refusal or conflict. |
| History is full or a reader stops | Deliver required work from state. Report the measurement gap. |
