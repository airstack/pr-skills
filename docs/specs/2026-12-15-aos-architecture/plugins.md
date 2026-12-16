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
| `aos plugin github-board status` | Named plugin | Private diagnostics can use provider-specific fields |
| `aos state restore --plugin linear` | Selected `state` provider | Ask the named importer for evidence, then use the common recovery policy |
| `aos events read` | Core | Read authorized history without loading observers or starting watch |
| `board.directive.created` | Every matching subscription | Each receives the same immutable fact and its own delivery identity |

Resolve the longest registered command path. Reserve core verbs and the explicit
`plugin NAME` path. Bind bare domain verbs to a slot. Require exactly one compatible
provider for each required slot, including `state`. Bundled defaults count as an
explicit selection in the resolved configuration. Reject ambiguous bindings,
unsupported versions, missing dependencies and dependency cycles before writes.
A failed provider may not silently redirect a write to another store.
Core diagnostics must still explain a broken installation.

### Repository composition

The repo selects a reproducible set of bundled and local packages. Each package
declares a unique ID, version, supported core API, provided and required interfaces,
event types, hooks and private commands. Pin the resolved versions and sources.
Use the same set across participating worktrees. Refuse incompatible writers
during an upgrade. A changed provider needs an explicit migration or proof it
can read the existing state. Never auto-initialize an empty replacement.

An illustrative configuration follows. Exact file format, discovery and Python
signatures belong to the implementation spec.

```json
{
  "plugins": {
    "fleet": "bundled:state",
    "local-board": "bundled:board",
    "github-board": "./plugins/github-board",
    "policy": "./plugins/policy",
    "audit": "./plugins/audit"
  },
  "slots": { "state": "fleet", "board": "local-board" },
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

Here `policy:validate` names an exported Python function in an approved package.
Treat local Python as trusted executable code. Load only approved definitions
from the primary checkout. A PR's worktree must not change the active plugin set
just by editing its manifest. Make package changes inspectable before activation.
A repo can test a replacement against a disposable fleet and recorded inputs
without changing the live binding.

## Python interfaces

Use a direct typed request when the caller needs one answer. Use an event when
others may react to a fact. Avoid waiting for a chain of subscribers to answer a query.

```mermaid
flowchart LR
    Caller[CLI or plugin] --> Router[Resolve slot and operation]
    Router --> Board[Selected board provider]
    Board --> State[Selected state provider]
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
  and current transaction, if any. A nested call keeps those limits. A plugin
  cannot make itself the director by setting an event field.
- An interface lists its operations, required fields, supported revisions and
  whether each operation reads, changes state or requests an external effect.
  Queries have no domain side effects. Reject recursive calls and nested writers.
  A cooperating mutation must share the outer transaction or fail.
- Return a common result with outcome, stable code, typed data, revision or cursor
  when applicable, trace ID and optional next action. Distinguish empty data,
  unavailable evidence, refusal and committed work awaiting delivery. Preserve
  exit 0 for success, 1 for a policy stop and 2 for a broken read or operation.
  A caller must never retry an already committed command to fix publication.
- Require a versioned contract for any plugin capability used by another plugin,
  including named import sources. Optional fields may be added compatibly.
  Reject an incompatible major version before dispatch. A second provider must
  pass the same behavioral tests before it can own a slot.

## Hook semantics

| Property | Synchronous | Asynchronous |
|---|---|---|
| When | Before local commit, against proposed facts | After commit, against immutable facts |
| Purpose | Validate or stage state in the same transaction | Publish, notify, analyze or compare |
| Failure | Abort the whole mutation | Keep committed state. Retry required work or report an observer gap |
| Allowed work | Bounded local logic through the transaction API | External calls within declared scope and budgets |
| Delivery | Deterministic order, once per match per attempt | Required work is at least once. Best effort may be dropped |

Match exact event names or a trailing `.*` over descendant segments. `pr.*`
includes `pr.review.submitted`, and excludes `project.*`. Matching two patterns
in one registration invokes its handler once. Give each registration a stable
identity. Resolve sync order explicitly and reject ambiguous dependencies.
Run the same input in the same order on retry. No handler can silently rewrite
the proposed fact. New facts must identify their cause.

Only trusted transaction participants may run synchronously. A synchronous
subscriber receives the proposed event and a restricted transaction context.
It can refuse or stage a bounded change. Forbid network calls, independent file
writes, external commands and nested commits. If an arbitrary script cannot meet
this contract, it must run asynchronously. Python code in the same process is
trusted. The interface alone does not isolate it or guarantee a hard timeout.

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

## Multiple mirrors and import

A deployment can publish to GitHub and Linear while `aos board show` still reads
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
4. A restore preview identifies the source, coverage, omissions, conflicts and
   proposed changes. Applying it requires operator authority, stopped competing
   writers, a backup and unchanged input revisions. Revalidate on apply. Emit
   new import events with provenance. Do not repeat external effects or echo the
   import to its source. Other mirrors follow explicit publication policy.

A board snapshot cannot prove private holds, pending operations, execution fences
or merge authority. Missing evidence stays unknown. Never let a board restore
clear these protections or authorize a launch, merge or resume.

## Failure cases

| Inject | Required result |
|---|---|
| Second sync hook refuses after the first stages a change | No domain mutation, wake, publication or successful domain event |
| Process dies after commit and before sending | One pending delivery with the original payload and key survives history deletion |
| Mirror accepts a post but its reply is lost | Check remote evidence before retry. If uncertain, stop that delivery for reconciliation |
| Observer fails or emits a recursive event | Bound the failure, diagnose its cause and let unrelated subscribers proceed |
| Registry changes during a call | Finish under one resolved version or refuse before commit. Never mix providers |
| Collector and CLI drain the same post to a target without deduplication | One sender wins. An uncertain takeover checks the destination before sending |
| Delay revision 12 while revision 13 is pending | No late overwrite of revision 13, even without conditional writes |
| Two restores race | At most one applies against the expected current revision |
