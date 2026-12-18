# Replace a v0.8.5 installation

`scripts/transition.py` replaces the installed v0.8.5 launcher, skills and lock
with a paired v0.9.0 release or candidate. The ordered procedure, with the
pause, backup, fence and rollback commands, is in the
[v0.9.0 upgrade guide](../migrations/v0.9.0/README.md). This page explains what
the tool checks and how it recovers.

## What the tool does

- It accepts only the released v0.8.5 lock, with every file and mode unchanged.
  A tracked patch or edited file stops it before any write. Reapply custom
  behavior with [repository plugins](extensions.md). An earlier v0.8 lock gets
  the message to update to v0.8.5 first.
- It accepts only `v0.9.0` and `v0.9.0-rc.N` packages that you prepared outside
  the consumer, with the runtime cache outside it as well.
- With an old store, it requires the staged fence and the same backup and
  inventory digest. It never converts or deletes the store.
- It saves the old distribution under `aos-install/legacy-<digest>` in the
  private Git common directory. The snapshot can contain local document paths.
  Keep it private.
- It writes the runtime selector and then the lock last. It never stages Git
  changes, starts a receiver or opens the fleet for writes. It leaves
  configuration, policy documents, state and unmanaged files alone.
- Rollback restores only the old managed files. Run the
  [authority rollback](migration.md#roll-back-before-the-seal) separately for a
  fenced store. An existing v0.9 authority or a sealed marker prevents it.

## Recover an interrupted run

Use the same package, checkout, cache and backup. Run the preview again.
Inspect the `interrupted` flag and apply its new digest. Recovery accepts only
the old or the proposed content at each managed path. Investigate any other
edit before you continue.

Repeat the rollback preview and apply after an interrupted rollback. The tool
refuses to change direction during a rollback. If the first attempt never wrote
a journal or changed a file, the original distribution is still in place.

## Starting fresh after a full drain

A stopped fleet can still hold records the importer does not accept. Never
delete them to pass inventory. If work must survive in a managed fleet, resolve
the inventory findings on v0.8.5 and use the [stopped-fleet procedure](migration.md).
This covers review independence evidence, pending messages and uncertain writes.
The cutover itself needs none of this. The old store stays an archive.

For a deliberate fresh managed fleet, verify that every assignment, queue entry,
review, message and external write is settled. Record the controls to reapply.
Stop writers in every clone and worktree. Archive the entire old checkout and
its private state, including external state directories. Verify the archive.
Keep the old installation offline.

Use a separate full clone at the verified v0.8.5 installation commit. Check that
local configuration and environment paths do not point at the archived store.
Run the transition without an old store, then follow [managed setup](managed.md)
for first enrollment with a new fleet identity. Verify the repository identity,
gate policy and restored controls before you dispatch work. Never run the old
and new fleets together.
