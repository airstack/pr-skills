# Command discovery and compatibility

Proposed names only. The current spike still uses the commands in the first column. This draft concerns CLI behavior only. It does not assign modules, change plugin contracts or change any agent's authority.

[Design overview](README.md)

## Root help sketch

```text
Work
  pr          Inspect, review, publish and land pull requests
  issue       Inspect, claim, draft and link issues
  workspace   Manage worktrees, files and scratch space

Coordination
  watch       Wait for work and acknowledge notifications
  inbox       Exchange private messages
  seat        Manage one agent’s identity, handoff and session
  board       Publish and read fleet orders and lane reports
  fleet       Coordinate assignments, decisions and controls
  protocol    Load role instructions and record completion

Operations
  machine     Enroll this host and check the local runtime
  service     Manage shared background services
  state       Inspect, repair and migrate current state
  events      Read and maintain diagnostic history
  setup       Install, check and explain this distribution

Use aos --help-all for API, harness and offline tools.
```

## PR help sketch

```text
Inspect
  status          Read head, review, holds and queue position
  brief           Prepare the PR brief and file list
  sweep           List open PRs
  stack           Check a stack from the bottom up
  collisions      Find overlapping changes
  closing-intent  Check issue links
  known-red       Check known test failures
  resolution      Check a local merge resolution

Act
  review          Classify, package, plan, attest and verify
  publish         Post a public finding, verdict, signoff or hold
  landing         Manage the queue, merger grant and merge
  report          Generate or list private PR reports
```

A typical sequence is `aos pr review plan`, `aos pr review attest`, `aos pr review verify`, `aos pr publish signoff`, then `aos pr landing enqueue`. The roles change along the way. No command implies permission for the next one. The landing group retains the explicit publication flag for a real merge. Queue-wide selection and incident handling take no implicit PR number.

## Grouping decisions

Keep review and landing under PR. A reviewer can go straight to `aos pr review --help`. The PR help page shows one line per group. A separate landing root would make queue scope clearer but split one workflow across help pages. Show two sections in `aos pr landing --help` instead.

- Queue-wide commands are `ready`, `select` and `incident`. The merger thread guard checks the supervisor before claiming a batch.
- Commands with a PR argument include `gates`, `enqueue`, `claim`, `renew`, `advance`, `merge`, `reconcile` and `release`. Help must say when these also change the shared grant.

Keep board visible. It spans lanes and has its own public destination. Keep protocol visible because a role may need to load it before binding a seat. Keep service visible because the watcher belongs to the fleet, and a later service could run on another host.

### Common tasks

| Proposed spelling | Effect |
|---|---|
| `aos watch` | Arm a bounded wait and ensure the watcher is running. |
| `aos watch --scope pr/7` | Restrict the wait without competing with subcommand names. |
| `aos watch --timeout 0` | Check once and return an empty result if idle. |
| `aos watch ack TOKEN` | Acknowledge only a delivery. |
| `aos inbox ack MESSAGE` | Acknowledge private mail. |
| `aos board orders`, `aos board read ORDER --ack` | List and consume verified lane orders. |
| `aos watch overdue` | Check overdue work even when the service is down. |
| `aos service watcher status` | Inspect the service without starting it. |
| `aos protocol files ROLE` | Load required instructions before seat binding. |
| `aos seat whoami` | Identify the bound seat and execution. |
| `aos fleet check` | Read a preflight result. Every actual write must recheck permission. |
| `aos pr publish hold` | Publish a hold on a specific PR. |
| `aos fleet hold` | Apply an operational control in the requested scope. |

The last-mile port must still supply role loading, seat identity, assignment routing and preflight behavior. A new name alone cannot fill a missing operation. The publishing command owns its journal, GitHub write, receipt and diagnostic event. The caller should never repeat these steps separately.

## Where every existing root goes

