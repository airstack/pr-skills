# Event inventory and proposed namespaces

[Design overview](README.md) · [Event rules](events.md) · [Current interfaces and source links](interfaces.md)

This maps the behavior of the `ce818ca` candidate to possible subscriptions.
The left column groups possible names for analysis. The other columns describe the
signals to cover and where they come from. Some are commands, snapshots or
harness operations today. Some need new instrumentation. A row does not imply
that every transition is currently observed or stored.

A family such as `pr.review.*` selects descendants. Each concrete fact needs
one owner and a past-tense name, for example `pr.review.submitted`.
Use data for verdicts, provider, reason codes, roles and scopes. Avoid a separate
event type for every CLI flag, success code, polling tick or text message.

## Required and optional signals

| Tier | Scope | Guarantee |
|---|---|---|
| Operational | Accepted changes to authority, assignments, inbox, controls, reviews, decisions, landing, external effects, delivery, recovery and current source positions | The responsible domain defines the transition and commits its obligations even with history off. A state change and a notification share one commit. |
| Baseline diagnostics | CLI attempts and outcomes, observed GitHub revisions, operational changes, delivery results and known failures | Emit bounded records when enabled. Consumers tolerate loss. |
| Optional detail | Poll timing, intermediate snapshots, comparisons, verbose runtime and provider diagnostics | Aggregate first. Add detail only when a named consumer needs it. |

For v0.9, require only facts with a consumer in the wake path, authorized
publication, baseline diagnostics or the telemetry read contract. Defer
mirror events and speculative extensions.

## Research appendix

The rows below are an inventory for review. They do not set the public API. Promote concrete types only for verified consumers. Classify by
the effect of each fact. For example a hold is operational, a refused write
is a diagnostic, and timings of repeated guard checks are optional.

## CLI, routing and lifecycle

