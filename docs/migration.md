# Migrate a stopped v0.8.5 fleet

The [v0.9.0 upgrade](../migrations/v0.9.0/README.md) needs none of the import
steps below. Use them only to carry a qualifying fleet into a managed v0.9
fleet. The fence and its rollback are the same for both paths.

## Preview an offline copy

Use a private, consistent **copy** of a quiescent fleet state directory.
Include `fleet.json`, its paired `inbox.sqlite3` if present, and
`fleet/director.md` if present. Never point this tool at a running fleet.
Private bodies survive conversion. Keep the copy, the new workspace and
its exports outside any published artifact.

```sh
aos migration inventory /private/copy
aos --workspace rehearsal migration convert /private/copy --expect DIGEST
aos --workspace rehearsal state describe
aos --workspace rehearsal state export --limit 10
```

Replace `DIGEST` with the full digest returned by inventory. Both commands
read the source without invoking old writers or opening a journal. Inventory
runs the conversion in temporary storage and discards it. Conversion
publishes a closed SQLite file to a fresh offline workspace after validating
the snapshot again. Existing destinations, paths inside the source and
managed repositories are refused. The CLI returns exit 1 for a blocked
rehearsal. The source stays unchanged. If inventory returns any
`recheck_queued` rows, follow the checklist below before conversion.

## Operator checklist for an unclaimed landing

1. While the old installation still owns the fleet, stop dispatch and
   inspect `.aos-pr-skills/aos board landing show`. Save the owner, root,
   lane, issue, exact head, dependencies and every existing hold. A claimed,
   active or uncertain lease requires shutdown and destination reconciliation
   on v0.8.5. A timeout cannot establish the result of a merge.
2. Use the director's v0.8.5 `fleet hold --pr N --action merge REASON`
   for each queued PR without a merge hold. Record the returned IDs.
   Use `fleet pause --fleet REASON` before stopping the receivers. Recheck
   the landing inventory and confirm no claimant, merger or pending write.
   Leave seats bound. Stop all receivers, background checks and scheduled
   writes in every checkout before copying the stores.
3. Run inventory on the copy. For each entry in `recheck_queued`, compare
   the PR, head, issue, root and owner with your saved inventory. Only
   independent rows with one PR and one issue per owner, a reports-only
   zero-reader plan and matching director classification qualify. The offer
   must be absent or unclaimed and match the queue head. Every PR needs its
   own active merge hold and the mailbox must contain a fleet pause.
4. If the preview matches, explicitly accept the replacement of **all**
   listed rows. Use a new workspace and the exact preview digest.

   ```sh
   aos --workspace queued migration convert /private/copy --expect DIGEST --recheck-queued
   ```

   Without this flag a nonempty preview returns
   `migration.recheck_ack_required`. The resulting workspace keeps each
   assignment, reservation and control. Its owner receives a durable
   `landing.recheck` inbox item with the old head. No lease, offer,
   classification, approval or queue position transfers. Reordering
   requires a fresh decision by the root. Inspect the result with
   `aos --workspace queued state export --limit 100` and check subsequent
   pages as needed. Treat the export as private.
5. For a blocked queue, consult `landing_blocker`. Return to the old
   installation with its original authority intact. Reconcile or finish
   the work there. For an unclaimed row only, the assigned owner or root
   can explicitly withdraw the exact head with
   `.aos-pr-skills/aos board landing withdraw --pr N --head FULL_SHA`.
   Check `landing show` again. Withdrawal does not complete a PR or
   satisfy dependencies. A retained review, unsupported seat or other
   unresolved record may still prevent conversion. Keep v0.8.5 in that
   case. Never delete records to force a pass.
6. A detached rehearsal cannot resume a production fleet. In the isolated
   cutover exercise below, compare the new owner inbox and the controls in
   both checkouts. Releasing the fleet pause must leave the PR hold active.
   Observe the current PR and issue links again. Require a fresh
   classification and all current reviews before attempting to enqueue.
   Only the authorized operator may release imported holds.

## What is checked

- Schema, authority identity, unique active receivers, parent relationships,
  roots, terminal permissions and assignment membership.
- A paired mailbox has the same fleet, epoch and token. Orphans, missing
  databases, journal files and incomplete writes block the rehearsal.
- Active transient audiences retain their recorded pending flags. Keyed
  instructions follow current membership. Acknowledgments belong to the
  current execution for a keyed instruction and to the logical seat for a
  transient one. New message IDs and control tokens use `m-OLDID`.
