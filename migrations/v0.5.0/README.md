# v0.4.0 to v0.5.0 (#168)

Run once per local fleet. Finish the v0.4.0 repo and machine migrations. Start from a clean committed v0.4.0
consumer checkout. Keep HEAD there through verification. Pause every writer, schedule and watch. Confirm the
old processes cannot receive work. Back up the managed tree, config, lock, local state and board body privately.
Keep a list of other open PRs, outstanding holds, claims, merge turns, directives and cursor positions.
Check every checkout points at the same absolute local AOS_DIR. A network mount is unsupported.

Clone the upstream tag v0.5.0 into a temporary directory. Review migrate.py there. Run from the consumer root.
Use a private JSON inventory outside Git. Include every live owner from the current board, earlier boards,
open PRs and issues, local queues, handoffs and thread records. Verify identity from the actual dispatch.
An empty owners array is valid for a fleet with no history. Use the exact historical signature as the key.
Give each live assignment a unique safe seat ID. List parents by seat. Put known private runtime evidence
under runtime. Mark inactive owners historical. Stop for ambiguous owners. Never infer a match from a short ID.

```json
{
  "repository":"owner/repo", "primary":"build", "pausedAt":"2026-12-13T00:00:00Z",
  "owners":[
    {"signature":"d[pr-director|opus:medium]@box","seat":"d","mode":"role"},
    {"signature":"c[pr-coordinator|opus:medium]@box","seat":"c","mode":"board",
     "lane":"web","scope":{"board":7},"parent":"d","runtime":{"harness":"claude"}},
    {"signature":"x[pr-review-owner|opus:high]@box","historical":true}
  ]
}
```

Use role for other skills. Coordinators use fleet, issue (scope.issue), board or adopt (scope.board and scope.pr).
Record the source path with --lock if customized. Set STATE to the existing private state directory and INV to
the inventory. Set STEP to the absolute path of this tag's migrate.py.

```sh
python3 "$STEP" plan "$INV" --state "$STATE"
python3 "$STEP" prepare "$INV" --state "$STATE" --paused
```

All three steps use authenticated read-only gh API calls. Each scans the active and previous board,
open issues, open PRs and their reviews. Keep OWNER lines private. Resolve every missing signature in
the inventory and repeat plan. A failed read blocks the transition. Keep the same inventory after prepare.
The verifier rechecks the published authority line and continuity before it marks completion.

Review the plan before prepare. Insert the printed authority comment once as line two under the active heartbeat.
Keep the plan and historical comments intact. Prepare archives legacy thread records and replaced lane cursors under migration-v0.5.0 in private state. Reconcile open handoffs.
Move each config.json compaction entry into roles.<key>.compaction. Preserve model selection and required reads.
Resolve conflicts manually. Keep the alias and fleet ID in ignored machine settings. Check the GitHub repository.

Run the installed v0.4.0 aos-skills-update.py run v0.5.0. The bridge validates the committed source after the
working lock moves. The file check must print `MIGRATE|pending|v0.5.0|fleet|verify` even with a custom verify
command. Keep writers paused. Compare both boards, issue and PR owners, holds, queues, handoffs and cursors
against the backup. Check each inherited lane, parent and prior execution. Confirm no other active board.
Only after these manual checks run the following commands.

```sh
python3 "$STEP" verify "$INV" --state "$STATE" --paused --checked
.agents/skills/pr-protocol/scripts/aos-skills-update.py check
```

Require a clean check with no pending line. Repeat with the same inventory after interruption. Stop on drift.
Commit the managed files and lock together. Smoke-test the director and one lane privately before resuming.
Verify delivery to each replacement and that the prior recipient is disabled. Resume with --seat and the
verified ID. Keep historical actions unchanged. Recover old claims with their exact canonical --for key.

For a skipped prerequisite or failed update save the diff and untracked inventory. Restore only the managed
skills and lock from HEAD in both index and working tree. Remove only new files introduced by that update.
Check both diffs and preserve unrelated changes. If uncertain recover the backup. Restore state and the
original board body together while paused. Finish and commit v0.4.0 before retrying. After new writes begin,
reconcile them before any rollback. Never roll back only the lock.