| Family | Signals to account for | Current producer or observation point |
|---|---|---|
| `cli.*` | Started, completed, refused, unknown command, failure, interruption, timeout, fallback | All [58 launcher routes](interfaces.md#cli-entry-points), including reads. Universal capture is new |
| `fleet.*` | Initialized, configured, migrated, recovered | Fleet state and migration tools |
| `scheduler.admission.*` | Allowed, referred, routed back, refused, conflict | Scheduler admission |
| `scheduler.referral.*` | Submitted, verified, duplicate, rejected | Assistant and scheduler |
| `scheduler.placement.*` | Provider selected, direct or relayed, fallback, unavailable | Scheduler and runtime discovery |
| `seat.*` | Assigned, bound, continued, ended, retired, abandoned | Seat registry |
| `execution.*` | Started, ended, replaced, fenced | Seat binding and lifecycle capture |
| `receiver.*` | Verified, duplicate, missing, ambiguous, disabled | Receiver routes and switch checks |
| `assignment.*` | Created, narrowed, PR bound, tracked, frozen, reconciled, released | Owner dispatch and scheduler |
| `reservation.*` | Acquired, extended, conflicted, released | Scheduler and issue claims |
| `handoff.*` | Begun, inventoried, disabled, bound, attested, completed, aborted | Single-seat handoff |
| `handoff.child.*` | Survivor verified, lost, rebound | Child reconciliation |
| `handoff.successor.*` | Selected, failed, fenced, replaced | Successor recovery |

## Messages, controls and decisions

| Family | Signals to account for | Current producer or observation point |
|---|---|---|
| `message.*` | Sent, replied, seen, acknowledged, canceled, acknowledgment requested or notified | Inbox and execution receipts |
| `message.keyed.*` | Posted, replaced, cleared | Persistent inbox slots |
| `control.pause.*` | Applied, observed, resumed | Fleet, lane, seat, issue or PR controls |
| `control.hold.*` | Applied, observed, released | Commit, push, ready or merge guard |
| `guard.*` | Allowed, refused, evidence unavailable | Shared authority and write checks |
| `progress.*` | Working, waiting, blocked, done | Activity and verified work changes |
| `decision.*` | Asked, answered, abstained, superseded, escalated, closed | Advice and ruling requests |
| `decision.delivery.*` | Pending, delivered, stale, expired | Decision receiver and watcher |
| `escalation.*` | Requested, forwarded, resolved | Supervisor and operator notices |

Keep the message ID, its execution receipt and a watch token distinct. A receiver
can acknowledge a wake without reading its mail. Keyed instructions and controls
remain effective until explicitly changed. Message subjects and user prose do
not become event names. A remote inbox subscriber needs explicit permission to
read a message body. A general trace should contain only its reference.

## Board, issues and projects

| Family | Signals to account for | Current producer or observation point |
|---|---|---|
| `board.*` | Opened, plan changed, heartbeat published or overdue, rotated, closed | Board operations and active board pointer |
| `board.director.*` | Claimed, replaced | Board and director seat |
| `board.directive.*` | Created, revised, observed, acknowledged | Tagged comment, lane inbox and lane mark |
| `board.report.*` | Requested, published, observed | Lane reports and board sweep |
| `board.mark.*` | Issued, acknowledged, advanced, unverified | Board inbox and sweep |
| `board.lane.*` | Registered, ordered, labeled, orphaned, stood down | Board tags, labels and heartbeat |
| `board.queue.*` | Filled, changed, low, empty | Board sweep |
| `board.design.*` | Assigned, completed | Designer and completion tag |
| `issue.*` | Discovered, assigned, untriaged, linked, unlinked, priority or dependency changed | Issue and stack reads |
| `issue.claim.*` | Acquired, already taken, collision, refused | Issue claim and public tag |
| `project.*` | Discovered, created, configured, synchronized, milestone selected | Project and release reads |
| `project.item.*` | Added, retained, updated, conflicted, blocked, queued, in flight, complete | Project synchronization |
| `mirror.*` | Publication requested, applied, retry due, echo suppressed, conflict, external change proposed or accepted | Proposed mirror contract |

Map the public coordination tags `director-claim`, `register`, `directive`,
`lane-report`, `design-done` and `stand-down` to board operations. Map
`issue-claim` and `assign` to the affected claim or assignment. A GitHub tag
is evidence of an action. It must pass the same identity and scope checks as
any other external input.

## External observations, PRs and review

| Family | Signals to account for | Current producer or observation point |
|---|---|---|
| `forge.github.*` | Read, partial result, gap, failed, rate limited, retried, restored, write observed | GitHub adapters, board sweep, PR watch and merge checks |
| `forge.github.comment.*` | Posted, discovered, edited, removed, malformed or quarantined tag | Issue comments and review bodies where observable |
| `pr.*` | Discovered, opened, draft, ready, closed, reopened, merged | PR snapshots and external effects |
| `pr.head.*` | Head or base changed, branch advanced | Sweep, watch and landing |
| `pr.body.*` | Review inputs or closing intent changed | Classification and link checks |
| `pr.label.*` | Added, removed | PR watch and CI policy |
| `pr.review.*` | Review submitted, dismissed, replaced or observed | GitHub review evidence |
| `pr.thread.*` | Opened, unresolved, resolved, replaced | Thread identity and review pages |
| `pr.mergeability.*` | Unknown, conflicting, mergeable | GitHub status |
| `pr.stack.*` | Dependency, collision, ordering constraint, closing links checked or missing | Stack, collision and closing-intent scripts |
| `review.classification.*` | Requested, recorded, stale, changed | Local review policy |
| `review.plan.*` | Created, reused, invalidated, package verified or changed | Review plan and package |
| `review.round.*` | Claimed, started, released, completed, superseded | Review state and public tags |
| `review.reader.*` | Assigned, started, attested, refused, retired | Bound reviewer and attestation |
| `review.verdict.*` | Recorded, verified, invalidated | LGTM, non-blocking or blocking result |
| `review.finding.*` | Raised, acknowledged, reopened | Findings and replies |
| `review.signoff.*` | Posted, verified, invalidated | Signed head and verified plan |
| `review.edit.*` | Permitted, refused, reported, split requested | Review policy and tags |

The remaining public actions are `review-claim`, `review-release`, `round-start`,
`verdict`, `finding`, `finding-ack`, `hold`, `hold-clear`, `signoff`, `reopen`
and `split-request`. A public hold tag and a private write guard have different
authority. A remote review submission is distinct from a verified local verdict.
Polling can miss intermediate changes. Record the observed revision and evidence
quality. Do not invent transitions between snapshots.

## Work, CI and landing

| Family | Signals to account for | Current producer or observation point |
|---|---|---|
| `worktree.*` | Created, prepared, linked, dirty, stale, pruned | Checkout tools and primary checks |
| `git.*` | Commit, push, update, conflict, resolution verified | Git, implementation and merge tools |
| `effect.*` | Intent prepared, duplicate, pending, receipt recorded, absent, uncertain, reconciled | [11 external operation kinds](interfaces.md#external-operations-in-the-effect-journal) |
| `test.*` | Launched, passed, failed, unavailable | Test wrapper and available runtime results |
| `ci.*` | Absent, pending, check or suite changed, passed, failed | PR and landing reads |
| `ci.gate.*` | Required, satisfied, missing, blocked, signoff added or removed, generated-file recheck | Merge policy and label observations |
| `ci.main.*` | Known failure verified or rejected, main red declared or cleared | Known-red checks and board |
| `landing.turn.*` | Requested, acquired, renewed, yielded, released, invalidated | Merge-turn interface |
| `landing.queue.*` | Enqueued, updated, withdrawn, skipped, missing enqueue detected | Landing queue and watcher |
| `landing.offer.*` | Issued, claimed, stale, expired, withdrawn | Lease selection |
| `landing.batch.*` | Selected, claimed, completed | Supervisor and merger |
| `landing.lease.*` | Activated, renewed, stopping, shutdown confirmed, released | Merger and generation checks |
| `landing.preflight.*` | Passed, blocked, update needed, returned to owner | Landing and merge scripts |
| `landing.merge.*` | Attempted, reconciled, completed, failed, cleanup requested | Merge receipts and worktree cleanup |

## Monitoring, runtime and maintenance

| Family | Signals to account for | Current producer or observation point |
|---|---|---|
| `service.*` | Started, busy, healthy, fenced, stopped, exited | Service name, generation and heartbeat. Only `watcher` in v0.9.0 |
| `watch.source.*` | Changed, incomplete, unresolved, degraded, recovered | Eight [reconciliation sources](interfaces.md#unified-watch-local-reconciliation-sources) |
| `watch.wait.*` | Registered, armed, idle, timed out, finished, fallback selected | Waiter and role monitors |
| `watch.reason.*` | Created, eligible, held, superseded, retired, cleared | Watch engine |
| `watch.batch.*` | Created, delivered, replaced, acknowledged | Batch and token records |
| `delivery.*` | Requested, pending, forwarded, fetched, repeated, overdue, missed, reconciled | Watch, parent transport and hook delivery |
| `watch.stall.*` | Detected, escalated, cleared | Progress checks |
| `watch.quiet.*` | Enabled, disabled, alerted, reset | Quiet periods |
| `watch.switch.*` | Healthy, paused, off, outage detected, restored | Independent safety check |
| `session.*` | Started, recovered, stopped, context threshold reached | [Harness inputs](interfaces.md#claude-hook-inputs) and session records |
| `skill.*` | Loaded, expanded, required reading delivered | Protocol loader and skill hooks |
| `tool.*` | Tool or batch completed | Available harness hooks, metadata only |
| `compaction.*` | Recommended, queued, suppressed, started, completed | Context and compact hooks |
| `thread.*` | Started, linked, pinned, guarded, unpinned, settled | T3 adapter |
| `runtime.*` | Delegate started, messaged, stopped, completed, background result, schedule changed | [13 runtime operations](interfaces.md#harness-operations) when observable |
| `setup.*` | Checked, missing, capabilities discovered, model selected, avoided, approved or failed | Setup and model tools |
| `installation.*` | Plan, local override, update, conflict, repair, migration, verification | Updater, migration and config tools |
| `report.*` | Required, created, incomplete, checked | Session and PR reports |
| `history.*` | Enabled, disabled, gap detected, cursor reset, prune, clear | Activity management and proposed history API |
| `telemetry.*` | Registration or adapter status observed, coverage unavailable | AOS-side adapter diagnostics only |

The current candidate also manages pilot subscriptions and shadow measurements.
Those are candidate behaviors, not permanent API requirements. A repo observer
can compare outcomes using the same committed facts. Harness capabilities differ.
Keep an unknown result when a provider supplies no evidence.

## Avoid counting one operation several times

For a PR review, connect the CLI request, journal intent, remote receipt, later
GitHub observation, verified verdict and owner wake by cause and stable external
identity. Only the review provider emits the verified domain verdict. Monitoring
may retry delivery without issuing a new verdict. A report can then count one
review, two delivery attempts and one acknowledgment independently.
