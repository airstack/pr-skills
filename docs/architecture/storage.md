# Local storage and recovery

[Architecture](README.md) · Proposed · M1 durability and M5 lifecycle

## One private home · M1

`$AIRSTACK_AOS_HOME` defaults to `~/.airstack/aos`. The layout is fixed.

```text
$AIRSTACK_AOS_HOME/
  cli/0.10.0/{.aos-release,aos,lib/,skills/}
  machine.json
  projects.json
  checkout-pins.json
  projects/p7/
    config.jsonc
    state/state.sqlite
    events/events.sqlite
    logs/
    messages/bodies/m91.r1
    messages/attachments/m91.r1.f8
    backups/
```

Resolve every directory and mount before creating files or SQLite sidecars.
Check ownership and private permissions. Reject unsafe links, network mounts
and unknown locality. Offer a local home. Never put the database in a checkout.
Use the [registration procedure](config.md) for missing projects.

## SQLite · M1

Use local WAL, foreign keys and `synchronous=FULL` on every state connection.
Set `wal_autocheckpoint=0` on command connections. The sweep holder runs
`PASSIVE` checkpoints when due and `TRUNCATE` only when idle. Skip on contention.
Track frames, oldest reader, checkpoint progress and WAL bytes. Close read
snapshots before rendering, waiting or network I/O. Page large reads. A long
reader can pin the WAL. Report the blocker, end oversized AOS reads at their
budget and retry on the next sweep. Never delete a live WAL.

Use a distinct 0.10 `application_id`, `user_version` for the physical schema,
separate plugin table versions and payload versions per event type. Probe
read-only before changing settings. Refuse unknown formats untouched. Recheck
inside writes. Migrate rows under exclusive maintenance after verifying a backup.
Never initialize over an older database.

### Busy, frozen or full

Budget 250 ms total for writer acquisition per command, clipped to the remaining
deadline. Include all busy retries. At exhaustion abandon the transaction,
release resources and return `STATE_BUSY`, exit 75, elapsed wait, project,
path and retry advice. A stopped writer may hold `BEGIN IMMEDIATE` indefinitely.
Report a possible paused process or container. Name a holder only when known.
Ask the operator to resume or stop that process. A lease cannot steal a SQLite
lock. Other writers suffer degraded availability until SQLite releases it.

For a failed pre-commit send return the unsaved input privately to the caller,
including body-file references. Never log it or claim it queued. If commit
outcome is unknown, reopen and check the allocated subject ID before reporting
failure. If still unknown, return that ID for inspection. A failure saving a
remote result after commit leaves a started attempt for reconciliation. Never
send without durable intent. Keep readable snapshots and direct provider reads
available where possible. Native commands bypass storage completely.

Cap history, log and backup bytes independently. Reserve space on the state
volume for the state WAL, checkpoints and recovery. In M1 provision a 256 MiB
protected reserve file and require free space for the worst bounded write
above it before optional growth. Charge history WAL, temporary files and
in-flight batches against the cap. Serialize optional space reservations.
Stop optional writers first. Only state recovery may release the reserve,
then replenish it before resuming optional growth. Report low space. An
externally filled volume can still exhaust state. Roll back with `STATE_FULL`
and the same input recovery rules. Count dropped history records.

## Files before references · M1

Allocate a unique message ID before publication. Store one immutable file
per message revision. The name includes the ID and revision. The short IDs in the
layout stand for the immutable IDs on disk. The hash checks
integrity only. An attachment has its own file ID, reference and retention.
Two identical messages have two files.

1. Hold a local per-revision publication lock through commit or rollback.
   Stage privately on the same filesystem. Write, verify length and digest,
   sync the file, atomically publish without overwriting a live revision,
   then sync the containing directory. Do this before taking the state lock.
2. Under the [commit protocol](core.md), verify the expected predecessor.
   Racing editors must never replace the winner's file. A loser rechecks
   the committed revision and returns a conflict. An orphan occupying a name
   needs verified cleanup before reuse.
3. Commit live references from revisions, attachments and message sync.
   Pin the exact bytes while a send may still need them. Expiry stops new
   sends. Release pins when no in-flight request needs the files. A new
   edit cannot alter them. History hashes alone do not pin content.
4. The sweep considers only unreferenced files older than the grace period
   (M1 default one hour). Take the same publication lock without waiting.
   Recheck age, staging, backup pins and all live references under that lock.
   Skip on doubt. Delete outside the state transaction while still holding
   the file lock. A writer reusing an existing file takes that lock too.
   A frozen publisher may outlast the grace period. Age alone is insufficient.

Clear a retired reference in state first. Render `body pruned` after retirement.
A missing or corrupt referenced file is a storage fault. Never substitute a
later revision. Events and diagnostics contain no message or attachment bytes.

## Independent schedules · M5, required before release

One sweep lease per project. Read machine settings regardless of the initiating
clone. Use indexed small batches, recheck dependencies and yield between
batches. Catch up after idle time. M1 exercises orphan cleanup, checkpoints
and limits. M5 ships continuous retention.

