# Rule and storage parity

[Design](README.md) · [Seat consumers](consumers.md) · [Route targets](interfaces.md) · [State management](state.md)

Start with the [v0.8.3 distribution](https://github.com/airstack/pr-skills/tree/v0.8.3/skills).
The [ce818ca launcher](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/tools/aos.py)
is a proposed entry point for those callers. A route count alone misses both internal
writers and work performed outside a command. This is a static source comparison.
Actual use by consumer scripts, configured commands and people remains unmeasured.

This baseline predates v0.8.4. Include its retirement guidance, review depth
normalization and prohibition on shared dependency directories in the upgrade
fixtures. Check the last adopted patch again before cutover.

## What the registry covers

To reproduce the comparison, expand the session loop in `COMMANDS`. Resolve each
target under `skills/` and check its mode and entry point. Compare installed
Markdown references with shell calls, imports and subprocess targets. Distinguish
a printed instruction from a program that actually invokes a helper.

| Check | Result | Consequence |
|---|---|---|
| Candidate targets | 47 explicit and 11 generated routes resolve to 58 distinct files. The launcher supplies Python for `events` and `telemetry`, Bash for `skills test`. | Preserve interpreter choice, checkout, arguments, streams and per-command exits. Launcher help stops before execution. |
| Released targets | 56 files exist. Only `handoff` and unified `watch` are new targets. | Compare released behavior behind each route, including old board and PR watches. |
| Released prose | 54 of 56 filenames appear in installed Markdown after expanding `analyze_{sed,echo,aos}_calls.py` in [session analysis](https://github.com/airstack/pr-skills/blob/v0.8.3/skills/pr-session-analyze/SKILL.md). | Trace the two exceptions below. A mention does not establish a public interface or actual use. |
| Routing | `os.execvp` replaces the launcher. Installed scripts can still run directly. | Instrument the domain operation and its result. A launcher-only log misses nested calls, completion and direct invocation. |

## Old writer gate

The v0.8.3 and v0.8.4 skills use script paths directly. Updating the primary
checkout leaves old copies in linked trees. For each released path in the
[route map](interfaces.md#cli-entry-points) and each indirect writer below,
record its first effect and check the actual installed version. Preserve
read-only tools. In the upgraded distribution, forward supported old writer
paths to the same typed operation or refuse unsupported use with exit 2
and the approved replacement command before any side effect.

| Path or class | Old state loader before first write? | Cutover evidence |
|---|---|---|
| Fleet transactions and locked mailbox operations | Yes on the managed transaction paths | Exercise the incompatible marker from an old tree. Check that both stores stay unchanged. |
| `aos-tag.sh` | Its post intent checks existing fleet state before the forge call | Retain the marker. Verify zero forge writes with a stub, including direct script invocation. |
| Landing, board, setup, hooks, schedules and external adapters | Verify each branch separately. A later guard cannot cover an earlier effect. | Trace local and external effects. Disable or isolate every unguarded path and reroute active callers. |

This table sets the test criteria. Produce the per-path results in the upgrade
rehearsal against the last installed patch. Treat unknown coverage as unguarded.
Block conversion while any reachable writer lacks a verified refusal or an
approved route. A pre-upgrade script may have its own refusal code. Never
rewrite a user's open branch to install a shim.

## Operational rules

Current owners below are files in [the released scripts directory](https://github.com/airstack/pr-skills/tree/v0.8.3/skills/pr-protocol/scripts)
unless marked candidate. **F** means the primary checkout's `fleet.json`, shared
by linked trees. **State** means resources committed through the core state manager
in one transaction on the selected storage backend. The named domain owns the
rule. **History** is optional diagnostic evidence. Nothing needed for authority,
retries, delivery or recovery depends on its availability.

| Rule | v0.8.3 owner and evidence | Proposed owner and store | Scope | Target |
|---|---|---|---|---|
| Match repository, machine, fleet, epoch and schema before use | `aos_state.py` init, read, transaction, F and lock | Core, fleet identity, machine enrollment and revision | Fleet and machine | Refuse missing, pending or mismatched state. Initialize explicitly. |
| Bind one live execution and route to a unique receiver | `aos_binding.py`, `aos_receivers.py`, `aos_seats.py`, F seats, requests and aliases | Seats, state bindings and fences | Seat, parent, execution | Preserve continuation, verified retirement and identities required by live subjects. Reject stale writes. |
| Admit, refer, dispatch, reserve, expand, bind and release | `aos_scheduler.py`, `aos_reservation.py`, F roots and assignments | Scheduler, state reservations and permissions | Root, lane, issue, PR | Check overlap and terminal permission on retries too. Keep standalone and supervised work. |
| Send, replace, clear, cancel, read and acknowledge | `aos-message.py` → `aos_mail_cli.py`, `aos_inbox.py`, `aos_mail_store.py`, F token paired with `inbox.sqlite3` | Mail, state bodies, current slots, audiences and receipts | Fleet, lane, seat, issue, PR and receiving execution | Preserve pending recipients and persistent instructions. Reject orphan or mismatched stores. |
| Pause, resume, hold, release and guard writes | `aos-fleet.py` shares the mail path. `aos_binding.legacy_paused` also reads `fleet/director.md`. | Controls, state effective restrictions | Same selectors plus commit, push, ready, merge | Import the legacy pause before retiring its reader. Recheck every applicable control at the action. |
| Ask for advice or a ruling and reconcile the answer | `aos_decisions.py` scope, delivery, pending, F decisions | Decisions, state requests and obligations | Requester, assigned ruler execution, issue or PR | Preserve pending rulings until reconciled. An answer grants no write permission. |
| Record an external intent and reconcile its outcome | `aos_effects.py` prepare and reconcile, F effects | Effects, state keys, fingerprints and receipts | Assignment, kind, target, revision, round | Preserve all [11 kinds](interfaces.md#external-operations-in-the-effect-journal). Commit intent before I/O. Reconcile ambiguous results before retry. |
| Prepare briefs and bound file reads | `issue-brief.sh`, `pr-brief.sh`, `review-package.sh`, `tools/read-files.py`, GitHub and local files | Workspace, private artifacts | Issue, PR, head or file range | Preserve folded issues, package identity and truncation markers. Keep file contents out of events. |
| Check closing intent, stacks, collisions and resolutions | `check-closing-intent.sh`, `stack-check.sh`, `collision-matrix.sh`, `resolution-verify.sh` | PR checks, fresh Git and forge evidence | PR, commits, branch chain or PR set | Preserve both closing channels and distinguish a failed read from a clean result. |
| Claim work and open or link a draft | `aos-claim-issue.py` checks F, calls effects, GitHub, `aos-tag.sh` and optionally `t3-thread.py start` | Scheduler checks state, issue provider handles GitHub and effect receipts | Owner, assigned issues, lane, PR | Recheck the reservation. Recover partial public writes without a second draft. |
| Classify, plan, attest and verify review | `aos_review.py` inputs, independent, current, verify, guard_tag, F classifications and reviews, GitHub and package evidence | Review, state plans and attestations plus current forge reads | Owner, reader execution, PR, head, policy, package | Keep retired implementer evidence through subject closure. Invalidate changed evidence. Reuse the same checks for signoff, monitor, scheduler and landing. |
| Encode public actions and resolve historical authors | `aos-tag.sh` → `aos_tags.py` → `aos_tags_v1.py`, binding and review checks, GitHub comments and reviews | Tag codec and relevant domain, state identity mappings and remote IDs | Repository, subject, author, action | Preserve [19 actions](interfaces.md#public-github-actions), quarantine and unresolved identity handling. Keep public holds distinct from private controls. |

## Board, landing and monitoring

| Rule | v0.8.3 owner and evidence | Proposed owner and store | Scope | Target |
|---|---|---|---|---|
| Open, rotate and close a board, publish plan, heartbeat and lane orders | `board.py`, `board_core.py`, `aos_state.validate_board`, GitHub issue, labels, comments, `active-board` pointer | Board, state board ID, revision, lanes and directives. GitHub owns confirmed orders. State holds operation keys and receipts. | Fleet, director, board, lane | Validate identity and uniqueness. Preserve inspection and late posts across rotation. Inventory outside readers before dropping the issue. |
| Sweep, read inbox and advance marks | `board.py` sweep, inbox, ack and `board_core.mark`, `board/state-{director,lane-…,clocks,watch}.json` | Board, state per-reader cursors and outstanding work. Rebuild derived caches. | Director and lane agent across boards | Preserve unread work and report obligations. Map old comment marks explicitly. Watch acknowledgment cannot advance a board mark. |
| Derive issue status and publish a project | `aos-issues.py`, `board_core.derive_state`, `aos-project.py`, `status.json`, GitHub Projects | Issues and project integration, forge evidence, disposable cache, state sync progress | Repository, milestone, project item | Retain fresh reads and setup and sync writes. Project sync differs from mirroring the coordination issue. |
| Mark main red and admit a fix | `board_turn.py`, `board_core.read_main_red`, `board/main-red.json` | Landing, state incident and eligible fix | Fleet and optional issue | Preserve until explicit clearance. Recheck before the write. |
| Serialize lane merges without an active root or lease | `board_turn.py`, `board_core.read_turn`, `board/merge-turn.json`, `merge-queue.json` | Landing, state queue and exclusive grant | Lane, holder, PR list | Preserve waits, yield, release, priority and stale handling. Translate outstanding turns before retiring this writer. |
| Detect stalled runs and prevent reacquisition after success | `pr-merge-land.sh` beat and exit trap → `board_turn.py`, `board/land-<lane>.json` and `landed-<lane>.json` | Landing, state run heartbeat, terminal result and completed PRs | Lane, run and PR | A missing final beat requires reconciliation. Preserve completed-work suppression. |
| Offer, claim, activate, renew, stop and confirm a merger | `board_landing.Queue`, F landing queue, skipped roots, revision and lease | Landing, state ordered work and generation fence | Fleet including boardless work, root, merger execution and head | With roots or a lease, legacy merge-turn mutations already refuse. Maintain one grant across both modes. Require shutdown evidence before replacement. |
| Preflight, update, verify CI and land | `pr-merge-land.sh` calls board, seats, review, effects, status, gate helpers and GitHub | Landing orchestrates review, CI and effects, state receipts and forge evidence | PR, signed head, base and active grant | Retain human CI policy, generated-file recheck, conflict return, gate checks and post-merge cleanup. Distinguish refusal from failed evidence. |
| Detect board, PR and thread changes | `board_watch.py` watch lock, `watch.json` and watch state, `pr-sweep.sh` temporary snapshot, `pr-thread-watch.sh` polling | Monitoring, state pending work and source revisions, replaceable snapshots | Director, queue, PR set or thread | Keep role fallbacks, takeover outcomes and degraded reads. Preserve project sync on the board watch path. |

## Other stores and callers outside the registry

| Rule | v0.8.3 owner and evidence | Proposed owner and store | Scope | Target |
|---|---|---|---|---|
| Load required reads, select a model and record overrides | `aos-read-protocol.py` imports protocol, runtime and models. `aos-models.py`, `aos_picks.py`, config, `models/{working.json,filled.json,picks.jsonl}` | Runtime and model policy, config and state selections, diagnostic pick export | Machine, role, lane and PR | Preserve approvals, avoidance, first picks and independence. Distinguish a recommendation from launch. |
| Observe sessions and compaction | Harness → `aos-seat-hook.py` → `aos_hook.py`, Claude or Codex adapter, `aos_seatrec.py` and loader write `fleet/seats/<session>.json` | Runtime, session observations and state execution link | Harness session, worktree, process | Keep fast fail-open hooks and unverified liveness. A session observation cannot bind or retire a seat. |
| Read and acknowledge optional activity | `aos-activity.py`, `aos_activity*.py`, F capture mode and `activity.sqlite` | Activity, scoped diagnostic pages and reader cursors | Fleet, lane or standalone subtree | Keep progress, gaps, export, retention and recovery visible. Reset invalid marks explicitly. No wake depends on capture. |
| Record shadow telemetry and serve the companion | `aos_events.py`, `events.sqlite`, `pr-telemetry-fleet.py` and outbound `aos_telemetry.py` | Telemetry compatibility adapter, versioned CLI read API and companion-owned cursor | Fleet, epoch, execution and sequence | Keep API 1 status and bounded events, error codes, file-only settings and explicit discontinuities. Verify old outbox handoff before removal. |
| Prepare trees, retain artifacts and settle threads | Worktree scripts, `aos-workspace.sh`, `aos-prune.py`, `t3-thread.py`, Git, private files and T3 | Workspace and runtime, local artifacts and state lifecycle references | Primary, linked tree, session and thread | Keep setup hooks, dirty checks, pins, report checks and cleanup. Workspace pruning deletes selected files. Tree removal uses a separate configured command. |
| Produce reports and session analyses | `aos-reports.py`, `pr-report/scripts/pr-report.py`, session scripts, `aos_transcripts.py`, `run_usage.py` | Reporting, configured report files, private transcripts and optional usage adapter | Session, PR and reporting window | Keep required reports and missing-data indicators. Exclude raw transcripts from shared events. |
| Bootstrap, render, verify and test an installation | `aos-skills-update.py`, `aos_tokens.py`, `test-skills.sh`, lock, config and managed files | Installer, checkout files and versioned migration plan | Consumer and linked trees | Keep direct bootstrap and recovery when the launcher is absent or broken. Test old overrides and stale trees. |

### Call paths to test separately

- `aos_state.transaction` saves F, attempts activity transitions under the lock
  and emits shadow lifecycle observations after unlocking. Tag and merge scripts
  also invoke `aos_activity_hooks.py` and `aos_events.py` directly. Exercise
  each capture switch independently. A failed observation cannot undo a write.
- `aos-status.sh`, issue briefs, sweep and thread watch invoke `aos_tags.py`
  directly. Sweep also invokes `aos_seatrec.py stale-trees`, primary dirty and
  status checks. Board reads invoke sweep and collisions. Scheduler next and
  review use status. A changed parser therefore affects multiple seats.
- Inspect the sourced shell libraries under `scripts/lib/` for environment
  resolution, closing links, check verdicts, failed steps and CI waiting.
  Trace configured verification and gate commands with fixtures. The registry
  cannot enumerate the consumer's shell commands.
- Worktree creation calls T3 start and prepare. Prepare invokes
  `AOS_WORKTREE_HOOK`. Thread settlement and landing can call repo cleanup.
  Session analysis can invoke `test-broker-usage.py` by direct path through
  `AOS_TEST_USAGE_CMD`. Preserve its `test-broker-usage/2` contract.
- The [fleet adapter](https://github.com/airstack/pr-skills/blob/v0.8.3/skills/pr-protocol/scripts/pr-telemetry-fleet.py)
  is an inbound process contract outside the launcher. Run its API 1 fixtures
  through the compatibility path. Keep reads free of writes, locks on the fleet,
  Git and network calls. The companion owns its config and collection.
  Seat initialization and the updater call registration through `aos_telemetry.py`.

## Candidate changes and removal tests

| Evidence | Disposition before release |
|---|---|
| [Migration bridge](https://github.com/airstack/pr-skills/blob/v0.8.3/skills/pr-protocol/scripts/aos-skills-migrate.py) checks a committed v0.4.0 lock and prepared v0.5.0 state. No installed prose calls the filename. | Candidate for removal from general help after verifying the historical updater path. It cannot migrate a v0.8.3 fleet. |
| `known-red.py` lacks a direct prose call. `pr-merge-land.sh` invokes it for `--known-red`. | Consider a private CI helper after checking overrides and direct use. Retain the evidence check and its failure cases. |
| [Handoff](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_handoff.py) adds subtree freeze, disable, bind, attest and complete. | The seats plugin owns replacement in state. Fence lost descendants and stale watch tokens. Preserve pending work and invalidate attestations on change. Test direct callers during freeze. |
| [Unified watch](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_watch_store.py) splits F subscriptions and generation, `watch.sqlite3`, heartbeat, switch and locks. `aos_watch_sources.py` separately interprets public tags. | Monitoring owns state reasons, batches, cursors and execution receipts. Use domain readers. Replace pilot controls and waiter-owned collection with the [opt-in design](README.md). Retain forwarding, fallback and restart tests. Kill the initiating thread independently of the service. |
| Candidate also adds cooperative board takeover, ordered landing batch output, merger suggestions, review input checks and decision activity. | Verify each delta separately against the candidate. Preserve fencing, batch order and validation. Suggestions grant no writes. Decision capture remains optional. |

Before deleting any path, check consumer config, hooks, scheduled tasks and direct
calls in a disposable rehearsal. Compare exit codes, machine-readable output,
effective permissions, unread obligations and external side effects after restart.
Repeat against the last adopted patch. An empty diagnostic trace cannot prove
a caller is unused.
