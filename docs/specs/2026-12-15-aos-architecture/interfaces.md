# pr-skills message inventory at ce818ca

[Design overview](README.md) · [Event inventory](inventory.md)

These are command routes, public actions, journal operations and runtime operations. They are not a list of rows currently persisted. Links point to the inspected revision. See [the seat map](consumers.md) and [parity analysis](parity.md) before proposing removals.

## CLI entry points

| Command | Purpose | Implementation |
|---|---|---|
| `aos activity` | inspect, start or report fleet activity | [aos-activity.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-activity.py) |
| `aos board` | show, sweep, watch or update the board | [board.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/board.py) |
| `aos claim-issue` | claim an issue | [aos-claim-issue.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-claim-issue.py) |
| `aos decisions` | request or record a ruling | [aos_decisions.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_decisions.py) |
| `aos effects` | reconcile external actions | [aos_effects.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_effects.py) |
| `aos events` | record shadow telemetry | [aos_events.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_events.py) |
| `aos fleet` | check, pause, resume, hold or release | [aos-fleet.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-fleet.py) |
| `aos handoff` | freeze, replace and resume one seat | [aos_handoff.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_handoff.py) |
| `aos issue brief` | prepare an issue brief | [issue-brief.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/issue-brief.sh) |
| `aos issues` | list issue work | [aos-issues.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-issues.py) |
| `aos merge land` | &lt;pr&gt; [options]  verify and land | [pr-merge-land.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/pr-merge-land.sh) |
| `aos message` | send, read or acknowledge messages | [aos-message.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-message.py) |
| `aos models` | pick, explain or lint model policy | [aos-models.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-models.py) |
| `aos pr brief` | prepare a PR brief | [pr-brief.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/pr-brief.sh) |
| `aos pr closing` | check closing links | [check-closing-intent.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/check-closing-intent.sh) |
| `aos pr collisions` | compare changed files | [collision-matrix.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/collision-matrix.sh) |
| `aos pr known-red` | inspect known failures | [known-red.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/known-red.py) |
| `aos pr resolution` | verify conflict resolution | [resolution-verify.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/resolution-verify.sh) |
| `aos pr review-package` | prepare a review package | [review-package.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/review-package.sh) |
| `aos pr stack` | check a PR stack | [stack-check.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/stack-check.sh) |
| `aos pr sweep` | inspect PRs | [pr-sweep.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/pr-sweep.sh) |
| `aos pr watch` | watch PR threads | [pr-thread-watch.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/pr-thread-watch.sh) |
| `aos project` | read project status, set up or sync the project | [aos-project.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-project.py) |
| `aos protocol` | &lt;skill&gt; [options]  load role and runbook | [aos-read-protocol.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-read-protocol.py) |
| `aos prune` | prune inactive worktrees | [aos-prune.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-prune.py) |
| `aos read-files` | batch file reads | [read-files.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/tools/read-files.py) |
| `aos report` | write a PR report | [pr-report.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-report/scripts/pr-report.py) |
| `aos reports` | manage fleet reports | [aos-reports.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-reports.py) |
| `aos review` | plan and attest reviews | [aos_review.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_review.py) |
| `aos runtime` | inspect the active runtime | [aos_runtime.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_runtime.py) |
| `aos scheduler` | admit, reserve or dispatch work | [aos_scheduler.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_scheduler.py) |
| `aos seats` | manage seat bindings | [aos_seats.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_seats.py) |
| `aos session analyze-aos-calls` | session analysis | [analyze_aos_calls.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/analyze_aos_calls.py) |
| `aos session analyze-bash-tools` | session analysis | [analyze_bash_tools.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/analyze_bash_tools.py) |
| `aos session analyze-echo-calls` | session analysis | [analyze_echo_calls.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/analyze_echo_calls.py) |
| `aos session analyze-fleet` | session analysis | [analyze_fleet.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/analyze_fleet.py) |
| `aos session analyze-sed-calls` | session analysis | [analyze_sed_calls.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/analyze_sed_calls.py) |
| `aos session analyze-transcripts` | session analysis | [analyze_transcripts.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/analyze_transcripts.py) |
| `aos session analyze-wallclock` | session analysis | [analyze_wallclock.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/analyze_wallclock.py) |
| `aos session compact-payback` | session analysis | [compact_payback.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/compact_payback.py) |
| `aos session cost-whatif` | session analysis | [cost_whatif.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/cost_whatif.py) |
| `aos session doc-reads` | session analysis | [doc_reads.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/doc_reads.py) |
| `aos session test-broker-usage` | session analysis | [test-broker-usage.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-session-analyze/scripts/test-broker-usage.py) |
| `aos setup` | check machine setup | [aos-setup.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-setup.py) |
| `aos skills migrate` | prepare or verify a migration | [aos-skills-migrate.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-skills-migrate.py) |
| `aos skills test` | run consumer tests | [test-skills.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/test-skills.sh) |
| `aos skills update` | plan, run or check a tagged install | [aos-skills-update.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-skills-update.py) |
| `aos status` | check PR status | [aos-status.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-status.sh) |
| `aos tag` | &lt;number&gt; &lt;action&gt; --body-file FILE  post a tagged comment | [aos-tag.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-tag.sh) |
| `aos telemetry` | register or inspect telemetry | [aos_telemetry.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_telemetry.py) |
| `aos thread` | manage T3 threads | [t3-thread.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/t3-thread.py) |
| `aos watch` | collect, wait for and acknowledge pending work | [aos_watch.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_watch.py) |
| `aos workspace` | &lt;number&gt;\|fleet  locate private state | [aos-workspace.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-workspace.sh) |
| `aos worktree create` | create a worktree | [create-worktree.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/create-worktree.sh) |
| `aos worktree dirty` | inspect primary changes | [primary-dirty.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/primary-dirty.sh) |
| `aos worktree link` | link a worktree | [worktree-link.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/worktree-link.sh) |
| `aos worktree prepare` | prepare a checkout | [prepare-worktree.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/prepare-worktree.sh) |
| `aos worktree size` | measure a checkout | [worktree-size.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/worktree-size.sh) |

## Public GitHub actions

[aos-tag.sh](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos-tag.sh)

`assign`, `review-claim`, `review-release`, `round-start`, `verdict`, `finding`, `finding-ack`, `hold`, `hold-clear`, `signoff`, `reopen`, `split-request`, `issue-claim`, `director-claim`, `register`, `directive`, `lane-report`, `design-done`, `stand-down`

## External operations in the effect journal

[aos_effects.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_effects.py)

`launch`, `cancel`, `monitor`, `wake`, `draft`, `post`, `commit`, `push`, `ready`, `update`, `merge`

## Harness operations

[aos_protocol.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_protocol.py)

`start-seat`, `start-read`, `message-seat`, `stop-seat`, `background`, `wait`, `watch-pr`, `compact`, `link-pr`, `settle`, `schedule`, `discover`, `smoke-test`

## Claude hook inputs

[aos_hook.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_hook.py)

`skill`, `expansion`, `stop`, `pre-compact`, `post-compact`, `tool-batch`, `tool`

## Unified watch local reconciliation sources

[aos_watch_engine.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_watch_engine.py)

`control`, `inbox`, `review`, `classification`, `decision`, `landing`, `board`, `pr`

## Codex hook inputs

[aos_hook_codex.py](https://github.com/airstack/pr-skills/blob/ce818caeeb4120db33132db02e459c8ed8de9c01/skills/pr-protocol/scripts/aos_hook_codex.py) accepts `SessionStart`, `PreCompact` and `PostCompact`.