- The rehearsal preserves scoped holds. A pause in the director header
  becomes a fleet pause with token `legacy-pause` if one was missing.
- An unsupported landing, claimed lease, pending effect, unresolved
  decision, unfinished dispatch, unrelated review or unsupported scope
  stops conversion. Keep the source intact and reconcile work through the
  original installation. Never delete evidence to make a rehearsal pass.

## Move a stopped authority

Use this operator path only after the disposable rehearsal below succeeds.
The detached SQLite workspace cannot be activated. Publication rebuilds
from the verified v0.8.5 backup and leaves all controls in force. The
commands cannot prove that a receiver, schedule or direct writer has
stopped. The operator must verify this separately for every checkout.

### Restart contract

Keep the stopped source as an archive. The new fleet starts paused with
fresh receivers for active seats only. Inventory counts retired seats,
ended executions, resolved effects and closed decisions. Completed seats
reserve their old IDs. Previous executions and their known routes remain
fenced. The new authority retains implementer independence evidence.
Resolved effects and decisions stay in the archive. Do not resubmit old
intents to the new fleet. Inspect the destination if the outcome is uncertain.

An unfinished execution, pending effect, open decision or unread mail to
a retired seat blocks the transition. Reconcile these before stopping the
old writers. Drain other assignments and dispose of external board work
through the original tools. Never edit or discard records to force a fit.
Detached conversion checks the input. Promotion also checks the active
tree and every file in the source directories. Rehearse the entire
transition on a private copy before scheduling the real upgrade.

### Scope

This path accepts one director, coordinators and qualifying queued owners,
each with one current T3 execution. Earlier executions must have ended.
Every v0.8.5 writer must agree on one primary-checkout store. Supported
locations are the default `.aos-pr-skills/state` and `.aos`. A shared
`AOS_DIR=".aos"` in `.aos-pr-skills/config/pr-skills.env` can be paired
with the same absolute path in the primary `pr-skills.local.env`.
Use that directory for the backup. A default directory without fleet or
mailbox files is harmless. A second store, a symlink, a conflicting
worktree setting or an unsupported path stops the cutover. Leave all
settings unchanged until promotion or rollback finishes. Every old writer must
consult the released fleet loader or remain disabled. In addition to the
paired stores and lock, only the released ignore marker, an empty board
lock and empty pending hints for known executions are supported.
Unexpected files, free-text pauses without
mailbox controls, other stores and unresolved work block publication.
If these checks fail, keep the old installation intact and reconcile there.

### Stage the fence

1. Obtain the repository name and stable GitHub node ID from trusted
   installation records. Prepare the exact [candidate package](packaging.md)
   in a separate scratch directory. Keep the original distribution ready
   for rollback. Do not install over the running fleet.
2. Pause, drain and stop the fleet as described above. Include all
   linked checkouts. Use a private backup of the **entire** stopped state
   directory outside every checkout. Preserve that copy unchanged. The
   source and backup must be regular local paths without symlinks.
3. From the primary checkout, use an unbound operator shell with no
   `AOS_AGENT`, `AOS_SEAT` or `AOS_EXECUTION` exports. Set `candidate`
   to the prepared scratch checkout, `backup` to the absolute backup
   path and `AOS_RUNTIME_CACHE` to the same private directory used by
   `package.py prepare`. Run the pinned CLI directly before switching
   the installed launcher.

```sh
pin=$(cat "$candidate/.aos-pr-skills/runtime.sha256")
python="$AOS_RUNTIME_CACHE/$pin/bin/python"
"$python" -I -B -m aos migration inventory "$backup"
```

Check the inventory, including each queued PR. Set `digest` to its full
`digest` value. The following step is offline and changes only the old
authority marker under its writer lock.

```sh
"$python" -I -B -m aos --repo-root . --operator migration fence "$backup" \
  --expect "$digest" --receivers-stopped --confirm-cutover
```

A `staged` response means the old writer now refuses changes. Use the
[distribution transition](transition.md) to install and verify the same
pinned artifact in the primary checkout. Confirm that
old writers refuse in linked checkouts. Keep all receivers stopped.
Do not run `fleet init` against a previous fleet.

### Roll back before the seal

To cancel after distribution changes, [roll back the distribution](transition.md)
first, including linked checkouts. Keep receivers stopped. Use the **same
prepared candidate pin** from the primary checkout for the authority rollback.
This restores the original paused `fleet.json` only when its marker and
the rest of the snapshot still match and no new authority exists.

