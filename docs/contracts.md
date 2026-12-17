# AOS runtime contracts

Start with the [directive example](../README.md#follow-a-directive).
Run `aos schema` for the current manifest, operations, hook bindings and
wire types. Use `aos schema review.plan` to see just one payload, its
result schema, allowed roles, event and retry rule. Both commands work without a database.

## Choose a provider

[plugins.json](../aos/plugins.json) maps each slot to one provider and each
service to its owner. A workspace can supply a complete `plugins.json`
before first use. The runtime ships one implementation per slot. To try an
alternative, register a second descriptor in [bundle.py](../aos/bundle.py)
and select its ID in a fresh workspace. Configuration contains no import
paths. The [registry](../aos/core/registry.py) checks dependencies, operation
names, event matches and service ownership. The writer pin covers the
published registry and writer contract. The installed artifact digest
identifies the build independently. [Compatible builds](packaging.md#change-writers-on-an-enrolled-store)
can overlap without a pause or migration. Each checkout keeps its own launcher.

| Slot | Responsibility |
| --- | --- |
| [seat](../aos/plugins/seats/) | Enforce parent roles, reserve routes and fence executions. |
| [protocol](../aos/plugins/protocol/) | Record the latest read digest per execution. |
| [control](../aos/plugins/controls/) | Apply holds and authorize releases. |
| [board](../aos/plugins/board/) | Verify posts, track rotation and deliver orders and reports. |
| [inbox](../aos/plugins/inbox/) | Route messages and record consumption. |
| [review](../aos/plugins/rounds/) | Check roster independence, packages and attestations. |
| [landing](../aos/plugins/landing/) | Gate grants and reconcile uncertain landings. |
| [watch](../aos/plugins/watch/) | Fence the shared watcher and scope notifications. |
| [supervision](../aos/plugins/supervision/) | Track progress, stalled work and supervisor alerts. |
| [scheduler](../aos/plugins/scheduler/) | Reserve work, track PR evidence and route changes. |
| [decision](../aos/plugins/decisions/) | Route rulings and escalate overdue requests. |
| [effect](../aos/plugins/effects/) | Journal external attempts and outcomes. |
| [handoff](../aos/plugins/handoff/) | Freeze a subtree and verify its successor. |
| [thread](../aos/plugins/threads/) | Check settlement risk before landing. |
| [tag](../aos/plugins/tags/) | Publish and verify PR feedback. |
| [retention](../aos/plugins/retention/) | Compact closed work without losing independence evidence. |
| [workspace](../aos/plugins/workspace/) | Coordinate checkout use. |
| [runtime](../aos/plugins/runtime/) | Choose models and observe harness sessions. |
| [issue](../aos/plugins/issues/) | Prepare and reconcile issue writes. |
| [project](../aos/plugins/project/) | Produce project and PR views. |

## Invoke a rule

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from aos.sdk import connect
from aos.core.api import Caller

with TemporaryDirectory() as directory:
    root = Path(directory)
    with connect(root) as operator:
        result = operator.call(
            "seat.bind",
            {"seat": "lead", "execution": "d1", "role": "director", "identity": "alex"},
        )
        assert result.code == "committed"
    with connect(root, Caller("lead", "d1"), history=True) as lead:
        payload = {"board": 7, "comment": 42, "lane": "deploy"}
        assert lead.call("board.accept", payload).outcome == "pending"
        assert lead.call("board.accept", payload).code == "duplicate"
```

The CLI, SDK and `aos rpc` use [one dispatcher](../aos/core/engine.py).
RPC accepts one JSON object per line and flushes one reply per request.
Use `aos state describe` to discover the workspace fleet and epoch.
For example, after the README walkthrough this runs a read with a caller
bound to the process. The pipe client needs only the public metadata.

```sh
trial state describe | .venv/bin/python -c '
import json, sys
meta = json.load(sys.stdin)
print(json.dumps(dict(aos=1, op="protocol.current", v=1,
    fleet=meta["fleet"], epoch=meta["epoch"],
    caller=dict(seat="lead", execution="d1"), payload={})))' |
    trial --as lead d1 rpc
```

- `aos` versions the envelope. `v` versions the selected payload. Decode
  the envelope first, then validate the payload using the registered
  msgspec type. Requests are limited to 64 KiB.
- An optional `cause` carries `root` and `parent` UUIDs and a `depth`
  from 1 through 8. The IDs coincide exactly at depth 1. These fields
  describe trace ancestry and confer no permission or retry identity.
  The [isolated client probe](../scripts/check-boundary.py) exercises
  causality, a version refusal, scope checks and wait retries over pipes.
- The caller must match the process binding. Core derives the role and
  checks active ancestors. The trusted local operator can select any
  caller. A network transport would need authentication.
- `expect` maps up to 32 resource keys to revisions. A never-created key
  has revision zero. A deleted key retains its revision. `budget_ms`
  defaults to 2,000 with a 30,000 maximum. This bounds writer waits and
  checks planning time. It cannot interrupt arbitrary Python code.
  A blocking `watch.wait` starts a separate `timeout_ms` after authorization,
  capped by the configured watch limit. Allow time for startup and transport.
- Each reply has `aos`, `outcome`, `code`, a fresh UUID `trace`, `data`,
  and nullable `rev` and `key`. The registry publishes each operation's
  successful data schema under `result`. Core validates planned results
  before a commit. Empty reads return `empty` and an empty object.
  Repair previews use the separate `Repair` schema.

| Operation outcome | CLI exit | Caller action |
| --- | --- | --- |
| ok, empty, pending | 0 | Inspect the result. Pending means the change committed with a notification. |
| refused | 1 | Read the reason and check authority or inputs. |
| conflict | 2 | Refresh affected records and reconsider the intent. |
| unknown | 2 | Verify the outstanding effect before repeating it. |
| unavailable, error | 2 | Check the budget, storage and request shape. |

RPC process success describes the transport. Read every reply's outcome.

## Stage a change and deliver a wake

An [operation](../aos/core/api.py) declares its input type, roles, event,
planner and retry mode. A planner reads through `ctx.get`, stages writes
with `put` or `delete` and requests work with `notify(scope, reason, subject)`.
Keep planners and hooks deterministic for a given snapshot and supplied
clock. They run in trusted Python during planning. Keep external I/O out.

A bundled `check` hook may refuse a proposal. A `required` hook may add
wakes. Match an event exactly or by a namespace such as `review.plan.*`.
An asynchronous diagnostic consumer reads `aos events read --after CURSOR`
and tolerates loss. Any action that must survive a crash needs durable
state. A `project` hook can update only its declared resource prefix.
The planner rejects its attempt to change other writes or add wakes.
Projected progress markers commit with the domain change. Later progress
does not invalidate that domain operation's retry receipt.

```mermaid
sequenceDiagram
    participant Actor
    participant Core
    participant Plugin
    participant State
    participant Watcher
    Actor->>Core: Request
    Core->>Plugin: Validated payload and snapshot
    Plugin-->>Core: Read set, changes and wakes
    Core->>State: Acquire writer and check affected revisions
    alt A dependency changed
        State-->>Core: Roll back
        Core-->>Actor: Conflict or verified duplicate
    else Still current
        State-->>Core: Commit resources, receipt and pending work
        Core-->>Actor: Result with trace
        Watcher->>State: Read current hint for a waiting scope
        Watcher-->>Actor: Delivery ID and subject
    end
```

The actor receiving the hint can differ from the requester. A new set of
wakes for a subject replaces earlier recipients atomically. Updating the
corresponding resource also retires its old hints. A transport ack clears
one pending ID in one scope. Domain commands such as `inbox.read` record
actual consumption. A wake grants no authority. Recheck the subject when
acting. An explicit seat may wait on its own seat scope and a coordinator
may also wait on its assigned lane. The operator can inspect all scopes.

## Retry and repair

Core hashes the fleet, epoch, logical seat, operation and version, optional
round, expected revisions and typed payload with BLAKE2b-128. A retry can
start in a new process. Keep the same arguments. Use `--round` only for a
deliberate new intent. A request uses one of three rules.

- **Receipt** returns the recorded result while the written resources
  still have that revision. Later writes cause `intent_superseded`.
- **Resource** lets the domain compare current values. Repeating
  `protocol.complete` at the same generation and digest writes nothing.
- **Verify** returns `verify_existing_grant` on a matching receipt.
  A retry must never extend a grant's lifetime.

Use `state export` to inspect a page of current resources. Check the fleet
revision across pages. The export excludes internal receipt and delivery
tables. To preview one declared repair in a fresh workspace, run these
commands from the checkout root.

```sh
repair_demo() { .venv/bin/aos --workspace repairs "$@"; }
repair_demo call control.hold '{"token":"maintenance"}'
repair_demo state plan control.release '{"token":"maintenance"}' > local/repairs/plan.json
repair_demo state apply local/repairs/plan.json
```

The [plan](../aos/core/repair.py) records affected resources, expected
revisions, proposed notifications, result, pin and digest. Apply reruns the
authorized planner and compares the preview. A digest detects changes and
does not authenticate a caller. The SDK uses `sdk.apply(preview.data)`.
The runtime supports single-operation repairs for seat retirement, control
release and landing reconciliation. Batch repair, migration, bounded
receipt retention and remote execution remain open.


## Repeating a hold

Run `aos control hold maintenance --round change-2` for a new cycle
after the first release. Repeat the same round on retries, including
after compaction. Release with `aos control release maintenance --round
change-2`. The release also requires the original holder or an operator.
The round identifies intent and grants no permissions.

## Replacing a bundled provider

The [provider substitution check](../tests/integration/test_provider_swap.py)
registers a second protocol implementation and selects it in an isolated
workspace. The same client, commands and schemas work with a stricter
generation rule. The provider selection changes the writer pin. Requests
from the previous registry fail. Providers that call sibling modules
directly still depend on their Python functions and state layout. This
test establishes the operation boundary for protocol only.
