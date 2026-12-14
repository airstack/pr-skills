# Seat identity before Batch 2 (v0.5.0)

**Status:** Accepted

**Issues:** #163 (live checks), #166 (duplicate sessions), #167 (upgrade handoff only).
Prepare the identity contract for #123, #164 and #165.

**Tag:** v0.5.0. Accepted in #168. New configuration and the tag change warrant a minor release.

## Release goal

Resume the paused Airship fleet on its existing board. Answer "which seat, lane and execution did this?" from
the assignment record, even for a reader with no PR comment. Resolve the coordinator's instructions once.
Keep enough stable keys for Batch 2 (#123, #164, #165) to attach observations without rewriting fleet state.
Transcript format and metrics await the 24-hour pilot. No telemetry process is required to run the fleet.

## 1. One local authority

Add one shared Python module for fleet state operations. Give shell callers a thin CLI over it. Callers request
operations such as assign, bind, resolve, end execution and update board ownership. Each operation validates its
inputs and performs the whole read, check and write under the authority's lock. Use atomic replacement. Give
retried assignments a caller-supplied request ID. Repeating a request returns the same result. Refuse changed
arguments for the same ID. Keep existing merge-turn semantics and lock order. Put board state access behind
this boundary. Keep GitHub reads and worktree operations outside the lock when they do not need it.

Support only a local filesystem on one host in v0.5.0. Clones of one repository on that host may share
an absolute AOS_DIR. Keep the single-checkout default. Reject remote URI syntax before resolving paths.
Network mounts are unsupported even when they look like local paths. Setup must document this constraint.
The operator verifies the mount type. File locks alone cannot establish it. Read the
ignored pr-skills.local.env in the primary checkout's config directory for machine settings. Process environment
wins, then local settings, then shared defaults. Use the same resolution in Python and shell. Keep process IDs,
hooks, monitor files, temporary packages and caches local. Keep ownership, board cursors, handoffs, seat history
and finished reports in fleet state. A local process check cannot establish liveness on another host.

Persist a schema version, repository identity, fleet ID, primary machine alias and epoch (initially 1).
Generate opaque IDs independent of hostnames. Machine setup registers a stable private machine ID and a unique
public alias. Allow an explicit alias such as devops1. Otherwise generate one. Never fall back to the hostname.
The director may move without moving the primary.

Keep the heartbeat as the first line. Add this second line above the plan. Examples abbreviate IDs.

```html
<!-- aos fleet=f-8c41e7 primary=devops1 epoch=1 schema=1 -->
```

Preserve it on plan edits, heartbeats and rotation. Validate the repository and fleet against trusted local
configuration and state. For an active managed board, refuse conflicting authority, duplicate active boards or
missing identity before a mutation. Bootstrap fresh state explicitly. Import old state only during upgrade (§6). Allow standalone work
when no board exists. A failed board read is not evidence of absence. Never derive a connection target from GitHub.

Later, the same operation can run over SSH at the primary. Transfer or restore increments the epoch and must
disable writes at the old authority. Rotation, skills upgrades and director changes leave the epoch alone.
Defer SSH, remote enrollment, replication, artifact transport and the migration between hosts.

## 2. Assignment and execution contract

A seat is one logical assignment. An execution is one binding of that seat to a runtime. Use a globally unique
opaque execution ID as the seat-session key for #164. A native session ID may be missing or shared. Keep the
following private records. Field names describe the contract. Physical storage may use separate files.

| Record | Required information |
| --- | --- |
| Fleet | Schema, repository, fleet ID, primary alias, epoch, machine registrations |
| Seat | Seat ID, fleet ID, parent seat ID or null, skill, mode, lane or null, work scope, status, timestamps |
| Execution history per seat | Execution ID, machine ID, alias at start, harness, model, effort, installed skills tag, repository and worktree, start and end times, reason for ending |
| Runtime binding per execution | Native session and subagent IDs where available, T3 environment, project and thread IDs when known |

Keep issue and PR references as a set that can grow. A board number describes a routing context that can rotate.
Keep past executions when a role moves machine or changes provider. Record missing evidence as unknown.
A replacement assignment gets a new seat ID. A verified continuation closes the old execution and opens another
on the same seat. Compaction, pagination and repeated loads of one execution do not add executions.
Persist completed records independently of hook cleanup and thread settlement.

Provide a versioned read operation by seat or execution, including parentage and history. Preserve unknown
fields on update. Batch 2 can add separate tables or files keyed by fleet, seat and execution ID. Exercise
that join with a fixture before release. No caller should depend on the private file layout. Keep T3 addresses,
links, native session IDs and paths out of public protocol output.

### Mapping from v0.4.0

Extend the existing `aos_seats.py` CLI. Keep one spelling in scripts, runbooks and tests.

| Existing interface | v0.5.0 behavior |
| --- | --- |
| Session files under `<AOS_DIR>/fleet/seats/` | Keep for local hooks, compaction and duplicate diagnostics. Store assignments separately, keyed by seat ID. |
| `thread-<hash>.json` | Import verified bindings once. Retire the old files. Rebuild any read cache from current executions. |
| `identity` and `identity set` | Remove both. Use `whoami` for lookup and the loader for binding. Retire the old `--as` signature path. |
| `fill_identity` | Replace with canonical seat resolution for unambiguous reads. Require an explicit execution for writes. |
| `AOS_AGENT`, `AOS_SKILL` | Keep both. Use the canonical seat ID and assigned skill. Require the active execution ID in `AOS_EXECUTION` for writes. Validate all three together. |
| Loader `SEAT\|registered`, `kept`, `none`, `preview` | Keep these hook diagnostics and their existing fields. Add a separate `BINDING` line for successful operational loads. A reader can have a binding without a hook record. |

Update all output examples, consumers and tests in the same change. Clearing a cache or hook record must
never delete the assignment or its execution history.

## 3. Loader and dispatch

Keep the requested skill first. Emit it even on failed resolution.
Emit this additional line on each successful operational load, including recovery.

```text
BINDING|seat=s-7f21|execution=e-912a|skill=pr-coordinator|mode=board|lane=platform|parent=s-1000
```

This puts the join keys in the transcript without dumping the registry. Separate assignment, binding and whoami
from rendering instructions. The loader composes binding and rendering for a dispatched seat.

```text
aos_seats.py assign pr-coordinator --parent <director> --lane platform --board 6929 --request <id>
aos-read-protocol.py pr-coordinator --seat <id>
aos_seats.py whoami --seat <id>
```

- Parents assign before dispatch. Include the ID in every launch, down to review and security readers.
  Inherit fleet and lane through the parent. Readers get an execution even if they share a parent's thread.
  A role change within one thread uses a separate assignment. Keep the hook's process record separate.
- A deliberate root start uses --new. Direct entry skills can prompt for missing scope before assignment.
  Keep setup, diagnostics, preview and listing usable without a prior fleet seat. An omitted ID can recover
  only a provably unique binding. A shared thread alone is insufficient. Invalid IDs never self-register.
- Validate skill, fleet, assignment status, dispatch scope and known target binding. Refuse a conflicting
  execution. Where the runtime lacks independent evidence, a valid swapped ID of the same role can evade
  first-bind checks. Keep action-time ownership checks. Bind writes to the explicit seat and execution.
- Resolve coordinator scope once. Fleet sweeps all PRs. Issue mode sweeps its PRs. Board mode registers and
  takes its lane queue. Adoption takes one PR without registration or queue work. Render only applicable setup,
  monitor, merge and reporting instructions. Preserve live directives, ownership and turn checks on wakes.
  A live director receives standalone landing requests. Board discovery alone never assigns a lane.
- Preserve the skill-first CLI for older launches. On ambiguous or missing identity give a recovery command.
  Exit 0 on success, 1 on refusal and 2 on a broken read. No silent fallback to a different mode.

## 4. Public protocol and human text

```html
<!-- @aos action=directive skill=pr-director agent=dir-ee2 lane=platform v=2 -->

Finish the current round.

<!-- @aos-sig -->dir-ee2 pr-director | opus:medium @devops1<!-- @aos-sig-end -->
```

Follow the version rule in pr-protocol/references/tags.md. An absent v means version 1. Write v=2 for
seat IDs. This field versions the action grammar. The board header has its own schema. Keep action first.
Include skill and the canonical agent ID. Preserve head, ids, for and pr where applicable.

- Reserve `lane=` for board addressing. Keep the existing rules for register, directive, lane-report
  and stand-down. Only a directive can target all. A director's own stand-down has no lane.
- On a PR action from a seat with a lane, publish `seat-lane=` from the assignment for human attribution.
  Continue to refuse --lane on PR actions. Parse exact field names, never a substring match on `lane=`.
  No gate or routing decision reads seat-lane. Test that including or omitting it leaves claims, holds,
  merge eligibility and verdicts unchanged.
- On review-release, hold-clear and issue-claim, accept a canonical seat ID or a historical owner key
  (§6) for --for. Reject raw signatures, unknown keys and ambiguous targets. Emit the resolved key in
  `for=` on v2. Never downgrade an unresolved target to an untargeted action. Issue takeover passes the
  same canonical key from claimant lookup through aos-claim-issue.py to the writer.

Keep the release, model, effort and machine out of the action tag. Resolve new director and coordinator
registrations privately by seat. Keep parsing historical thread references without echoing them publicly.

Default AOS_SIGNATURE in pr-skills.env to "{AGENT_ID} {SKILL} | {MODEL}:{EFFORT} @{MACHINE}".
Also allow LANE, HARNESS and VERSION. Empty disables the footer. Resolve MACHINE only to the public alias.
Use literal substitution. Reject unknown fields, newlines and reserved markers. No shell evaluation.
Define absent optional values as "-". The writer owns the footer.

Strip exactly one complete generated footer at the end of a tagged comment before rendering model inputs.
Do this per comment before joining, flattening or truncating text. Share the filter across board, issue and PR
briefs, watch output and other comment readers. Preserve all other text, including quoted markers, malformed
pairs and arbitrary issue bodies. Never hide protocol actions or evidence using a general ignore range.
Legacy comments lose only the exact trailing signature that matches the raw tag. Test Markdown rendering,
empty templates, CRLF, nested examples, missing end markers and a directive after a fake fence.

## 5. Codex and Astra readiness (#163, #166, #167)

Airship plans to resume mostly on Astra via Codex under T3. Treat Codex as the harness and Astra as
a model selected by repository policy. Keep Claude working for the remaining seats. On 2026-12-13 the
checked-in Airship policy requested Claude for most roles. The local Codex CLI (0.177.3) listed hooks as
enabled. This does not establish delivery inside T3 or in another checkout.

### Required even with hooks off

- Fix aos_runtime.py. v0.4.0 recognizes only CLAUDECODE and CLAUDE_CODE_SESSION_ID. On 2026-12-13 the T3 Codex
  shell exposed CODEX_SESSION_ID and CODEX_THREAD_ID with equal values. Record each independently when present.
  Do not assume equality across versions. Keep the T3 thread separate. Test conflicting inherited markers,
  explicit overrides, missing native IDs, CLI without T3, delegated tasks and shared-session readers.
- Use the runtime resolver for loader registration, identity recovery, board watch diagnostics, reports and
  t3-thread.py done. A prior session's report on the same thread cannot satisfy a new execution. Do not run
  Claude transcript accounting on Codex data. Mark absent usage unknown. Use execution ID for disambiguation.
- Render a Codex-aware T3 runbook. T3's compact section currently takes precedence over the Codex section.
  Keep native compaction by default. No automatic /compact sends, Claude-specific thresholds or assumptions
  about retained skill text. Render the correct dispatch, task completion and wait operations for this runtime.
  Reuse a bound seat after compaction. Provide a short recovery read with seat, scope, handoff pointer, next
  step and changed rules. Fall back to required reads if the binding, version or runbook changed. Do not
  reprint the full runbook on every wake. Deduplicate unchanged setup notices per execution (#163).
- During Airship adoption, refresh machine discovery. Check the actual Astra model ID, provider, allowed
  efforts and policy picks on each participating machine. Preview each role including readers, council,
  merger and fallback routes. Check the director's actual runtime separately. Flag any unintended Claude
  use, missing model or substituted effort before launch. Keep exceptions explicit in Airship's policy.
  Never make Astra a global default or infer it from a Codex marker.

### Small opt-in hook adapter

Use the [Codex hook reference](https://developers.openai.com/codex/hooks/) and the installed runtime's events.
Extend the existing hook dispatcher with aos_hook_codex.py. Keep seat ownership and workflow checks in the
loader and action scripts. Reuse the hook version selector. Only act on a verified fleet binding. The adapter
must stay silent for unrelated sessions, missing bindings, unsupported payloads and preview runs.

| Event | Initial behavior |
| --- | --- |
| SessionStart | Recover a known binding if available. Do not assign before the skill loads. |
| PreCompact | Record a local boundary for the bound execution. Never veto native compaction. |
| PostCompact | Mark recovery due once. Give a short handoff pointer if supported, else consume the marker at the next load. |

Use the documented JSON contract per event. Keep hook work local and bounded. No network calls, full
transcript scans, model turns, per-tool hooks or Stop continuations. Do not port Claude's context-size parser.
When hooks are unavailable the same recovery command remains usable from the runbook. Document opt-in setup
and hook trust for the actual host. Merge with existing configuration. Never silently enable hooks globally.

### Acceptance before switching Airship

1. Test with captured or synthetic Codex hook payloads. Include duplicate delivery, missing transcript path,
   unrelated sessions, subagents and stale execution after restart. Claude hook tests must still pass.
2. In a disposable consumer checkout, verify actual T3 event delivery on the intended Codex build in a primary
   checkout and worktree. Check one compaction and resume, no second seat, no automatic continuation, one
   recovery hint and no repeated full load. Record the event coverage. Leave unverified hooks disabled.
3. Repeat with hooks off. Exercise a coordinator, a child and a review reader. Verify parentage, lane, model,
   execution and per-session report checks. Compare bytes of loader output on first load, wake and recovery.
   Count extra tool calls and wakes. Require zero added model turns for hooks. Keep transcript parsing and
   fleet-wide performance tuning with the pilot (#165).

## 6. Incremental migrations in the upstream repository

### One transition per target tag

Keep migrations outside the installed `.agents/skills/` tree. Add the policy to the upstream contributor
instructions. Publish a tagged directory only when an upgrade requires action.

```text
migrations/
  README.md
  v0.5.0/
    README.md
    migrate.py
    verify.py
    tests/
```

The versioned README is the contract. State the input and output schemas, affected installations, pause
requirements and order relative to installing the skills. Separate committed repo changes, per-machine
changes and work done once per fleet. Include an inspection procedure, backup, verification, retry and
recovery steps. Allow a repo to adapt the scripts or meet the same postconditions by hand. Scripts are
optional. When supplied, keep them self-contained, prefer the standard library and test them upstream.
Provide a read-only plan and a safe retry after each write. Do not import code from a moving checkout.

Keep MIGRATION.md as the index. Link to the instructions at each immutable target tag. A later release can
remove a directory and its tests from the development tree once the tagged copy is available. A correction
gets a new tag and an updated index entry. Never move a tag.

### Updater and runtime

- Plan lists the required transitions in numeric release order, with tagged links and the installation
  boundary for each. Retrieve tools in a temporary upstream checkout. Never install them into a consumer.
  The operator reviews and runs each step. The updater never executes downloaded migration code by default.
  Stop before an unmet prerequisite. After installing, surface pending verification before reporting success.
- For example, from v0.5.0 to v0.8.0 apply the v0.6.0 transition, skip v0.7.0 if it has no migration, then
  apply v0.8.0. Verify each result before proceeding. Install only the final skills unless a step requires
  an intermediate install. The v0.8.0 step assumes the preceding work is complete.
- Track the state schema and completed transitions separately from the installed skills lock. Record target
  tag, scope, output schema and completion time after verification. Keep an interrupted step pending with
  its source and target versions. Plan must still show it if the lock already advanced. Recheck actual
  postconditions on retry. A change to the lock alone never completes a migration.
- Check the current state schema before operational reads or writes. Refuse older, newer or incomplete
  state with recovery instructions. A broken read exits 2. Leave diagnostics and upgrade verification
  available. The loader never migrates. A fresh installation initializes current state directly. Missing
  state in an existing installation requires recovery or explicit import, never automatic bootstrap.
- Keep the mutable state schema independent of action versions, the board header schema, the release tag
  and the authority epoch. A schema upgrade alone leaves the epoch unchanged.

### Bridge from v0.4.0

Require v0.4.0 before v0.5.0 and v0.5.0 before later tags for older clients. Document both stops in
the index. Finish pending repo and machine steps on v0.4.0. The v0.5.0 MIGRATION.md entry must explicitly
supersede the promised automatic `0004-roles-compaction` (#145) with a manual or scripted step from the tag.
Retire installed migrations 0001–0003, their discovery module and the loader's machine migration call.

The v0.4.0 updater writes the lock and then invokes the new tree's `aos-skills-migrate.py`. Keep that
entry point for v0.5.0 only as a validation shim. It contains no conversion code. The new updater drops
this invocation. Require a clean, committed starting tree and keep HEAD unchanged until verification.

1. Read the **source** tag with `git show HEAD:<lock-path>` using the configured or historical lock path.
   The working lock already names the target. Cross-check the source against the preparation record.
   Refuse missing evidence, a skipped prerequisite or incomplete preparation. Point to the tagged instructions.
2. If an older client jumped directly to v0.5.0, keep writers paused. Save the failed update diff. Restore
   the previous lock and managed skills tree from HEAD in the index and working tree. Remove only files
   introduced by that update. Verify both paths match HEAD. If the source is uncertain, recover from the
   pre-update backup. Follow the tagged upgrade path to v0.4.0, finish its migrations and commit that
   baseline. Then prepare and retry v0.5.0.
3. The original updater runs the **new tree's** `aos-skills-update.py check` unless AOS_SKILLS_VERIFY_CMD
   overrides it. For prepared state awaiting verification, check validates the installed files and exits 0
   if those checks pass. Read the pending transition record directly and print
   `MIGRATE|pending|v0.5.0|fleet|verify` until the upstream verifier records completion. An override must
   preserve this check and signal. Operational access stays blocked even when the file check succeeds.
4. Test the original v0.4.0 updater, including the pending line before verification and its absence after.
   Exercise an earlier updater jumping to v0.5.0 after the lock moves, refusal, scoped restoration and
   successful retry through v0.4.0. Keep unrelated files intact.

### Historical GitHub actions

Use one `aos_tags.py` reader for Python and shell callers. Isolate composite signature parsing in
`aos_tags_v1.py`. Keep exact legacy aliases in a private ingestion map produced by the migration, separate
from live assignments. Normalize agent and for before returning a canonical action to any consumer.

- Map verified continuations to their seat IDs. Give every other distinct historical owner a stable,
  opaque key in a reserved namespace such as `hist-7f21`. Persist the exact signature-to-key mapping
  and its reverse. Reuse it across retries and checkouts. Include the map in fleet backups.
- For newly encountered history on a reopened PR, extend the map under the state lock before recovery.
  Block recovery on conflicting mappings. Never guess from a short ID or treat a missing lookup as proof
  that the poster never participated.
- Return the same owner key for the v1 claim or hold and the v2 action targeting it. Show the key in
  ownership diagnostics so a coordinator can supply it to --for. A historical key has no execution.
  Reject it for binding, authentication or the writer's agent field. It can only identify a prior owner.

No board, gate, sweep or jq caller branches on version. Keep this decoder while supported history can
contain v1 actions, including reopened PRs. Its lifetime is independent of the migration scripts.

## 7. Upgrade and resume on Airship

Support mixed history and one writer version after cutover. No edits to historical comments. Existing public
thread IDs remain in history. New posts omit them. Version the board and action schemas independently.

1. While paused, inventory live sessions, pending work, monitors, child seats, old worktrees and merge turns.
   Finish or safely stop in-flight writes. Record the last pilot measurement boundary and installed tag.
   Save the old state and board header privately for recovery. Do not reset monitors or cursors as a shortcut.
2. Run a read-only migration plan against the current and previous boards, open PRs and local state. The
   Airship fixture needs #6929 plus #6912 for platform. Include director and lane claims, holds, targeted
   releases, review owners, handoffs, pending directives, merge ownership and acknowledgements.
   Include two v1 claimants and two v1 hold owners on one PR. Continue one under its v2 ID. Its untargeted
   review-release and hold-clear must leave the other owner's claim and hold intact.
3. Read unversioned composite tags as v1. Resolve exact legacy signatures through persisted aliases.
   Reuse unique short IDs when safe. Never merge two identities solely by prefix. Report ambiguous continuity
   for explicit resolution. Preserve unknown historical agents as distinct keys. Normalize both agent and for
   in every comparison, including shell and jq consumers. Resolve aliases before deciding whether a poster
   never claimed or held this PR. Only a genuine nonparticipant gets the existing clear-all behavior for
   the corresponding action without for. Stop on unresolved continuity. Unknown ownership versions exit 2.
4. Follow the upstream v0.5.0 instructions. Before installing, import under lock, convert local ownership
   keys to seat IDs, save the ingestion map and verify staged state. Checkpoint each phase. Install the
   tagged skills while paused. The bridge checks preparation only. Publish the validated header on the
   existing board. Verify the result before marking the transition complete. Retry after interruption
   without duplicating seats or losing pause.
   Compare normalized ownership, pending directives, holds and turns before and after. Re-run plan for no drift.
   Before new writes, rollback can restore the saved state, header and old writers. After new writes, keep
   paused and repair forward. An old reader cannot safely consume all new actions.
5. Cover #166 and the upgrade subset of #167. Write a handoff at a role-safe point. Stop owned watches.
   Pause writes. Before closing the old execution, verify which process receives a normal T3 message on
   the intended thread. The active execution must belong to that receiver. If routing still selects the old
   process, keep its binding paused and block the transfer. Never infer routing from process age. Verify the
   outgoing execution can no longer act before activating the recipient. Test the old receiver after a
   server restart and require an owner alert when routing cannot be verified. Never use a scheduled
   fresh session as a restart. Settlement alone does not prove process exit. Document a verified manual
   restart path. Do not assume T3 configuration changes reload hooks. Check on every wake, including server
   restart. A stale execution cannot rearm or write. An ambiguous duplicate blocks takeover and alerts the
   owner directly with a recovery step. Keep diagnostic IDs private.
6. Verify the installed version, hooks and routing in each participating checkout. Confirm exactly one active
   execution per continuing assignment and one intended monitor per scope. Test a nested dispatch and
   read back its lane by execution ID. Keep paused until the owner resumes. No automatic restart of Airship.

## Delivery and acceptance

Land in order. Keep new writes disabled until readers, migration and the restart procedure are ready.

1. State boundary, machine setup, assignment and execution records. Test concurrent binds, retries,
   independent clones, subagents sharing a session, missing runtime IDs and provider changes.
2. Canonical action reader and upstream migration. Replay a sanitized two-board fixture and mixed PR history. Include
   conflicting short IDs, targeted releases, interrupted import, rotation and state mismatch. Exercise
   untargeted v2 release and hold-clear by a continuing v1 owner and by a true nonparticipant. Check the
   surviving sets in the board, sweep, status and merge readers. Also target a v1-only owner with no seat
   by `for=` on review-release and hold-clear. All other owners must survive. Test issue-claim takeover
   with the historical key, rejection of unknown keys and refusal to bind a historical key.
   Test fresh install, a skipped release,
   a customized manual step, retry after lock advancement, rejection of composite --for and absence of
   migration code in the installed tree. Add migrations/ to Ruff check and format checks locally and in CI. Include its tests in
   the CI pytest paths, .test-broker.json shard arguments and tests/test_test_broker.py coverage.
3. Dispatch, loader, Codex runtime and opt-in adapter, tags and fenced output. Test all four coordinator modes and every dispatch edge.
   Verify no model-facing footer and no private identifiers in newly generated public metadata.
4. Exercise the paused cutover on a disposable fixture and verify duplicate wake handling. Test each behavior
   through real scripts with fakes. Run repository lint and the brokered suite. Document breaking changes,
   interfaces, fixes and migration actions in the release notes. Validate Airship separately before resume.

Keep #163 as live measurement. Defer the full handoff skill (#167), general compaction tuning (#146, #116),
platform port (#153), remaining board reporting work (#141), event delivery (#104), watcher and switch
(#105, #106), commit and landing capture (#164), telemetry integration (#165) and Batch 2 policies (#123).
If the cutover rehearsal fails, keep Airship paused or use a verified v0.4.0 recovery path with owner approval. Do not race the
quota reset with a partial writer upgrade.
