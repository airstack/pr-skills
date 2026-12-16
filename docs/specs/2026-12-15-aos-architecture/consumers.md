# Who uses each AOS command

[Design overview](README.md) · [Command targets](interfaces.md#cli-entry-points)

This snapshot maps all 58 [launcher routes](../../../skills/pr-protocol/tools/aos.py) at
`ce818ca` to instructions in the distributed skills, references, prompts and runtime files.
It describes documented use. It cannot establish call frequency, actual execution or authorization.
A reference to a result, a role receiving a brief or a command in a configuration example
does not by itself establish a caller. Indirect uses below identify the intervening operation.

The last column proposes a disposition. Domain operations own state rules.
Pass-through commands can keep existing tools behind the CLI. Private means
keep the behavior behind another operation. Removal candidates need the
[dependency checks](parity.md#candidate-changes-and-removal-tests) first.
Keep core diagnostic reads public while moving their writers behind the API.

The snapshot predates the proposed `aos service NAME ACTION` namespace.
In v0.9.0 seats use `aos watch`. A director or assistant can inspect
`aos service watcher status` for diagnosis. Service administration requires
separate authority. Apply the [compatibility rules](plugins.md#cli-compatibility)
before changing any route below.

## Reading the map

Names below link to the corresponding role instructions. **Bound seats** share the
[identity, inbox, control and journal rules](../../../skills/pr-protocol/SKILL.md#script-lines)
when the operation applies. The [scheduler](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_scheduler.py#L17) recognizes three **roots**. These are the [director](../../../skills/pr-director/SKILL.md),
a standalone [coordinator](../../../skills/pr-coordinator/SKILL.md) or
[work-on-issue](../../../skills/pr-work-on-issue/SKILL.md). A lane coordinator can allocate work
but cannot claim a merger. **Allocators** are roots and lane coordinators.
**Owner** means [PR owner](../../../skills/pr-owner/SKILL.md). **Operator** means the person
running installation, maintenance or control procedures.

Other managed roles are [designer](../../../skills/pr-designer/SKILL.md),
[implementer](../../../skills/pr-implementer/SKILL.md), [reviewer](../../../skills/pr-reviewer/SKILL.md),
[security lead](../../../skills/pr-security-review/SKILL.md), [ruler](../../../skills/pr-ruler/SKILL.md)
and [merger](../../../skills/pr-merger/SKILL.md). The [role table](../../../skills/pr-protocol/SKILL.md#roles)
also includes the two user-run skills [setup](../../../skills/pr-setup/SKILL.md) and
[setup-machine](../../../skills/pr-setup-machine/SKILL.md). The [assistant](../../../skills/pr-assistant/SKILL.md),
[report](../../../skills/pr-report/SKILL.md), [session-report](../../../skills/pr-session-report/SKILL.md),
[session-analyze](../../../skills/pr-session-analyze/SKILL.md) and
[skills-improve](../../../skills/pr-skills-improve/SKILL.md) are workflows outside that table.

The [built-in reads](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_models.py#L83-L100) include the shared
protocol or selected sections and a runbook. [Local configuration](../../../skills/pr-protocol/references/install.md#set-the-required-reads-optional)
can replace them. The [renderer](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_protocol.py#L174-L211) combines
the runtime introduction with just the role's operations. It selects [T3](../../../skills/pr-protocol/runtime/t3.md),
then harness sections ([Claude](../../../skills/pr-protocol/runtime/claude.md),
[Grok](../../../skills/pr-protocol/runtime/grok.md), [Codex](../../../skills/pr-protocol/runtime/codex.md),
[Antigravity](../../../skills/pr-protocol/runtime/antigravity.md)) and
[generic](../../../skills/pr-protocol/runtime/generic.md) fallbacks. Codex supplies its own compaction step.
Seeing a watch example in a background section does not assign that watch to every reader.

## Coordination and supervision

| Route | Who uses it and when | Procedure | Proposed route |
|---|---|---|---|
| `aos protocol` | All 12 roles above load their own role. Bound seats reload with `--recover` after compaction. Operator can preview or list reads. | [Roles](../../../skills/pr-protocol/SKILL.md#roles), [reads](../../../skills/pr-protocol/references/install.md#set-the-required-reads-optional) | Domain |
| `aos runtime` | Runbook introductions offer `session` and, where applicable, `thread` to all roles. Optional identity lookup. | [Generic intro](../../../skills/pr-protocol/runtime/generic.md), [T3 intro](../../../skills/pr-protocol/runtime/t3.md) | Pass-through |
| `aos scheduler` | Assistant admits status and routes requests. Director admits director and verifies referrals with `refer`. Standalone coordinator admits queue. Work-on-issue admits item or merge. Launchers use `placement`, supervisors `recover`, owner and recovering merger `next`. | [Scheduling](../../../skills/pr-protocol/references/scheduling.md), [referrals](../../../skills/pr-director/SKILL.md#referrals), [merger setup](../../../skills/pr-merger/SKILL.md#setup) | Domain |
| `aos seats` | Bound seats use `whoami`, `track`, `show`, `end`. Dispatchers `assign` except for a granted merger. Owner uses `bind-pr`, merger tracks each PR. Supervisors inventory and may retire finished children. Operator uses `init`, `abandon` or retirement. Restart covers `guard --monitor` and replacement `continue`. | [Identity](../../../skills/pr-protocol/SKILL.md#script-lines), [draft](../../../skills/pr-owner/references/build.md), [receivers](../../../skills/pr-protocol/references/inbox.md#reconcile-receivers), [restart](../../../skills/pr-protocol/references/install.md#set-up-the-seat-hook-optional) | Domain |
| `aos models` | Allocators pick review-owner, roots merger. Director picks coordinator, designer, reader, security-lead and ruler. User can also pick security-lead. Coordinator picks ruler and security-reader. Owner picks implementer and review/security readers. Designer picks council, security lead security-slice. Dispatchers handle explain, approve and mark-failed. Top-level seat records avoid on request. Setup lints. Setup-machine uses catalog, save-machine, explain and approve. | [Policy](../../../skills/pr-protocol/references/models.md), [allocation](../../../skills/pr-protocol/references/scheduling.md#allocate-work), [director launches](../../../skills/pr-director/references/seats.md), [readers](../../../skills/pr-director/references/readers.md) | Pass-through |
| `aos message` | Bound seats read inbox and ack. Senders check status, send, replace, clear or cancel within scope. Director covers fleet, coordinator lane, supervisors subtree. Owner and merger exchange hints and results. Other seats can ask ancestors or reply. List, show and targeted inbox inspect mail. | [Inbox](../../../skills/pr-protocol/references/inbox.md) | Domain |
| `aos fleet` | Bound seats check before protected work. Director pauses and resumes fleet, pauses lanes and checks `paused` on the switch. Scoped supervisors can pause or hold. Issuer or authorized superior resumes or releases. | [Controls](../../../skills/pr-protocol/references/inbox.md#stop-and-resume), [resume and switch](../../../skills/pr-director/references/seats.md#resume-lanes) | Domain |
| `aos effects` | Managed raw writers, launchers and monitor operators prepare and reconcile, then inspect pending effects after loss. Merger reconciles receipts on recovery. Commit, tag, draft and landing wrappers journal internally. | [Effects](../../../skills/pr-protocol/references/scheduling.md#effects), [merger](../../../skills/pr-merger/SKILL.md) | Domain |
| `aos decisions` | Owner, its scheduler or root asks, checks status, closes or escalates. Assigned ruler checks status and replies. | [Decisions](../../../skills/pr-protocol/references/decisions.md), [owner fixes](../../../skills/pr-owner/references/fixes.md#ask-once) | Domain |
| `aos handoff` | Supervisor or substitute primary operator begins, inventories, disables and completes. Successor binds, inventories and attests. Recovery checks status or aborts before disable. | [Single-seat handoff](../../../skills/pr-protocol/references/scheduling.md#single-seat-handoff) | Domain |
| `aos watch` | Approved director or queue root starts and stops shadow collection. Primary operator enables or disables delivery. Enabled seats wait, fetch and ack. Parents forward. Supervisor or operator sets quiet periods. Status, report and switch need no seat. | [Unified watch](../../../skills/pr-protocol/references/watch.md) | Domain |
| `aos activity` | With capture enabled, director and coordinator read and ack on existing wakes. Any active seat may emit progress. Operator checks status, starts, stops, retires readers, summarizes, exports, prunes and recovers. | [Activity](../../../skills/pr-protocol/references/activity.md) | Compatibility view |
| `aos thread` | On T3, roots guard before claiming with a narrow work-on-issue exception. Landing also guards internally. Top-level director, coordinator, work-on-issue, designer, owner or ruler uses `done` and conditional `unpinned` on settlement. Delegated children including merger never run `done`. | [Landing](../../../skills/pr-protocol/references/scheduling.md#landing-supervisor), [T3 settlement](../../../skills/pr-protocol/runtime/t3.md#opsettle) | Pass-through |
| `aos workspace` | Director and coordinator locate fleet state. Designer and ruler locate issue or PR state. Owner and implementer locate PR handoffs. Merger references the script-written fleet batch log. | [Director state](../../../skills/pr-director/references/seats.md#the-state-file), [lane](../../../skills/pr-coordinator/references/board-mode.md), [merger handoff](../../../skills/pr-merger/SKILL.md#handoff) | Pass-through |
| `aos prune` | Director at rotation and coordinator at handoff prune old workspace files. Repository worktree cleanup on landing or settlement is separately configured. | [Rotation](../../../skills/pr-director/references/seats.md#rotation), [handoff](../../../skills/pr-coordinator/SKILL.md#handoff) | Pass-through |

## Board, issues and PRs

| Route | Who uses it and when | Procedure | Proposed route |
|---|---|---|---|
| `aos board` | Assistant inspects show, candidates and landing show. Designer checks show. Director runs show, candidates, labels, open, title, plan, sweep, ack, watch, heartbeat, main-red, offboard and close. T3 launchers use title for supported seats. Lane coordinator runs inbox and ack. See landing breakdown below. | [Board](../../../skills/pr-protocol/references/active-board.md), [director wake](../../../skills/pr-director/references/wake.md), [lane](../../../skills/pr-coordinator/references/board-mode.md) | Domain |
| `aos project` | Assistant requests status. Operator optionally runs setup and sync. Director's board watch syncs indirectly. | [Project setup](../../../skills/pr-protocol/references/install.md#set-up-the-project-board-optional) | Pass-through |
| `aos issues` | Director checks assignments while scheduling. Shared claim reference describes `--free`. | [Scheduling](../../../skills/pr-director/SKILL.md#scheduling), [claims](../../../skills/pr-protocol/references/tags.md#issue-claims) | Pass-through |
| `aos issue brief` | Designer reads the design issue. Owner prepares scope and reader input. | [Design](../../../skills/pr-designer/SKILL.md#before-designing), [draft](../../../skills/pr-owner/references/build.md), [review prompt](../../../skills/pr-owner/review-subagent-prompt.md) | Pass-through |
| `aos claim-issue` | Owner opens a draft with `--branch`. Shared claim procedure also covers linking or retrying with `--pr`. | [Draft](../../../skills/pr-owner/references/build.md#open-the-draft), [claims](../../../skills/pr-protocol/references/tags.md#issue-claims) | Domain |
| `aos tag` | Owner, implementer, assigned ruler, reviewer, director, coordinator and designer have action-specific uses. See breakdown below. | [PR actions](../../../skills/pr-protocol/SKILL.md#actions), [board actions](../../../skills/pr-protocol/references/active-board.md) | Domain |
| `aos pr collisions` | Allocators compare overlapping PRs once commits exist. | [Allocation](../../../skills/pr-protocol/references/scheduling.md#allocate-work) | Pass-through |
| `aos pr stack` | Owner checks stack order and routes base updates. | [Build](../../../skills/pr-owner/references/build.md#build) | Pass-through |
| `aos pr brief` | Owner prepares implementer and review inputs. | [Implementer prompt](../../../skills/pr-owner/pr-implementer-prompt.md), [rounds](../../../skills/pr-owner/SKILL.md#stage-2-rounds) | Pass-through |
| `aos pr closing` | Implementer verifies expected issue links. | [Build](../../../skills/pr-implementer/SKILL.md#build) | Pass-through |
| `aos pr review-package` | Owner prepares full first and cold reads, then deltas with `--since` for subsequent rounds. Reviewer receives the file. | [Rounds](../../../skills/pr-owner/SKILL.md#stage-2-rounds), [cold read](../../../skills/pr-owner/references/cold-read.md) | Pass-through |
| `aos review` | Owner plans, derives verdict and verifies. Reviewer attests. Owner, supervising coordinator or root checks status. Root alone classifies. | [Classification](../../../skills/pr-protocol/references/scheduling.md#review-classification), [attestation](../../../skills/pr-reviewer/SKILL.md#attest-before-returning) | Domain |
| `aos pr resolution` | Owner verifies a conflict merge against the signed head and base. | [Resolution verify](../../../skills/pr-owner/SKILL.md#resolution-verify) | Pass-through |
| `aos pr sweep` | Coordinator polls its standalone queue or filters a lane. Director gets sweep data indirectly through board operations. | [Lane](../../../skills/pr-coordinator/references/board-mode.md), [board collector](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/board.py#L180-L205) | Pass-through |
| `aos pr watch` | Owner and designer use the single-PR script where needed, including T3 fallback. Coordinator receives the operation section but uses sweep for its queue. | [Lifecycle](../../../skills/pr-protocol/references/lifecycle.md#watching), [T3 watch](../../../skills/pr-protocol/runtime/t3.md#opwatch-pr) | Pass-through |
| `aos status` | Owner reads CLAIM. Merger receives readiness through landing. | [Owner](../../../skills/pr-owner/SKILL.md), [landing checks](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/pr-merge-land.sh#L730-L787) | Pass-through |
| `aos merge land` | Merger runs once per granted PR with conditional recovery and gate options. Standalone admitted merge starts no merger seat. | [Merger](../../../skills/pr-merger/SKILL.md), [admission](../../../skills/pr-protocol/references/scheduling.md#admit-a-request) | Domain |
| `aos pr known-red` | No direct seat instruction. Merger's `merge land --gate … --known-red …` invokes the checker indirectly on a red gate. | [Gate check](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/pr-merge-land.sh#L1320-L1340) | Private |

**Board landing.** The [owner](../../../skills/pr-owner/SKILL.md#stage-3-signoff) enqueues and can
[withdraw](../../../skills/pr-owner/references/fixes.md#landing-recovery). [Roots](../../../skills/pr-protocol/references/scheduling.md#landing-supervisor)
show, select, signal ready, claim and confirm shutdown. The [merger](../../../skills/pr-merger/SKILL.md)
activates, checks show on recovery and records done or stop.

**Tag actions.** The owner posts `assign`, `review-claim`, `review-release`, `round-start`,
`verdict`, `finding` and `signoff`. Coordinator can release a dead owner's claim. Assigned ruler
can post a finding. Implementer posts `hold`, `finding-ack` and `hold-clear`. The action table
also allows a non-finder to acknowledge, an authorized supervisor to clear, anyone to
`reopen` and implementer or reviewer to send `split-request`. The claim helper posts
`issue-claim`. Director posts `director-claim` and `directive`, lane coordinator `register` and
`lane-report`, designer `design-done`. The board table allows any seat to `stand-down` within scope.

## Reports and analysis

The [daily and on-demand analysis procedures](../../../skills/pr-session-analyze/SKILL.md)
supply the session commands below. Session analysis reads Claude Code transcripts.
[Improvement decisions](../../../skills/pr-skills-improve/SKILL.md#decide) reuse the pricing tool.

| Route | Documented consumer and use | Proposed route |
|---|---|---|
| `aos report` | Report runs plan and generate on request for the HTML report. | Pass-through |
| `aos reports` | Session-report uses required, new and check. Coordinator checks required. Director [lists lane reports](../../../skills/pr-director/references/session-report.md). Session-analyze reads last. Skills-improve uses last, digest, list and [dir](../../../skills/pr-skills-improve/references/run.md#the-log). | Pass-through |
| `aos session analyze-fleet` | Session-analyze writes the daily digest. | Pass-through |
| `aos session analyze-transcripts` | Session-analyze compares token use across dates. | Pass-through |
| `aos session analyze-bash-tools` | Session-analyze inspects command families by output size. | Pass-through |
| `aos session analyze-wallclock` | Session-analyze attributes elapsed time within a session. | Pass-through |
| `aos session analyze-sed-calls` | Session-analyze inspects individual sed calls. | Pass-through |
| `aos session analyze-echo-calls` | Session-analyze names this alternative for echo calls. | Pass-through |
| `aos session analyze-aos-calls` | Session-analyze names this alternative for fleet script calls. | Pass-through |
| `aos session compact-payback` | Session-analyze measures compaction costs and savings. | Pass-through |
| `aos session cost-whatif` | Session-analyze uses price and effort. Skills-improve evaluates proposed changes. Report cites pricing methodology. | Pass-through |
| `aos session doc-reads` | Session-analyze checks required reads and repeated file reads. | Pass-through |
| `aos session test-broker-usage` | No direct seat call. Optional [usage configuration](../../../skills/pr-protocol/references/install.md#give-the-repo-its-own-scripts) invokes the script with `--runs` for session-analyze. | Private |

## Setup, telemetry and worktrees

| Route | Documented consumer and use | Procedure | Proposed route |
|---|---|---|---|
| `aos setup` | Setup and setup-machine run check. Director can check model gaps without a reader. Loader also reports setup state. | [Model setup](../../../skills/pr-director/references/seats.md#model-setup) | Pass-through |
| `aos skills update` | Operator plans and runs updates, checks installation, renders and unrenders. Wrappers use preview, merge and check. | [Updates](../../../skills/pr-protocol/references/install.md#update-the-skills) | Pass-through |
| `aos skills test` | Installer runs consumer tests in a scratch repository. | [Installation](../../../skills/pr-protocol/references/install.md#install-the-skills) | Pass-through |
| `aos skills migrate` | No invocation found in distributed instructions. Operator is directed to the upstream migration index. | [Migrations](../../../skills/pr-protocol/references/install.md#run-the-migrations) | Removal candidate |
| `aos read-files` | Optional configured tool for seats. No specific role required to invoke it. | [Tool configuration](../../../skills/pr-protocol/references/install.md#give-seats-tools-optional) | Pass-through |
| `aos events` | Assigned committer uses commit or record for evidence. Landing seat may confirm a separate merge path. No specific role mandated for commit. | [Shadow telemetry](../../../skills/pr-protocol/references/install.md#shadow-telemetry), [journal](../../../skills/pr-protocol/references/scheduling.md#effects) | Core reads, private writers |
| `aos telemetry` | Operator registers and checks capabilities, health, usage, coverage, activity, execution, seat or lineage. Update and seat initialization repeat registration indirectly. | [Shadow telemetry](../../../skills/pr-protocol/references/install.md#shadow-telemetry) | Pass-through |
| `aos worktree create` | Optional checkout recipe. T3 describes returned actions. No named seat invocation. | [Worktree setup](../../../skills/pr-protocol/references/install.md#set-up-t3-worktrees-optional) | Pass-through |
| `aos worktree prepare` | Create runs preparation indirectly. T3 may run the script directly on creation. | [Worktree setup](../../../skills/pr-protocol/references/install.md#set-up-t3-worktrees-optional) | Private |
| `aos worktree link` | Optional hook recipe links untracked files. No named seat invocation. | [Worktree setup](../../../skills/pr-protocol/references/install.md#set-up-t3-worktrees-optional) | Private |
| `aos worktree dirty` | Shared diagnostic. Coordinator receives primary checkout warnings indirectly through PR sweep. | [Primary checkout](../../../skills/pr-protocol/SKILL.md#the-primary-checkout) | Pass-through |
| `aos worktree size` | Configuration describes the size warning. No named seat invocation. | [Environment](../../../skills/pr-protocol/references/install.md#write-pr-skillsenv) | Private |

## Paths outside the launcher

- [Installation and migration](../../../skills/pr-protocol/references/install.md#install-the-skills)
  use upstream [layout.py](../../../scripts/layout.py) to locate distribution and migration roots.
  Operators also invoke [aos-skills-update.py](../../../skills/pr-protocol/scripts/aos-skills-update.py)
  directly for bootstrap, update and trusted-copy adapter checks or repair.
- Harnesses can call [aos-seat-hook.py](../../../skills/pr-protocol/scripts/aos-seat-hook.py)
  directly for [Claude or Codex events](../../../skills/pr-protocol/references/install.md#set-up-the-seat-hook-optional).
  The external collector reads through [pr-telemetry-fleet.py](../../../skills/pr-protocol/scripts/pr-telemetry-fleet.py).
  The operator uses the companion's own `pr-telemetry unregister` to disconnect it.
- The worktree, usage and tool examples above reference [prepare-worktree.sh](../../../skills/pr-protocol/scripts/prepare-worktree.sh),
  [test-broker-usage.py](../../../skills/pr-session-analyze/scripts/test-broker-usage.py)
  and [read-files.py](../../../skills/pr-protocol/tools/read-files.py) directly despite matching routes.
  Repository-defined commands and native Git, forge and harness tools vary by installation.
