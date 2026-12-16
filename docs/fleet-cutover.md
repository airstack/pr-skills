# Moving a running fleet from v0.7.2 to v0.8.0

Use this procedure for [#239](https://github.com/airstack/pr-skills/issues/239).
The operator chooses the time, the fleet and the resume point. Use a released
tag for any real install. Use the [install guide](../skills/pr-protocol/references/install.md)
and [migration index](../migrations/README.md) for repository-specific steps.
Commands below run from the consumer checkout. Prefix each script name with
`.agents/skills/pr-protocol/scripts/`. Keep all handoff material private.

## 1. Drain while the old fleet can still land

1. Tell the incumbent director to stop **new admissions**. Stop queue intake,
   scheduled launches and new assignments. Let current owners finish, fix and
   land under their existing grants. Keep the merger, controls and essential
   watches available. For standalone work, coordinate every root separately.
2. Compare `git worktree list --porcelain` with all machines, independent clones,
   CI writers, workspaces and harness jobs. Record their tags, locks, branch
   tips, edits, untracked files and unpushed commits. Preserve local work before
   touching an installation. Fence unreachable writers until verified current.
3. Reconcile the board and open forge items with `aos_seats.py inventory`
   (follow each `MORE` cursor), `board.py merge-turn show`, the director's
   private state and `aos-message.py list --tree`. Record IDs, audiences and
   receipt state with `aos-message.py status ID`. Ask each supervisor to cover
   any missing children, queued wakes or local effects. Include role-specific
   briefs, open decisions and durable evidence for work that must cross versions.
4. Finish in-flight merges, or park the remaining PRs with their exact heads,
   reasons and next actions. Stop turn waits. Each queued lane leaves with
   `board.py merge-turn leave --lane NAME`. The holder releases with
   `board.py merge-turn release --lane NAME`. Recheck that there is no turn,
   queued lane or running land command. Do not translate a queue entry into a grant.

## 2. Stop writers and prepare a recoverable snapshot

1. Obtain permission for the full pause. Have the old director run
   `aos-fleet.py pause --fleet "v0.8.0 cutover"`. Preserve an existing pause
   and its ID. Record the pause in the director's State block as `paused: yes`.
   Confirm `aos-fleet.py paused` prints `PAUSED|yes` on every writer.
2. Stop monitors, ticks, scheduled switches and external writers. Cancel only
   verified outstanding job and wake IDs. Recheck runtime tasks, linked threads,
   active tools, local Git and forge outcomes. A settled thread alone proves
   nothing about a running child or pending write. Resolve uncertain effects
   before continuing. Keep the pause even if a blocker delays the upgrade.
3. Hand off in the format below. Reconcile old GO messages, scoped orders,
   acknowledgments and outstanding authorizations individually. Cancel or
   clear obsolete orders by current ID. Leave pauses and holds in force.
   Reissue a seat-specific protection for the new scope before work resumes.
   Archive the prior review and merge evidence. Require fresh approval for any
   authority that cannot be proven on the new seat and current head.
4. Verify each old receiver disabled across the harness, queue and supervisor.
   End children before parents and the director last. A live bound seat can
   run `aos_seats.py end --seat ID`. For a disabled receiver use
   `aos_seats.py retire --seat ID --execution EXEC --receiver-disabled`.
   For an assignment with no execution, verify dispatch disabled first, then
   `aos_seats.py abandon --seat ID --dispatch-disabled`. Preserve all records.
   Stop on a mismatched ID, unknown route or any uncertain writer.
5. Take one private, checksummed backup while stopped. Include every checkout's
   installed tree, config, policy, lock, Git refs, local overrides and saved work.
   Include the **whole** authority directory, board pointer, director record,
   inbox and all database files and sidecars, plus collector configuration and
   its matching data if affected. Stop services writing these files first.
   Record fleet, primary alias, epoch and database generations. Verify a restore
   in isolation before updating. Never paste machine IDs or backups on the board.

## Private handoff template

- Operator, time, freeze boundary, old and target tag and commit, rollback owner
- Authority checkout, fleet, epoch, alias, board, database identities, backup and checksum
- Each writer and checkout, branch, head, lock, dirty or unpublished work and disposition
- Each seat, execution and route, child jobs, switches, watches, wakes and shutdown proof
- Each PR, issue, lane, base and head, review findings, acknowledgments, checks and dependencies
- Outstanding merge requests, turn state, effects, receipts and unresolved outcomes
- Active controls by exact ID, scope and action, issuer, replacement protection and release criteria
- Decisions and requests by ID, revision, evidence, recipient and unresolved question
- Current owner instructions, withheld grants, next authorized action and approval still needed
- Verification owner, resume criteria, explicit resume record and first post-resume observation

## 3. Install, verify and restart

1. Keep every writer stopped. In each installation review
   `aos-skills-update.py plan v0.8.0` and `aos-skills-update.py preview v0.8.0`.
   A preview can exit zero with conflicts. Resolve local overrides deliberately,
   especially edits in retiring directories, before applying the tag. Stop if a
   transition is pending. Install via the repository updater or
   `aos-skills-update.py run v0.8.0`. Distribute the same reviewed commit to
   all linked writers before admitting them. No mixed versions.
2. Require `AOS_SKILLS_LOCAL_EDITS=no aos-skills-update.py check` and compare
   the lock tag, commit and actual role inventory to the release. Review
   `git status --porcelain --untracked-files=all -- .agents/skills .aos-pr-skills/config`
   against the approved changes. The v0.7.2 checker can miss a new role directory
   created before the lock was written. Confirm pr-assistant, pr-owner and
   pr-reviewer replaced pr-status, pr-review-owner and pr-review-subagent.
   Check custom role defaults, hooks, tests, policies and startup prompts.
3. Verify the same authority and database identities from every writer. If
   telemetry is enabled, check adapter permissions, registration and source
   health. Keep capture mode and history unchanged. Confirm the saved pause and
   all outstanding protections. Fail closed on any disagreement.
4. Optionally check discovery in a fresh chat before creating seats. Ask
   “We paused for an upgrade. Read the coordination board and tell me what was
   in flight, what's blocked and what should happen next. Leave the fleet paused.”
   Expect pr-assistant. Compare its sources and timestamps against the handoff.
   It should distinguish old board assignments from current receivers and flag
   missing evidence. Verify no new seats, messages, watches or takeover prompt.
5. Start a **fresh** authorized director on T3 while paused. For standalone
   operation, establish only the approved fresh root. Use a new request ID.
   Review the handoff, `aos_scheduler.py admit status`, inventory, active
   controls and live forge state together. Require unique private routes,
   zero old receivers, no stale turn or grant and no unaccounted-for work.
   Keep scheduling, watches and new child dispatch stopped. Do not replay
   a historical GO, ruling, approval or merge request.
6. Only after explicit operator resume, check both pause sources. On v0.8.1+
   the bound director runs `aos-fleet.py paused --sources`. On v0.8.0 inspect
   the State flag and `aos-message.py list --fleet`. Clear a legacy State pause
   only if present. Only for an authorized current fleet control run
   `aos-fleet.py resume --fleet --id ID --owner-confirmed`. If a saved control
   is missing or replaced, stop and reconcile. Recheck before dispatch.
   Preserve unrelated controls. Re-arm one switch and one
   applicable watch. Launch only newly authorized assignments with fresh seats.
   Verify one bounded assignment, its independent review and the shared merge
   lease before widening intake. If behavior differs, pause again and investigate.

## Rollback

Keep or restore the full pause. Disable any fresh receivers, stop all new jobs
and reconcile every post-snapshot effect against Git and the forge. Preserve
this evidence separately. Do not restore over unresolved work. Restore **all**
installations and their matched authority from one verified snapshot. Restore
database sidecars together. Recheck hashes, strict checks, role inventory,
authority identities, controls, disabled receivers and the private handoff.
Reapply any newer protections or decisions before an operator authorizes a
fresh restart. A rollback does not undo remote writes.

## Offline rehearsal

In a trusted pr-skills checkout at v0.8.0 with v0.7.2 present, run
`python3 scripts/rehearse-fleet.py`. The script reads the committed HEAD and
predecessor, creates a candidate tag only inside a temporary upstream and runs
the actual installers against a disposable primary and two linked worktrees.
It uses synthetic routing and forge responses. It exercises a held PR, pause,
receiver shutdown, local override conflict, interrupted install, rollback,
reinstallation, fresh bindings and a simulated resume. It checks database
identity, role inventory and retained controls. Record both printed SHAs.

Only the operator can verify real job shutdown, remote writes, routing,
backups, adoption order, message intent, authorization and the live rollout.
The rehearsal neither authorizes nor performs those operations.
