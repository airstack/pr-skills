# Command coverage for the upstream port

> The installed reader is now `aos read`.
>
> Historical managed workflow. The scoped CLI replaces the old `pr` routes, including `pr landing`, `pr known-red` and `pr sweep`. For current work use `aos pr status N`, `aos report` and `aos pr merge --help`. See [review policy](scoped-policy.md) and [migration](../migrations/v0.9.0/README.md).

The [design inventory](https://github.com/airstack/pr-skills/blob/13ab13e2c636c630a0f5d64bf97a2a56a9c24fab/docs/specs/2026-12-15-aos-architecture/interfaces.md)
names 58 routes. This table maps each to its implementation or distribution
dependency. It tracks intent. Arguments, output, role checks and exit codes
still need checking against installed skill call sites during the port.
Use `aos` before the routes below.

| Inventory | Runtime | Behavior to preserve in tests |
| --- | --- | --- |
| `activity`, `events` | [activity, events](history.md) | Pages, gaps, limits and independence of delivery from history |
| `board` | [board](board.md) | Rotation, order identity, recipient, retry and publication evidence |
| `claim-issue`, `issues`, `issue brief`, `pr brief` | [issue claim, inspect, link, draft and both brief commands](issues.md) | Exclusive reservation, linked work and bounded reads |
| `decisions`, `effects` | [decision, effect](commands.md) | Stale receivers, ruling scope and unknown write outcomes |
| `fleet`, `seats`, `handoff` | [fleet, seat, control, handoff](seats.md) | Enrollment, pause and hold scope, replacement, old execution fences |
| `message` | [inbox](seats.md) | Private recipients, persistent controls and separate wake acknowledgment |
| `merge land`, `review` | [landing merge, review](review.md) | Independent reads, exact head, evidence, lease and shutdown |
| `models`, `read-files`, `runtime`, `setup` | [same command names](runtime.md) | Local settings, model availability, limits and hook behavior |
| `pr closing` | [pr closing-intent](project.md) | Expected links, body and commits agree |
| `pr collisions`, `pr stack`, `pr review-package` | [same command names](project.md) | Complete file sets, branch relationships and exact diff |
| `pr known-red`, `pr resolution` | [same command names](project.md) | Require complete logs and verified Git ancestry |
| `project`, `pr sweep`, `status` | [project status, pr sweep, pr status](project.md), status | Snapshot age, per-PR gaps and pending delivery counts |
| `pr watch`, `watch` | [watch, wait, ack, switch](supervision.md) | Restart, redelivery, manual fallback and independent escalation |
| `protocol`, `scheduler` | [protocol, scheduler](scheduler.md) | Execution digest, admission, dispatch and assignment ownership |
| `prune`, `workspace`, `worktree create`, `worktree dirty`, `worktree link`, `worktree prepare`, `worktree size` | [workspace subcommands](workspace.md) | Private scratch, safe checkout boundaries, plans and explicit cleanup |
| `reports` | [reports](reports.md) | Scope, location, required reports and checks |
| `tag` | [tag](tags.md) | Verify sender, head and destination proof |
| `telemetry` | [telemetry and API 1 adapter](telemetry.md) | Attribution coverage, no transcript import and explicit unavailable outbox |
| `thread` | [thread guard, thread done](review.md) | Check settlement risk and readiness. Harness performs thread actions |
| `report`, nine supported `events session` tools | [installed tool adapters](packaging.md#skill-owned-tools) | Match the installed tool, forward arguments and preserve exit status |

## Port tests by purpose

Keep pure policy tests where the function contract survived. Retarget
command tests to the [current CLI](commands.md) and assert outcomes and
observable state. Replace assertions about file layout, poll loops and
internal mocks with scenarios exercising refusal, retry and recovery.
Retain a regression until its replacement fails on the original defect or
a documented mutation. Record intentional behavior changes with the owning
skill. Unreferenced scripts still need a check for hook and updater callers.

The [integration suite](../tests/integration/) groups scenarios by capability.
The [installation suite](../tests/installation/) runs the packaged command
from outside the source checkout. Neither exercises a live harness.

## Observed v0.8.5 calls

This crosswalk covers the command and operation pairs in the pre-port
capture. A dash in the target column means a decision or missing behavior
blocks a mechanical replacement. A mapped command still needs an installed
call-site test including role, inputs, output interpretation and failure
behavior. Captured children can be implementation details.

| Released route | Candidate entry | Port check |
| --- | --- | --- |
| `protocol ROLE` | `protocol ROLE` | [Supplementary reads](scheduler.md#required-reads) follow the role skill. Version warnings do not grant or revoke authority. |
| `seats whoami`, `seats inventory` | `seat whoami`, `seat inventory` | Preserve self-identification and scoped receiver inventory. The launcher injects the bound execution. Only operators can use full state export. |
| `seats guard`, `fleet check`, `fleet paused` | — | Check each protected action at the authority. Provide a read-only preflight for work done outside domain commands. A snapshot of a pause cannot grant permission to write. |
| `seats assign`, `seats reserve`, `seats track`, `seats bind-pr` | `seat bind`, `scheduler reserve`, `scheduler dispatch`, `scheduler bind`, `issue link` | Preserve reservation before external dispatch and check the resulting receiver. |
| `seats show`, `seats retire` | `seat status`, `seat retire` | Test ended execution and pending acknowledgment. |
| `seats end`, `seats abandon` | — | Separate a recoverable stop from permanent retirement and cancellation of an unstarted assignment. |
| `scheduler next`, `scheduler placement` | — | Retain the next-action decision and route selection for the installed harness. Admission and model selection alone do not cover these decisions. |
| `message inbox`, `message send`, `message ack` | `inbox list`, `inbox read`, `inbox send`, `inbox ack` | Keep private body reads separate from notification acknowledgment. |
| `board inbox`, `board ack`, `board show` | `board inbox`, `board read`, `board show` | Check order identity and targeted consumption rather than copying an old cursor. |
| `board watch`, `board sweep`, `pr sweep` | `watch`, `board inbox`, `scheduler sync`, `pr sweep` | Test both configured modes, fresh evidence and explicit source checks. |
| `board landing show`, `board landing enqueue`, `board landing claim`, `board landing renew` | `landing status`, `landing enqueue`, `landing claim`, `landing renew` | Name an exact merger execution and grant generation. |
| `board landing activate`, `board landing done`, `board landing confirm`, `merge land` | `landing claim`, `landing merge`, `landing reconcile`, `landing release` | Replace the sequence as a unit. Prove shutdown, publication and uncertain-outcome handling. |
| `review classify`, `review plan`, `review attest`, `review status`, `review verify` | Same paths | Check new evidence, plan identity, findings and package arguments. |
| `review verdict` | `review status`, `review verify` | Read aggregate results and separately check current eligibility. |
| `project sync`, `project status`, `status` | `scheduler sync`, `project status`, `pr status` | Use the freshness fields. Bare `status` counts notifications. |
| `claim-issue`, `issue brief`, `pr brief`, `pr closing` | `issue claim`, `issue brief`, `pr brief`, `pr closing-intent` | Check issue sets and current reservation ownership. |
| `pr resolution`, `pr review-package`, `read-files`, `models pick` | Same paths | Verify path roots, package digests and selected harness. |
| `tag` | `tag`, `board directive`, `board report` | Map by action. Check remaining claim, assignment and round-start tags against actual consumers before dropping them. |
| `effects post`, `effects posted`, `effects reconcile` | Provider-owned journal or `effect prepare`, `effect reconcile` | A provider must reconcile its own writes. Never journal a provider action twice. |
| `events tag`, `events landing` | — | Internal observations. Verify attribution with the companion before retiring the old outbox. |
| `thread guard`, `thread done`, `runtime t3` | `thread guard`, `thread done`, `runtime inspect` | Recheck settlement risk. The harness performs thread mutations. |
| `thread start` | — | Preserve the actual launch and registration procedure for each harness. |
| `workspace`, `worktree dirty` | `workspace scratch`, `workspace dirty` | Keep private work separate from shared PR artifacts. |
| `help` | `--help` | No enrollment needed. |

The capture also includes unidentified calls and incomplete operations on
`review` and `board landing`. Keep these unclassified. The recorder omits
arguments, so it cannot prove which syntax was attempted.