| Current | Proposed destination | Boundary |
|---|---|---|
| pr, review | pr, pr review | Move review-package to pr review package. |
| tag | pr publish | All current tag actions post to a PR. Board posts keep their own names. |
| landing | pr landing | One home for queue, grant, merge and reconciliation. |
| issue | issue | An issue may have no PR. |
| workspace, read-files | workspace, workspace read | Shared by issue and PR work. |
| watch, wait, ack, status, watch-mode | watch, watch ack, watch status, watch mode | Bare watch waits. Make scope explicit with --scope. Retain the low-level empty response on timeout zero. Groups with default actions accept options only. |
| inbox | inbox | Reading private mail and acknowledging a wake are separate. |
| seat, handoff, thread | seat, seat handoff, seat done --check, pr landing guard | Replacing a receiver differs from retiring one. |
| protocol | protocol | Restore role loading before expecting installed skills to use it. |
| report, reports | pr report, seat report | Session reports and the installed operator report have different access rules. |
| fleet, project | fleet, fleet status | Repository enrollment, upgrade and fleet summary. |
| scheduler | fleet assignment, fleet sync, pr status | Keep reservation before dispatch. Preserve observation freshness and snapshot access. Keep reservation, dispatch and release under fleet assignment. |
| board, decision, models | board, fleet decision, fleet models | Orders cross PRs. Rulings can concern issues. Model selection is per role and fleet. |
| control, quiet, switch | fleet hold/release, watch quiet, watch overdue | Keep the independent safety check callable when the service is down. |
| effect | fleet effect | Keep explicit recovery for manual writes. Provider-owned actions journal themselves. |
| host, runtime, setup | machine enroll, machine inspect/hooks, setup check | Hook settings describe this host. Check also identifies the selected repo. |
| hook | installed harness entry | Preserve the callable hook route outside everyday help. |
| service | service | Keep service watcher start/status/stop. |
| state, migration, retention | state, state migrate, state prune | Only current state. Keep plan and apply distinct. |
| events, activity | events, events summary | Disposable diagnostics only. |
| telemetry, session | events telemetry, events session | Separate readers. Do not import transcripts into event history. |
| skills | setup skills | Bundle update, verification and skill migration. |
| call, rpc, schema | api call, api serve, api schema | Show under --help-all. Advanced operations inherit the same authorization. |
| inspect, import | offline development tools | Capture analysis and fixture import stay off installed fleet help. |

## Conditions before switching names

- Keep help independent of enrollment. Hiding low-level commands from the default listing has no effect on authorization.
- Keep typed operation IDs stable across CLI renames. A public command can coordinate several operations. A help group does not imply a corresponding plugin.
- Track use of compatible older spellings through diagnostics. Keep routine invocations quiet. Never redirect an old merge sequence or ambiguous status command by name alone.

- Compare help and example invocations in installed checkouts. Test the complete command, caller, output and exit status used by each released skill.
- Keep released spellings only where their semantics can be preserved through the upgrade window. Refuse incompatible invocations before a write and explain the replacement. Spike-only names need no permanent aliases.
- A wake token, private message ID and board order ID each have one acknowledgment path. Show the exact next command in tool output.
- Keep one canonical path per action. Use headings and examples to improve discovery without adding redundant paths.

## Identity and output

In a trusted checkout `aos` denotes the approved launcher. In an untrusted worktree use the approved external path from the dispatch. The installed launcher supplies the repository and reads the supervisor-issued `AOS_SEAT` and `AOS_EXECUTION` pair. Refuse an incomplete or mismatched binding. Only an unbound caller can request `--operator`. Explicit `--repo-root` and `--as SEAT EXECUTION` belong to development and verified launcher use.

Use concise text by default on new human-facing routes. Global `--json` requests one structured document. Keep existing machine contracts on supported legacy routes, including JSON defaults and strict line formats. A global option precedes the command. Reject a misplaced option before invoking any hook or handler. Do not guess from a terminal or pipe.

## Administration

- `aos setup init` initializes an installation. `setup version` shows component versions. `setup check` validates configuration and registration. `setup doctor` adds installed byte checks, diagnoses the environment and suggests a repair.
- `aos setup explain` lists providers and conflicts. `aos setup explain pr.landing.run` shows registration order, effective source, alternatives, hook order, declared public child steps, result codes, write declaration and preview support without importing repository code.
- `aos setup update` stages a compatible distribution regardless of fleet state. See [updates and scoped overrides](plugins.md#updates-and-live-state). `aos --operator setup activate DIGEST` approves a local extension change without updating upstream software. `machine` owns host identity. `fleet` owns repository enrollment. `service watcher status` works without starting the watcher.
- `aos --help-all` includes `api list|schema|call|serve`, adapter routes and the applicable offline tools. `api` deals with typed operations. It does not manage plugins.
- Root help adds a Repository section for new roots. Shared help pages identify contributed leaves. Use short summaries and one real example per leaf. Help and explanation are read-only, work before binding and never invoke hooks.

## Upgrade contract

Keep supported previous skill invocations through the upgrade window. Inventory the actual adopted patch using the [parity map](../../parity.md). Preserve flags, defaults, streams, exit codes, strict records and operation semantics. Resolve compatible aliases to the canonical route once before hooks. Never emit routine warnings into machine streams. Count alias use in optional diagnostics and document removal in migrations. An incompatible command must refuse with the exact recovery procedure before writing. Block activation when required installed skills would hit that refusal. Previously shipped positional arguments cannot silently turn into subcommands.
