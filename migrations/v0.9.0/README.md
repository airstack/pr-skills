# Upgrade from v0.8.5 to v0.9

Use this guide for a consumer on the released **v0.8.5** installation. It is a
hard cutover. You stop the whole old fleet, replace the installed distribution
once and keep the old store as an archive.

- The v0.9 commands for issue and PR work need no fleet import, seat or
  managed fleet. Use them as soon as the cutover is verified.
- The old store is never converted or deleted. A verified backup stays outside
  the repository. Rollback restores the old files and the paused store.
- Only v0.8.5 has an upgrade path. For an earlier v0.8 release, first update to
  v0.8.5 with its [upgrade index](https://github.com/airstack/pr-skills/blob/v0.8.5/migrations/README.md).
  Verify and commit that installation, then return here.
- Use the stable `v0.9.0` tag for a real consumer. A candidate such as
  `v0.9.0-rc.12` is for a trial on a disposable full clone. This guide does
  not cover an upgrade between candidates. For a fresh test repository see
  [first install](../../skills/pr-protocol/setup/install.md#first-install).
- Cutover and rollback never start a receiver, schedule or watcher. You resume
  nothing until you decide to.

## Before you start

Search repository-owned files with `git grep -n -e read-files -e 'aos workspace read'`.
During the pause, change reader calls in scripts, hooks, policies and agent
instructions to `aos read`. Let the installer replace the launcher, lockfile
and bundled skills. Check local overrides separately.
Check readers that parse text output. A section now starts with a path,
selected range and total line count. Lines use `18 | text` instead of a tab.
The installed launcher resolves paths from the checkout root even when
called from a subdirectory. Use `aos read --toc PATH` to find a fragment
when a reference link does not already supply one. A truncated read ends with
`TRUNCATED|next=PATH:N-M` or `TRUNCATED|resume=INDEX:LINE`. The old `then=`
list is now `unprocessed=FIRST-LAST`. Continue with the same arguments and
`--resume INDEX:LINE`.


For a separate Git directory, verify the primary checkout marker using
[workspace setup](../../docs/workspace.md) before the transition.
Scoped review ignores `AOS_REVIEW_FINDINGS_ONLY`. Put any read-only reviewer
instructions in the repository policy. Restrict writes through repository
permissions if needed. Scoped commands do not run `AOS_PRIMARY_LINK_CHECK`.
Check dependency links before starting workers. Install dependencies in each
worktree and do not link `node_modules` to the primary checkout.

Inventory any generated-file checks, risky paths, CI exemptions and manual
workflows. Scoped `aos pr merge` ignores the old `AOS_GENERATED_*` and
`AOS_MERGE_*` settings, including workflow and job names. Before resuming,
move mandatory checks to required forge checks or repository enforcement.
Use [review rules and hooks](../../docs/scoped-policy.md) for advice.
Document who may start paid workflows. Verify on a trial PR that a generated
file change runs the intended check and that an omitted job is visible in
`aos pr tests N` when the forge exposes the required set.

1. Choose the tag, `v0.9.0` or a candidate for a trial. Follow
   [Prepare the release](../../skills/pr-protocol/setup/install.md#prepare-the-release)
   in a scratch directory outside the consumer. Keep `upstream` and `candidate`
   and the runtime cache until you finish or roll back.
2. List every job that calls the old tools: schedules, shell wrappers, the old
   watcher and notes in `AGENTS.md`. The old scripts under
   `.agents/skills/pr-protocol/scripts/` do not exist in v0.9.
   Replace each call with a `.aos-pr-skills/aos` command after the cutover.
   Save copies of the following settings outside the checkout. While paused,
   remove only the entries that call the retired scripts before replacing the installation.

   - Check `.claude/settings.json`, `.claude/settings.local.json` and Codex project
     hooks for `aos-seat-hook.py`, including absolute paths.
   - Remove the `prepare-worktree.sh` action from `t3.json` and check recipes it
     calls. Remove the imported run-on-create action in T3 on every machine.
     Keep unrelated actions. Check a fresh worktree before resuming.
   - Inspect user-level settings separately. Setup checks only project files.
3. Prepare the pinned runtime and set the variables. Use one cache for the whole
   cutover. Then change to the consumer's primary checkout.

```sh
export AOS_RUNTIME_CACHE="${AOS_RUNTIME_CACHE:-$HOME/.cache/aos/runtimes}"
driver="$upstream/.venv/bin/python"
"$driver" "$upstream/scripts/package.py" prepare "$candidate"
pin=$(cat "$candidate/.aos-pr-skills/runtime.sha256")
python="$AOS_RUNTIME_CACHE/$pin/bin/python"
```

## Pause the fleet and back up

Use an unbound operator shell in the primary checkout. Remove `AOS_AGENT`,
`AOS_SEAT` and `AOS_EXECUTION` from it.

1. Settle the work on v0.8.5. Drain the landing queue. Finish every effect,
   decision and review. The fence in step 6 refuses unsettled work and keeps the
   old installation intact.
   The [checklist](../../docs/migration.md#operator-checklist-for-an-unclaimed-landing)
   covers an offered or queued landing.
2. Pause the fleet with the v0.8.5 director command `fleet pause --fleet REASON`.
3. Stop every receiver, schedule, watcher and script in **all** checkouts.
   The tools cannot prove that they have stopped.
4. Copy the whole state directory to a private path outside every checkout.
   The default directory is `.aos-pr-skills/state`. Use `.aos` if the
   [supported settings](../../docs/migration.md#scope) name it.
   Set `backup` to the absolute path of the copy.

```sh
state=.aos-pr-skills/state  # Set state=.aos instead if configured there.
cp -a "$state" "$backup"
```

5. Inventory the backup. Set `digest` to the full `digest` value.
   Check the result for blockers. Resolve each blocker on v0.8.5.
   Review the `archived` counts. v0.8.5 retains reviews and classifications
   after a PR leaves the queue, and unread deliveries to completed seats
   after their executions end. Keep these records intact in the backup.
   The fence accepts that history when it is separate from current assignments.
   It cannot tell whether an unqueued PR is still open. Inventory open PRs
   separately and arrange a fresh review for any that will continue.
   The upgrade carries no old approval or classification forward.

   A delivery to a completed seat does not cancel another recipient's work.
   Reconcile pending mail for active seats. Unknown recipients, unfinished
   executions and persistent controls or keyed messages aimed at inactive
   seats still need attention. Keep the fleet pause in place.

```sh
"$python" -I -B -m aos migration inventory "$backup"
```

6. Stage the fence. Old writers in every checkout refuse from now on.
   Expect the `staged` phase. Do not run `fleet init` against the old store.

```sh
"$python" -I -B -m aos --repo-root . --operator migration fence "$backup" \
  --expect "$digest" --receivers-stopped --confirm-cutover
```

If the state directory has no `fleet.json` or mailbox, there is no old store.
Stop the old receivers and jobs, skip the backup, inventory and fence, and omit
`--backup` and `--expect` below.

## Replace the installation

Preview the change. Read the `action` and `changed` fields. Set `approval` to
the `digest` of this preview. It is the **transition** digest and differs from
the inventory digest.

```bash
change=(
  "$driver" "$upstream/scripts/transition.py"
  --repo-root "$PWD" --from "$candidate"
  --backup "$backup" --expect "$digest"
)
"${change[@]}"
"${change[@]}" --apply "$approval"
```

The tool checks the old lock, every old file and every mode first. It stops
for a local patch or an edited file. Move custom behavior into
[repository plugins](../../docs/extensions.md) and repeat. It leaves your
configuration, policy documents, state and other files alone. It saves the old
distribution under `aos-install/` in the private Git directory and installs the
launcher, skills and runtime. It writes the runtime selector and lock last.
It stages nothing in Git.

For an interruption, repeat the preview with the same package, cache and
backup. Apply the new digest. See [how the tool recovers](../../docs/transition.md#recover-an-interrupted-run).

## Verify

```sh
.aos-pr-skills/aos --operator setup doctor
.aos-pr-skills/aos --help
git status --short
```

1. `doctor` must report `ready: yes` and the target tag.
2. Review the changed files. Commit them on a branch. Include the removed old
   files. Link, branch and merge this change like any other.
3. `setup check` reports `fleet.unenrolled` until you enroll a managed fleet.
   Scoped issue and PR work does not need enrollment. If it reports
   `runtime.invalid_policy`, the repository has no `config.json`. Create the
   starter below. Skip this when your v0.8.5 setup already has one. A
   `runtime.invalid_machine` message means the machine inventory in
   `config.local.json` is absent. Follow [machine setup](../../skills/pr-protocol/setup/machine.md).
4. If the check reports a Claude discovery warning, follow
   [link repair](../../skills/pr-protocol/setup/install.md#restore-claude-skill-discovery).
5. Update each linked checkout to the same commit. Check its launcher with
   `.aos-pr-skills/aos --help`. Keep old receivers stopped.
6. The scoped board does not inherit the v0.8.5 pause or PR holds. Keep old
   automation stopped. Record any continuing holds on the new board before
   restarting workers and confirm them with `aos report --fleet`.
7. Replace the old jobs that you listed. Check for retired script warnings with
   `.aos-pr-skills/aos --operator setup check`. End old sessions and start fresh
   ones with the new role skills when you resume.

```json
{"schema": 1, "roles": {"review-reader": {"models": ["@top"], "differFrom": "implementer"}}}
```

Review [native settings](../../docs/native.md#commit-attribution) for commit
trailers and public tag fields before the first post.

## Roll back

Roll back before you resume any work on v0.9, and before you commit the
cutover if you can. Rollback ends when you publish a managed fleet from the
archive. Use the same package, cache, backup and inventory digest. Keep
receivers stopped. Set `undo` to the `digest` of the rollback preview.

1. Restore the distribution.

```bash
"${change[@]}" --rollback
"${change[@]}" --rollback --apply "$undo"
```

2. Restore the paused store with the pinned runtime from the same candidate.

```sh
"$python" -I -B -m aos --repo-root . --operator migration rollback "$backup" \
  --expect "$digest" --receivers-stopped --confirm-cutover
```

3. Restore the saved hook entries and imported T3 actions after the old scripts are back.
   Expect `rolled_back`. Verify the v0.8.5 files, the store digest and the
   controls. Run `git status --porcelain` in every checkout. It must show no
   residue. If you committed the cutover, the old files appear as a change.
   Review it and commit the restoration.

Rollback does not restart anything. The fleet pause stays in force. Rollback
does not undo public comments, reviews, merges or other writes made on v0.9.
Check outstanding writes and queued work on the forge before you resume any
v0.8.5 receiver, schedule or watcher. Only then release the pause.
Never edit a marker or replace a database by hand.

## Later

- To update a v0.9 installation use the [paired updater](../../skills/pr-protocol/setup/install.md#update-an-installed-09-pair).
- To run a managed fleet again, follow [managed setup](../../docs/managed.md).
  You can [import the archive](../../docs/migration.md#publish-the-paused-replacement)
  from the same backup when its state qualifies. Otherwise start a new fleet.
  Never run both fleets together.