| Category | Proposed default | Action when due |
|---|---|---|
| Closed message bodies | 30d from final closure | Retire reference. Keep ID, revision and attribution. |
| Open messages | 30d from opening | Close silently and stop unsent mirrors before retiring a body. |
| Open obligations | 30d from opening or source expiry, whichever comes first | Close silently. Keep existing ack evidence. |
| Attachments | 30d from attachment | Retire independently, respecting sync and backup pins. |
| Closed obligations | 30d from closure | Compact to outcome, exact ack or expiry and handoff proof while referenced. |
| Finished sync rows and foreground attempts | 30d from final outcome | Compact together. Keep natural key, destination receipt and contradictory evidence needed for reconciliation. |
| Observations | 30d from import | Keep current versions, origin links and dedupe keys through overlap, replay and reconciliation. |
| Fenced IDs | 30d minimum | Retain while stale processes, tokens or evidence can recur. Never reset generation floors or reuse IDs. |
| Inactive seats | Listener grace, with an `inactive_days` sweep fallback | [Retire idle seats](seats.md#starting-and-retiring-a-role) only after a proven process exit. Keep the route and membership snapshot for resume. |
| Events | 30d or size cap | Prune in batches and expose lost coverage. |
| Redacted JSONL logs | 24h or size cap | Rotate and remove private segments separately. Report missing segments. |

Private hourly `logs/commands-*.jsonl` segments share `log_days` (1) and
`log_bytes` (32 MiB) with poll diagnostics. The writer prunes whole segments.
`aos events status` reports pruning through `log_gap` and counted write losses
through `losses`. A full socket or killed writer can leave uncounted gaps.

Use compact durable keys if an old remote object can recur indefinitely.
Never prune a live dependency, unresolved attempt or minimum proof still
needed to reject a stale token. Piggyback last-seen updates on writes every
quarter of the listener grace period, normally 30 seconds. Clear stale
deaf status immediately on activity. Reads stay reads. Do not infer death
from this clock.

### Silent expiry

Messages and obligations help with work in flight. Pause and resume within
retention. For older work, consult GitHub issues, PRs and repo files such as
`DECISIONS.md`. Do not replay old steering.

Recheck the exact revision, deadlines and closure in one transaction. A
closing ack and expiry have one winner. Close each due item once and record
an `expired` event for [best-effort history](core.md). Expiring a message
closes its remaining obligations and stops future sync. An obligation can
expire on its own. Preserve an earlier read receipt on an unanswered question.
Expiry never lifts an active directive.

Send no notices to owners, supervisors or anyone else. Stop reminders and
exclude expired work from wake and supervision checks. `aos report` may show
a count. Check deadlines on access even if a sweep is late. A read never
writes the closure. The next sweep catches up.

## Minimal backup and restore · M1 rehearsal, M5 shipping

Ship minimal backups in 0.10 to recover from local corruption. Much of a
board can be rebuilt from GitHub. On the machine schedule, the sweep holder
copies SQLite state in one online backup step, checking the lease before
and after the copy. A partial copy could restart on every concurrent
write. Rotate K copies (start with daily and K = 3). Keep the prior
verified generation until the new copy passes integrity, schema, project
and reference checks. Pause file
deletion for the backup via a shared GC guard. Copy the snapshot's referenced
files, identity and config with a checksum inventory. Sync and publish the
generation atomically. A failed copy leaves the last good one available.
Local rotation cannot recover a lost machine.

Restore offline with writers stopped. Validate the bundle in isolation.
Advance the restore epoch, invalidate old workers and waits, and quarantine
pending messages and unresolved foreground attempts. Confirmed and
rejected messages retain their final outcomes. Reconcile against remote
objects and any post-snapshot writes before enabling message sync. Never
replay a foreground action. A backup cannot rule out later sends. Keep
unknown outcomes for inspection. Use a restore epoch in any reused sequence
or display-number namespace.
Keep the old seat-number high-water mark from the stopped store or a separately
preserved allocation record. If unknown, allocate a fresh disjoint range before
reopening. Start a new history coverage interval if necessary. Verify open
work and exact content with history absent. See the [restore gate](model).

### Offline operator procedure

Stop **all** writers, helpers and waits before restoring. Preserve the
entire old project directory, machine identity and registry. Choose a
verified `backups/copy-*` generation. From the primary checkout, stage
a replacement in a fresh sibling directory. Example for project p7 follows.

```sh
projects="$AIRSTACK_AOS_HOME/projects"
.aos/aos project restore "$projects/p7/backups/$generation" "$projects/recovered" --ledger "$projects/p7"
```

If the stopped database is unreadable, omit `--ledger` and leave all
unknown sends quarantined. The command validates machine, project,
database and file checksums. With a readable ledger it also inspects
matching attempts against the selected providers. Ambiguous or missing
proof leaves the item quarantined. Never replay foreground actions.
Keep the old directory under a separate name and move the verified
replacement to `projects/p7` with all processes still stopped. Verify
`aos config`, the board report and open inbox before restarting the fleet.
Use `--inspect` for uncertain foreground requests. Reconcile post-snapshot
changes against GitHub and retain the old ledger. Explicitly close any
remaining reconciled item with `aos --operator inbox resolve ID`.

History event payloads include `execution` for the acting execution.
System work without an execution uses null. The disposable writer checks
SQLite sidecars under its allocation lock. Lock contention can still cause
a counted loss within the existing best-effort budget.
