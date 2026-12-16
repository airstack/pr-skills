# Upgrade a fleet from v0.8.3 to v0.9.0

## Prepare the release

In the upstream checkout with the v0.8.3 tag, run `python3 scripts/rehearse-fleet.py`.
Record the baseline and candidate SHAs and all eight PASS lines. Repeat on the final
committed candidate. The script creates a temporary upstream and a consumer with two
linked worktrees. Its v0.9.0 tag exists only in the fixture. It uses a fake forge.

The rehearsal checks the installer, a conflicting edit, an interrupted update, a full
rollback before restart, launcher repair, old execution refusal, fresh bindings and
retained controls. It starts with no merger lease. Verify actual shutdown, backups,
pending work, external effects and runtime delivery separately.

## Before the switch

1. Stop new assignments. Drain work that needs to land. Record pending PR heads,
   reviews, board position, outstanding actions, controls and who must resume them.
   Confirm merger shutdown and inspect the queue. Stop if a claim or write is uncertain.
2. Pause the fleet and record the pause ID and all independent holds. Stop watches,
   scheduled wakes and writers across every checkout. Confirm receivers are disabled
   before retiring them. Cancel unstarted assignments only after disabling dispatch.
3. Record the previous consumer commit. Back up private state, including the databases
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
authority and hold IDs with the handoff. Inspect from a fresh session while paused.
Reconcile pending effects before authorizing any retry. Start fresh receivers only after
the checks pass. With operator approval, check [both pause sources](../skills/pr-director/references/seats.md#resume-lanes)
and resume only the agreed pause. Verify that
unrelated holds still apply. Retain existing delivery while evaluating shadow results.

## Roll back

Keep writers stopped. Restore the prior skills and lock from the recorded consumer
commit in each checkout. Remove only the launcher added by this upgrade. Keep private
state and local configuration in place. Verify the prior installation and controls again.

If new seats have acted, stop and reconcile new writes, receipts, holds and activity
before rollback. Older readers may reject new events. Follow the
[activity guide](../skills/pr-protocol/references/activity.md) and keep the newer history.
Never overwrite newer decisions or reactivate a fenced execution from a backup.
