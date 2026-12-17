# Replace a v0.8.5 installation

Use this procedure once for a primary checkout with a released **v0.8.5**
installation. The old launcher and the skills must match the lock at
`.aos-pr-skills/config/pr-skills.lock`. Resolve tracked patches and preserve
local edits separately first. Reapply custom behavior with [repository
plugins](extensions.md). The script leaves unrelated files, repository
settings and policy documents in place.

The script changes the installed files only. A fleet transition also needs
the [stopped-fleet procedure](migration.md). Stop receivers, schedules and
other writers in **all** checkouts before changing the distribution. Do
not resume until every checkout has a compatible launcher and skills.

## Starting fresh after a full drain

A stopped fleet may still contain unsupported records. Never delete them to
pass inventory. If any work must survive, resolve the inventory findings
on v0.8.5 and use the stopped-fleet procedure. This includes review
independence evidence for open work, pending messages and uncertain writes.

For a deliberate fresh start, the operator must verify that every assignment,
queue entry, review, message and external write is settled. Record controls
to reapply. Retire the old board and verify the destination before creating
another. Stop writers in every clone and worktree and archive the entire
old checkout and private state, including external state directories. Verify
the archive and leave the old installation offline.

Use a separate full clone of the consumer at the verified v0.8.5 installation
commit. Check that local configuration and environment paths do not refer
back to the archived store. Follow the no-store preview below, then perform
first enrollment with a new fleet identity. Verify repository identity,
gate policy and restored controls before dispatching work. Never run the
old and new fleets together.

## Prepare and preview

1. Use the [locked environment](packaging.md) in a separate checkout of the
   released v0.9.0 tag. Set `upstream` to its absolute path. Set
   `candidate` to an unused absolute path outside the consumer. Keep the
   prepared checkout and private cache available through recovery.
2. From the consumer's primary checkout, use an unbound operator shell.
   Remove `AOS_AGENT`, `AOS_SEAT` and `AOS_EXECUTION` from that shell.
   Use the same Python and cache throughout the transition.

```sh
export AOS_RUNTIME_CACHE="${AOS_RUNTIME_CACHE:-$HOME/.cache/aos/runtimes}"
driver="$upstream/.venv/bin/python"
"$driver" "$upstream/scripts/candidate.py" "$candidate" --tag v0.9.0
"$driver" "$upstream/scripts/package.py" prepare "$candidate"
```

3. For a previous fleet, follow the [backup and fence steps](migration.md#stage-the-fence)
   through the `staged` result. Keep the verified private backup outside
   the repository. Set `backup` to its absolute path and `digest` to the
   inventory digest. Use the prepared candidate above. Do not initialize
   another fleet.
4. Preview the distribution change with Bash. Only if no fleet store
   exists, omit the `--backup` and `--expect` line.

```bash
change=(
  "$driver" "$upstream/scripts/transition.py"
  --repo-root "$PWD" --from "$candidate"
  --backup "$backup" --expect "$digest"
)
"${change[@]}"
```

Inspect the proposed action and changed file count. Use the **transition**
digest from this preview for `approval`. The fleet inventory digest is a
different value. Apply the reviewed change, then inspect the installation.

```bash
"${change[@]}" --apply "$approval"
.aos-pr-skills/aos --operator setup doctor
git status --short
```

The tool checks the old lock against the release inventory, including
executable bits and rendered Markdown hashes. It also checks for changes
at candidate destinations. It saves the old distribution under
`aos-install/legacy-<digest>` in the private Git common directory. Keep
this directory private. The old snapshot can include local document
paths. The tool installs the runtime selector last. It never stages Git
changes, starts a receiver or opens the fleet for writes.

After verification, return to [publish the paused replacement](migration.md#publish-the-paused-replacement)
for a previous fleet. For a first enrollment, follow [managed setup](managed.md).
Keep older linked checkouts stopped until they have the same approved
installation. Propagate the complete reviewed Git change, including file
deletions. Check the installed launcher in each checkout.

## Recover or cancel

If interrupted, use the same package, checkout, cache and backup.
Run the preview again. Inspect the interruption flag and use its new
digest for another apply. Recovery accepts only the old or the proposed
content at each managed path. Investigate any other edit before continuing.

To cancel **before** promotion seals the old store, restore the distribution
first. The same commands can reverse an interrupted installation. Use
the digest reported by the rollback preview for `undo`.

```bash
"${change[@]}" --rollback
"${change[@]}" --rollback --apply "$undo"
```

Repeat the rollback preview and apply after an interrupted rollback. The
script refuses a change of direction during rollback. An existing 0.9
authority or a sealed marker prevents restoring the old distribution.
If the earlier installation attempt never wrote a journal or changed a
file, the original distribution is still in place.

Check that every old checkout has its original files. For a staged fleet,
use the **prepared candidate Python** for [migration rollback](migration.md#roll-back-before-the-seal)
to restore the paused authority. Never remove a marker or replace a
database manually. Verify holds, outstanding work and receiver status
before authorizing resume.
