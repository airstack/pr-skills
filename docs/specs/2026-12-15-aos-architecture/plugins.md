# Plugin contracts and delivery

[Design overview](README.md) · [Events and recovery](events.md) · [Inventory](inventory.md)

## Route a request

A **slot** names a capability with one selected provider. A **subscription**
selects events for a handler. A plugin can provide a slot, subscribe, expose
private commands, or combine those roles. Installing a subscriber never changes
who answers a query.

| Request | Who answers | Rule |
|---|---|---|
| `aos board show` | Selected `board` provider | One authoritative view, local by default |
| `aos board directive` | Same provider | Validate the caller and expected revision, then commit once |
| `aos plugin run github-board status` | Named plugin | Private diagnostics can use provider-specific fields |
| `aos state plan FILE` | Core state manager | Validate each proposed repair with its domain owner |
| `aos events read` | Core | Read authorized history without loading observers or starting watch |
| `board.directive.created` | Every matching subscription | Each receives the same immutable fact and its own delivery identity |

Reserve `state`, `events` and `plugin` for core. Use `plugin explain` for
routing and `plugin run NAME` for private commands. The watch slot owns
`aos watch`. Move the candidate's management actions under explicit
subcommands. Migrate the earlier `aos events` telemetry writers to internal
recording. Preserve supported external adapters until clients have switched.
Reject collisions, missing providers, incompatible versions and cycles before
dispatch. Core diagnostics must work even if a plugin cannot load.

### Repository composition

Use a single checkout manifest. It selects one bundled default per required
slot and lists optional checkout modules, their exports and subscriptions.
No package manager, runtime downloads or discovery by scanning the checkout.
An illustrative configuration follows.

```json
{
  "slots": { "board": "local-board", "watch": "fleet-watch" },
  "hooks": [
    {
      "sync": true,
      "match": ["review.plan.*", "board.directive.created"],
      "subscriber": "policy:validate"
    },
    {
      "sync": false,
      "match": ["board.directive.*", "board.report.*"],
      "subscriber": "github-board:publish",
      "delivery": "required"
    },
    {
      "sync": false,
      "match": ["pr.*", "watch.*"],
      "subscriber": "audit:observe",
      "delivery": "best-effort"
    }
  ]
}
```

`policy:validate` means an exported Python function in bundled code. Treat
checkout modules as trusted code requiring approval. Resolve them from the
same checkout as the launcher. Verify the effective core, manifest, module
contents and API versions against the fleet's approved pin **before loading
plugin code**. A mismatch permits core diagnostics and isolated fixture tests
only. A worktree cannot activate a new plugin or change shared state by editing
its manifest. Coordinate pin changes across writers during upgrade.

## Python interfaces

Use a direct typed request when the caller needs one answer. Use an event when
others may react to a fact. Avoid waiting for a chain of subscribers to answer a query.

```mermaid
flowchart LR
    Caller[CLI or plugin] --> Router[Resolve slot and operation]
    Router --> Board[Selected board provider]
    Board --> State[Core state API]
    Board --> Result[One typed result]
    Result --> Caller
    Board -. committed fact .-> Hooks[Subscriptions]
    Hooks --> Mirror[Remote mirror]
    Hooks --> Observer[Experimental observer]
```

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
  including storage adapters. Optional fields may be added compatibly.
  Reject an incompatible major version before dispatch. A second provider must
  pass the same behavioral tests before it can own a slot.

## Hook semantics

| Property | Synchronous | Asynchronous |
|---|---|---|
| When | Before locking, against proposed facts | After commit, against immutable facts |
| Purpose | Validate a proposed change set | Publish, notify, analyze or compare |
| Failure | Abort the whole mutation | Keep committed state. Retry required work or report an observer gap |
| Allowed work | Pure bundled functions over bounded inputs | External calls within declared scope and budgets |
| Delivery | Deterministic order, once per match per attempt | Required work is at least once. Best effort may be dropped |

Match exact event names or a trailing `.*` over descendant segments. `pr.*`
includes `pr.review.submitted`, and excludes `project.*`. Matching two patterns
in one registration invokes its handler once. Give each registration a stable
identity. Resolve sync order explicitly and reject ambiguous dependencies.
Run the same input in the same order on retry. No handler can silently rewrite
the proposed fact. New facts must identify their cause.

In v0.9 only bundled hooks may participate synchronously. Core passes immutable
proposals and a bounded snapshot to pure validators. The result is allow or
refuse with a stable reason. No writes, network, commands, publication, recursion
or event emission. A failed validator stops the command before locking.
All related mutations come from the domain planner. Core commits them together
only after rechecking the snapshot. See [validation](state.md#validation).

Run best-effort subscribers outside the invoking CLI. A collector or explicit
observer process can consume a bounded feed. Without a consumer the observation
may be lost. Never create a new persistent process per subscriber or silently
promote an observer to required delivery.

Required async work becomes an obligation in the same state commit, including
the minimal payload, stable operation key and destination. Deliver after releasing
the writer. A CLI call can drain a bounded amount of work. The optional collector
can also drain it. Without a collector or a running command, pending work waits.
Expose backlog, oldest age, last error, manual drain and retry. No extra daemon
per plugin. Removing a subscriber with pending required work requires explicit
reconciliation. Retrying must preserve its original destination and operation key.

A CLI drainer and the collector may race. Require one current sender per
destination and operation. Claim work under the state writer, send outside
the lock and accept receipts only for that claim. After loss of the sender,
reconcile the prior attempt before takeover. A lease timeout alone does not
prove that a remote write stopped. Serialize dependent revisions per destination
and object. Use conditional writes when available. If an older write may still
arrive and the target cannot guard revisions, pause that stream until reconciled.
Do not promise exactly-once publication to an uncooperative destination.

## Multiple mirrors

As a substitution test, publish to GitHub and a second fake destination while `aos board show` still reads
local state. Each mirror owns its external mapping and cursor through the state
API. Only a designated provider reads a given remote feed for the fleet.
Record which local revision produced each remote revision.

1. A local directive commits at revision 12. Both mirrors receive it. GitHub
   succeeds. Linear remains pending. Retry only Linear.
2. GitHub reports that same change. Match its stable external ID and revision
   to the publication receipt. Record observation without issuing another order.
3. A human edits the remote item. The plugin submits a new observation with
   attribution, source revision and known local base. Verify identity, scope
   and import policy. A recognized edit can produce a new local revision.
   A stale base or conflicting mirrors require reconciliation. Never use arrival
   time to determine authority.

A mirror cannot recreate private controls or grant authority. A one-off script
can use [the repair API](state.md) to populate a fresh, paused fleet from
verified data. External restore providers are deferred.

## Failure cases

| Inject | Required result |
|---|---|
| Second sync hook refuses after the first approves | No domain mutation, wake, publication or successful domain event |
| Process dies after commit and before sending | One pending delivery with the original payload and key survives history deletion |
| Mirror accepts a post but its reply is lost | Check remote evidence before retry. If uncertain, stop that delivery for reconciliation |
| Observer fails or emits a recursive event | Bound the failure, diagnose its cause and let unrelated subscribers proceed |
| Registry changes during a call | Finish under one resolved version or refuse before commit. Never mix providers |
| Collector and CLI drain the same post to a target without deduplication | One sender wins. An uncertain takeover checks the destination before sending |
| Delay revision 12 while revision 13 is pending | No late overwrite of revision 13, even without conditional writes |
| Two repairs race | At most one applies against the expected current revision |