```sh
"$python" -I -B -m aos --repo-root . --operator migration rollback "$backup" \
  --expect "$digest" --receivers-stopped --confirm-cutover
```

After `rolled_back`, verify the v0.8.5 files, digest, controls, queue
and clean worktrees, then separately authorize the original receivers
to resume. Do not edit a marker or replace a database by hand.

### Publish the paused replacement

Enroll the host if needed with `.aos-pr-skills/aos --operator host enroll`.
Prepare a private JSON object keyed by every original logical seat ID.
Each entry needs a fresh execution and T3 route, verified routing, a
stable identity and a reference to the shutdown evidence. The example
shows one seat. The complete document must fit in 64 KiB.

```json
{
  "s-director": {
    "previous": "e-old",
    "execution": "e-new",
    "identity": "lead",
    "route": "t3:fresh-thread",
    "shutdown": "receipt-27",
    "routing_verified": true
  }
}
```

Verify the replacement routes without allowing receivers to write.
Keep the exact plan outside the repository. Supply it on stdin. Set
`repo` and `node` to the expected repository name and stable node ID.
The example explicitly accepts the previewed queue conversion. Omit
`--recheck-queued` for an empty queue. Publishing makes one read-only
GitHub request to verify the repository ID after local checks.

```sh
.aos-pr-skills/aos --operator migration promote "$backup" \
  --expect "$digest" --receivers-stopped --confirm-cutover \
  --repo "$repo" --node "$node" --recheck-queued < "$plan"
```

**Rollback ends when the old marker is sealed**, before publication by
rename. On interruption, check whether the new authority exists with
`.aos-pr-skills/aos --operator runtime inspect`. If the authority is absent,
retry the identical promotion with the same backup, host, pin, node and
replacement plan. If publication already succeeded, verify the existing
authority. Keep the fleet stopped if the result is ambiguous.

A successful `paused` result names the new fleet. Verify the replacement
executions, pending mail, assignments and holds via `state export`. Install
the same pin in all linked checkouts and verify their shared authority.
Check all external evidence again before separately authorizing resume.
The cutover neither releases holds nor starts background processes.

## Exercise a complete cutover in a throwaway repository

From the release checkout, use the [locked development environment](packaging.md)
and a local pr-skills repository containing the released v0.8.5 tag.

```sh
.venv/bin/python scripts/rehearse.py --upstream .
```

The script checks the tag against commit
`dabf6923795c87542c7b6ad9624e4952e808c987` and reads it with `git archive`.
It never checks out that repository. It creates its own temporary primary
and linked checkout, Git history, host enrollment, runtime cache and stub
executables. All six stages must print PASS.

1. The released launcher initializes a fleet. The released binding API
   creates a director, linked coordinator and linked owner. Released tools
   classify and enqueue a PR against a fake forge. The root receives an
   unclaimed offer. The director adds a message, merge hold and fleet pause.
2. A staging marker replaces `fleet.json` under the released `fleet.lock`.
   The old launcher, direct mailbox writer and board landing selection all
   refuse from the linked checkout. Rollback verifies the original snapshot
   digest, restores the previous launcher and authority, checks both
   worktrees for residue and confirms a real v0.8.5 write succeeds again.
3. The installed candidate converts a copy. Regular fleet initialization
   refuses to create a second authority. The rehearsal verifies the writer
   pin, message, pause and hold. The detached copy requires explicit consent
   for queue conversion. Releasing its pause leaves the PR held. Releasing
   its hold still leaves landing blocked until a fresh review.
4. The stopped fixture includes synthetic resolved effects, a closed
   decision, a completed designer and a prior coordinator execution.
   Attempts to reuse either thread or the retired execution ID fail.
5. The installed promotion command rebuilds state from the verified backup
   under a new fleet identity. It independently checks operator consent,
   successor coverage, the owner assignment and the pending re-review task.
6. Once the candidate passes validation, the old marker is sealed to the
   digest of the host, candidate, repository and replacement plan. The
   rehearsal interrupts publication at rename. Rollback and a changed plan
   both fail. The exact retry succeeds. Old executions stay fenced, both
   upgraded checkouts see the same message and the fleet stays paused.

The fixture uses local stubs for all provider calls. The interrupted
rename is injected at the CLI entry point. No real fleet, GitHub account,
harness session or consumer checkout participates in the rehearsal.
