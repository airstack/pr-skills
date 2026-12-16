# Upgrade a fleet from v0.8.3 to v0.9.0

## Prepare the release

In the upstream checkout with the v0.8.3 tag, run `python3 scripts/rehearse-fleet.py`.
Record the baseline and candidate SHAs and all fourteen PASS lines. Repeat on the final
committed candidate. The script builds two disposable fleets. Each has a temporary
upstream and a consumer with two linked worktrees. Its v0.9.0 tag exists only in the
fixture. It uses a fake forge. It makes no network calls and starts no real runtime.

The first fleet starts with no merger lease. It checks the installer, a conflicting edit,
an interrupted update, a full rollback before binding, launcher repair, old execution
refusal, fresh bindings and retained controls.

The second fleet queues a reviewed PR with the v0.8.3 tools. The root gets an offer and
never claims it. No merger starts. The tree stays bound and paused across the upgrade.
The rehearsal checks that the install and a rollback leave the queue, offer, seats,
pause and hold unchanged. It also checks that watch is off and no handoff is open.
An operator handoff then gives the director a new execution on the same seat. The
rehearsal rebinds the children and checks that the queue row, review plan, roots,
assignments, pause and hold stay the same. The shadow collector must read both the board and
the PR from the fake forge without changing authority, the queue or controls.
After an operator resume, the hold still blocks the queued PR.
Only the fixture releases its test hold. Two selections then produce one fresh offer
to the successor and no merger.

Verify actual shutdown, backups, external effects and runtime delivery separately.

## Before the switch

1. Stop new assignments. Drain work that needs to land. Record pending PR heads,
   reviews, board position, outstanding actions, controls and who must resume them.
   Confirm merger shutdown and inspect the queue. Stop if a claim or write is uncertain.
2. Have the director pause the fleet and record the pause ID and all independent
   holds before stopping its process.
3. Stop watches, scheduled wakes and writers across every checkout. Record each
   execution and confirm receiver shutdown. To retain a queued row, leave its
   tree bound and paused. v0.8.3 refuses to retire a queued owner or its ancestors.
   Retire other disabled receivers. Cancel unstarted assignments only after disabling dispatch.
4. Record the previous consumer commit. Back up private state, including the databases
   and their sidecars, while writers are stopped. Keep the backup outside version control.
   Check every checkout for local changes and resolve them before installing.

## Install and inspect

Use only the published tag. Follow [the first v0.9 update](../skills/pr-protocol/references/install.md#update-the-skills)
with the target tag's updater. Review and commit the skills, executable
`.aos-pr-skills/aos` and lock together. Update all participating checkouts to this commit.
Keep dispatch stopped during the switch.

Run both commands from the root of each checkout.

```sh
AOS_SKILLS_LOCAL_EDITS=no .aos-pr-skills/aos skills update check
.aos-pr-skills/aos fleet paused
```

Require the expected tag, `strict=yes` and `PAUSED|yes`. Compare the board, queue,
authority and hold IDs with the handoff. Use a seatless, read-only session for this inspection.
Reconcile pending effects before authorizing any retry. Start fresh receivers only after
the checks pass.

For a tree kept with a queued row, follow the
[single-seat handoff procedure](../skills/pr-protocol/references/scheduling.md#single-seat-handoff).
Run `aos handoff begin` with `--reason update` and
`--operator` on its root. Read `aos handoff inventory`. Compare its queue, lease,
assignments and reviews with the recorded pending work. Disable the root with each stopped
child as `--lost`. Bind the root's successor with the claim. This withdraws the unclaimed
offer and keeps the queue row. After attestation and completion, bind each child
again on its seat. Bind each coordinator before its PR owners.
After the resume, the root selects again. Leave independent holds in place. This handoff is a v0.9 write.

With operator approval, check [both pause sources](../skills/pr-director/references/seats.md#resume-lanes)
and resume only the agreed pause. Verify that
unrelated holds still apply. Retain existing delivery while evaluating shadow results.

## Roll back

**Before the first v0.9 binding or fleet write**, keep writers stopped.
Restore the prior skills and lock from the recorded consumer
commit in each checkout. Remove only the launcher added by this upgrade. Keep private
state and local configuration in place. If the upgrade was committed, commit the revert
and sync all checkouts. Require a clean `git status --porcelain --untracked-files=all`
and verify the prior installation and controls again.

**After any v0.9 binding or fleet write**, including a director that only inspected
the fleet, stop. The rehearsal does not prove the old version can read that state.
Keep the fleet paused. Reconcile writes, receipts, holds and activity. Test the old
readers against a private copy before an operator approves recovery. Follow the
[activity guide](../skills/pr-protocol/references/activity.md) and keep the newer history.
Never overwrite newer decisions or reactivate a fenced execution from a backup.
