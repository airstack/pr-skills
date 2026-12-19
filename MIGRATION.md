# Migration

## v0.9.0

- auto: refresh the director and coordinator guidance with the standard update (#390).

- auto: preserve local repository and fleet pins in `config.local.jsonc` (#398).
- auto: map shared `AOS_AUTO_COMPACT` to `compaction.*.autoCompact` when no explicit setting exists (#398).
- manual: review every `retired` entry in the converter's `mapping` before applying the [configuration transition](migrations/v0.9.0/README.md#convert-consumer-configuration) (#398).

- manual: use `observed_tests` for provider results and keep checking the aggregate `state` or `test_state` for coverage. In `pr tests`, a query limited to a non-hosted provider leaves `required_checks_known` null (#389).

- manual: if parsing scoped report text, read `aos_signoff` or switch to the existing JSON `signoff` field (#389).

- manual: to enable scoped reviewer routing, move both configured account keys under `forge.accounts.github`, configure local gh logins and run setup doctor. Restore the previous shape before rollback (#382).

- manual: check public `signatures.tagFields` and footer settings before resuming. Remove new `{LABEL}` formats and board template overrides before rollback. Existing comments stay intact (#360).

- manual: if using `review.requireSignoff`, upgrade all readers and writers before enabling it in shared JSONC. Remove the key before rollback to an older validator (#366).

- manual: back up both layouts before the [paused configuration conversion](migrations/v0.9.0/README.md). Check legacy `AOS_DIR` state before reusing `.aos/`. Update hooks, CI, policy paths, telemetry variables and companion registration. Verify ignored local settings and run `aos config validate` (#362).

- manual: check the archived counts during the [paused upgrade](migrations/v0.9.0/README.md). Preserve the backup and arrange fresh reviews for open PRs. Never delete history to pass the fence (#356).

- manual: inventory unresolved mail, receipts and routing before archiving previous stores. For preview installs, check both `aos-scoped-v1/mail.sqlite3` and `aos-scoped-v1/cache.sqlite3` under the Git common directory. Neither is imported. Replace `aos --operator telemetry events` probes with adapter status. Recreate open work deliberately and check [API 2 coverage](docs/telemetry.md) before relying on unattended monitoring (#345).

- manual: during the pause, back up the Git common directory's `aos/` with all SQLite sidecars, plus `aos-scoped-v1/`. Archive any managed installation before starting scoped traces. Keep rollback stores separate. Check `aos events status` after a scoped call. Update text parsers for the standalone trace footer or use `--json`. Remove `--operator` from local `events session` calls (#345).

- manual: search repository-owned instructions, policies, hooks and scripts for `read-files` and `aos workspace read`. Replace reader calls with `aos read` during the paused upgrade. The installer replaces bundled files (#347).

- manual: check scripts that parse `aos read` text. Sections start with `==> PATH (lines A-B of N)`, lines read `N | text`, and continuation reads `TRUNCATED|next=PATH:N-M` or `TRUNCATED|resume=INDEX:LINE` followed by `unprocessed=FIRST-LAST`. Replace any use of `then=`. Use `--json` for structured blocks (#347).

- manual: refresh the owner and implementer skills with the runtime. Automatic test-broker publication needs no new configuration (#326).

- manual: if you set `AOS_REVIEW_FINDINGS_ONLY`, move read-only reviewer instructions into the repository policy. Use repository permissions for enforcement (#246).

- manual: follow the [paused upgrade](migrations/v0.9.0/README.md) from v0.8.5 (#326).

- manual: keep the local telemetry feed private. Session identifiers can now appear without explicit AOS hints. Refresh the runtime before comparing coverage (#345).

## v0.9.0-rc.30

- auto: refresh the installed skills and launcher. No configuration changes are required (#390).

## v0.9.0-rc.29

- auto: refresh the director skill with the standard update. No repository configuration changes are required (#401).

## v0.9.0-rc.28

- auto: preserve local repository and fleet pins in `config.local.jsonc` (#398).
- auto: map shared `AOS_AUTO_COMPACT` to `compaction.*.autoCompact` when no explicit setting exists (#398).
- manual: review retired settings in the conversion preview and follow the [paused relocation procedure](migrations/v0.9.0/README.md#relocate-the-paused-store) if v0.8.5 state occupies the new installation path (#398).

## v0.9.0-rc.27

- manual: use `observed_tests` for provider results and keep checking the aggregate `state` or `test_state` for coverage. In `pr tests`, a query limited to a non-hosted provider leaves `required_checks_known` null (#389).

- manual: if parsing scoped report text, read `aos_signoff` or switch to the existing JSON `signoff` field (#389).

## v0.9.0-rc.26

- manual: to opt into automatic reviewer routing, move both account keys under `forge.accounts.github` on the default branch. Run setup doctor after fetching it. Revert the layout before rollback (#382).
- manual: check setup doctor for missing trusted policy and resolve any warning before relying on account or signature settings (#380).
- auto: installed roles include the shorter single-PR procedure (#326).

## v0.9.0-rc.25

- manual: review trusted signature settings before publication. Remove new `{LABEL}` formats and template overrides before rollback. Existing comments need no edits (#360).
- auto: use complete local history for oversized review fallback. Fetch missing revisions if prompted (#374).

## v0.9.0-rc.24

- manual: archive earlier candidate files and private data. Rehearse a fresh tagged install on a disposable clone. Port settings to JSONC, update CI and launcher paths, validate configuration and re-register scoped telemetry after moving the installation (#362).
- manual: upgrade every reader and writer before enabling `review.requireSignoff`. Remove the key before rolling back (#366).
- auto: refresh verdict and CI receipts and generate option-safe trace aliases (#365, #370, #372).

## v0.9.0-rc.23

- manual: check the archived counts during the [paused upgrade](migrations/v0.9.0/README.md). Preserve the backup and arrange fresh reviews for open PRs. Never delete history to pass the fence (#356).

- manual: update parsers for numbered `aos read` excerpts and `unprocessed=` selector positions, or switch to `--json`. Review repository instructions for `read-files` and `aos workspace read` and use `aos read` (#347).

## v0.9.0-rc.22

- manual: keep the local telemetry feed private. Session identifiers can now appear without explicit AOS hints. Refresh the runtime before comparing coverage (#345).

## v0.9.0-rc.21

- manual: inventory unresolved mail, receipts and routing before archiving previous stores. For preview installs, check both `aos-scoped-v1/mail.sqlite3` and `aos-scoped-v1/cache.sqlite3` under the Git common directory. Neither is imported. Replace `aos --operator telemetry events` probes with adapter status. Recreate open work deliberately and check [API 2 coverage](docs/telemetry.md) before relying on unattended monitoring (#345).

- manual: during the pause, back up the Git common directory's `aos/` with all SQLite sidecars, plus `aos-scoped-v1/`. Archive any managed installation before starting scoped traces. Keep rollback stores separate. Check `aos events status` after a scoped call. Update text parsers for the standalone trace footer or use `--json`. Remove `--operator` from local `events session` calls (#345).

- manual: search repository-owned instructions, policies, hooks and scripts for `read-files` and `aos workspace read`. Replace reader calls with `aos read` during the paused upgrade. The installer replaces bundled files (#347).

- manual: refresh the owner and implementer skills with the runtime. Automatic test-broker publication needs no new configuration (#326).

- manual: if you set `AOS_REVIEW_FINDINGS_ONLY`, move read-only reviewer instructions into the repository policy. Use repository permissions for enforcement (#246).

- manual: follow the [paused upgrade](migrations/v0.9.0/README.md) from v0.8.5 (#326).

## v0.9.0-rc.20

- manual: refresh the owner skill and its build reference. No configuration changes are needed (#326).

## v0.9.0-rc.19

- manual: refresh the owner skill with the runtime. No configuration changes are needed (#326).

## v0.9.0-rc.18

- manual: refresh the runtime and owner skill together. Count nested activity steps separately from CLI invocations (#326).

## v0.9.0-rc.17

- manual: refresh the runtime and role skills together. No configuration changes are needed (#326).

## v0.9.0-rc.16

- manual: refresh the installed owner and reviewer skills with the runtime. No configuration changes are needed (#326).

## v0.9.0-rc.15

- manual: treat `modelSource=thread` as the configured thread model when interpreting public attribution. Native subagents can use another model (#326).

## v0.9.0-rc.14

- manual: install on a fresh fixture and use `--json` for scripts that read PR command results (#326).

## v0.9.0-rc.13

- manual: install on a fresh fixture and start new sessions with the updated owner and reviewer skills (#326).

## v0.9.0-rc.12

- manual: replace generated-file and landing controls in AOS_GENERATED_* and AOS_MERGE_* with required forge checks or repository enforcement before resuming (#326).
- manual: use a fresh test installation after pausing all work. Retire old waits and reload installed skills before starting new work (#326).
- manual: for automatic test publication, enable `testBroker.enabled` in trusted config.json (#326).
- manual: review public commit fields and any default account in [native settings](docs/native.md) before publishing (#326).

## v0.9.0-rc.11

- manual: watch text now calls fleet-wide counts `fleet_pending`. JSON retains `pending`. Reread the installed role skill after updating (#319).

## v0.9.0-rc.10

- manual: restart the watcher when idle to use batched acknowledgments. Older single-ID acknowledgments remain valid (#319).

## v0.9.0-rc.9

- manual: restart any RC8 background waits after updating. Reread the installed skill. No fleet reset is needed (#319).

## v0.9.0-rc.8

- manual: before updating RC7, pause the fleet and stop old receivers and the watcher. Preserve state. Preview and apply `aos --operator fleet upgrade` after installing. Reread current role skills before resuming (#319).
- manual: check [watch, manual CI and public attribution settings](docs/configuration.md#local-switches). HTML metadata is public by default. Set AOS_TAG_MODEL_FIELDS="" to omit model data from tags (#319).
- manual: review any existing `AOS_SIGNATURE` before publishing PR comments. Use `{RUNTIME}` for T3 or native attribution, or set `AOS_SIGNATURE=""` to hide the footer.

- manual: in existing checkouts run `aos --operator setup check` and follow [Claude skill discovery](skills/pr-protocol/setup/install.md#restore-claude-skill-discovery) if needed. Commit the relative link so linked worktrees inherit it.

- manual: replace direct test-broker-usage.py paths with `.aos-pr-skills/aos --operator events session test-broker-usage -- --runs` in operator jobs.

- manual: for an enrolled RC4 fleet, pause with `aos --operator fleet hold rc5` before updating. Stop receivers and watcher, reconcile open effects and follow [writer upgrade](docs/packaging.md) after installation. Release only your own hold after verification. The security reader profile changes the writer contract.

- manual: preserve edits to removed skills before upgrading. Replace scheduled setup, machine setup and PR report prompts with explicit requests to pr-assistant. Replace pr-security-review with pr-security-reviewer for assigned PR reads. Keep security-lead separate.
- manual: point shared reads to `.agents/skills/pr-protocol/protocol.md` and session reports to its sibling `session-report.md`. Move board and recovery links up from references. Replace direct script invocations with `aos --operator pr report` or `aos --operator events session`. Inspect current protocol with `--operator`.

- manual: after each update the director or user must tell every continuing receiver to read its installed role skill again and run its startup command. Replace old references to `aos-read-protocol.py` and runtime runbooks in consumer instructions. Verify role-specific policy with `aos --operator protocol ROLE`.

- manual: check `AOS_SKILLS_UPSTREAM` before filing reports. Set `AOS_REPORT_PUBLIC_NAME` only if the consumer name may appear in public.

- manual: use the tagged [install guide](skills/pr-protocol/setup/install.md) for a fresh checkout. Use the [0.8.5 transition](docs/transition.md) for an upgrade.
- manual: drain and stop the old fleet, account for every receiver, inventory the complete private backup and resolve unsupported state before switching. Never overwrite a live store.
- manual: review the new protocol pages, model inventory, approval requirements, hook paths, T3 landing placement, gate manifest and repository overrides. Replace old script calls and schedules.
- manual: remove old capture configuration when retiring the old runtime. Configure history and the unified watcher independently. Both default off.
- manual: use the transition tool to install the runtime, launcher and roles together. A fresh init seeds only missing shared defaults.
- manual: after explicit promotion, verify assignments and controls while paused. Recheck every carried PR and collect fresh reviews. Only then authorize resume.

## v0.8.5
- auto: update the installed skills. Existing reservations need no conversion.
- manual: for the first launcher install, run the target tag's updater from a temporary clone (#294, #249).
- manual: if the installed updater stops at `LAUNCHER|missing-or-invalid`, run `.agents/skills/pr-protocol/scripts/aos-skills-update.py run v0.8.5` again. The newly installed updater adds the launcher.
- auto: install and verify `.aos-pr-skills/aos` with the skills and lock. No state conversion is needed.
- manual: commit the executable with the updated skills and lock.
- auto: nothing to do. Capture stays off unless `AOS_CLI_SHADOW` is set. No new configuration keys (#294).
- manual: an owner blocked by a merged PR (#298) runs `bind-pr` for its new PR again after the update.

## v0.8.4
- auto: update the installed skills. Existing seats need no conversion.
- manual: update between review rounds. An open PR whose `Review depth:` line has capitals or extra
  spaces needs one new classification and plan at its current head (#284).
- manual: a repo with `node_modules` should set `AOS_PRIMARY_LINK_CHECK` in pr-skills.env, so the sweep reports
  primary links into a worktree (#291).

## v0.8.3
- auto: update the installed skills. Existing classifications and review plans need no conversion.

## v0.8.2
- auto: update the installed skills. Existing switch prompts work. Keep stderr separate from tag IDs.

## v0.8.1
- auto: update the installed skills. Existing switch prompts keep the plain pause check.

## v0.8.0
- manual: if only humans can start CI, set `AOS_MERGE_CI_START="manual"` in pr-skills.env.
  Remove stray exported `AOS_MERGE_ASIS_CI` overrides (#236, #245).
- manual: for gated security and trusted-code reviews, classify both as security and set
  `AOS_REVIEW_FINDINGS_ONLY="security"` in pr-skills.env (#246).
- manual: add the intent routing block from the install guide to AGENTS.md and remove stale dispatch rules (#237).
- manual: for an active fleet, use docs/fleet-cutover.md from the tagged upstream checkout (#239).
- manual: drain active fleets, pause, preserve handoff and controls, reconcile pending work and
  disable old receivers before upgrading all writers together. Restore fresh seats while paused.
  Verify the director, assignments and merger before explicit resume (#237, #239).
- manual: replace references to pr-status, pr-review-owner and pr-review-subagent with
  pr-assistant, pr-owner and pr-reviewer respectively. Retain review-owner and review-reader
  model policy keys. Preserve historic tags and execution records.
- manual: for clones with `--separate-git-dir`, follow “Separate Git directories” in the install guide
  before using linked worktrees (#202). Ordinary and bare clones need no change.
- auto: capture defaults to off. Existing fleets and shadow outboxes need no migration (#104).
- manual: before opting in, update all writers and follow the activity reference in pr-protocol.
  Stop capture before downgrade. Keep the matching database and fleet state together.

- manual: with shadow telemetry on, after an update or pull, run `aos-skills-update.py adapter` from a separate trusted
  release as described in the install guide. Keep the primary checkout as the working directory.
  On `mode` lines run `adapter --repair`, then `aos_telemetry.py register`. Stop on a refusal (#220).
- auto: new comment footers end with `{AGENT_SHORT}@{MACHINE}`. No state changes. Old
  comments stay as they are (#224).
- manual: if `pr-skills.env` sets `AOS_SIGNATURE` to the old default, delete the line to take the new default.
  Keep a custom template that you want (#224).

## v0.7.2
- auto: update the board write and receiver retirement instructions (#214, #215).
- manual: with shadow telemetry on, after a refusal with `adapter_path_invalid` follow the new `TELEMETRY|detail|`
  line and "Shadow telemetry" in the install guide. No configuration or fleet state changes (#212).

## v0.7.1
- auto: update the installed tests. No configuration or fleet state changes (#208, #209).

## v0.7.0
- manual: update the director switch prompt for `aos-fleet.py paused` and check merge-turn cleanup (#194).
- manual: run `aos_seats.py inventory` and reconcile VERIFY and PENDING before broad wakes (#192).
- manual: include `--pr` on PR assignments and repeat `--issue` for all known linked issues (#189).
- manual: stop writers, update all participating checkouts together and rebrief seats. Check old queues,
  legacy pauses, receivers and open holds. Try one lane first. Old clients ignore protected controls (#189).
- auto: first publication creates private inbox.sqlite3 beside fleet.json. No conversion of old mail (#189).
- manual: back up both together while idle. Before rollback stop writers, preserve history and reconcile
  every restriction into the old workflow. See pr-protocol/references/inbox.md (#189).
- manual: move `AOS_TELEMETRY` from launcher exports into `pr-skills.env` or `pr-skills.local.env` as
  `AOS_TELEMETRY="shadow"` (#197).
- manual: move `AOS_DIR`, `AOS_MACHINE_ALIAS`, `AOS_FLEET_ID` and `AOS_REPOSITORY` from launcher exports into
  `pr-skills.local.env` on the primary machine. `AOS_MACHINE_ALIAS` must equal the fleet's primary alias (#197).
- manual: move `AOS_TELEMETRY_BIN` into `pr-skills.local.env` if `pr-telemetry` is not on `PATH` (#197).
- manual: delete the `AOS_TELEMETRY_CONFIG` and `AOS_TELEMETRY_API` exports (#197).
- manual: after pr-telemetry supports registration, run `pr-telemetry init --repo <root>`, commit
  `pr-telemetry.json`, then run `aos_telemetry.py register` and fix every warning (#197).

## v0.6.0
- manual: from v0.5.x follow the target tag’s migrations/v0.6.0/README.md. Run its installer once from
  a temporary checkout. Keep the existing lock, installed paths and fleet state (#88, #168).
- manual: no fleet migration. Leave telemetry unset for existing behavior. For optional shadow collection,
  follow "Shadow telemetry" in the install guide. Keep the outbox and cache private (#104, #164, #165).
- manual: check exit 0 before dispatch. For `pr-review-subagent`, pass `review-reader` or `security-reader` (#172).

## v0.5.1
- manual: retain the existing seat IDs and cursors. Confirm pending orders with the director before ack (#168).
- manual: use the isolated test runner described in install.md. No fleet schema transition (#168).

## v0.5.0
- manual: finish and commit v0.4.0. Pause writers and follow migrations/v0.5.0/README.md from the temporary upstream tag checkout. Install and verify v0.5.0 before later tags. (#168)
- manual: move top-level compaction entries into roles.<key>.compaction. This replaces the promised automatic 0004-roles-compaction. (#145)
- auto: the reviewed upstream prepare step imports assignments and converts local ownership. (#168)
- manual: check the board header, aliases, active claims and cursors. Run the upstream verify step and check again before resuming. (#168)

## v0.4.0
- manual: a repo that wants the old ruler point sets it in the top-level form, `"compaction": { "ruler": {
  "compactAt": "100k" } }`, not in the role entry: a tree on v0.3.0 or older would take a `ruler` entry with no
  `models` as its whole route (#119).
- manual: a running director's `Director switch` task keeps its old prompt. To get the `last_error` check (#142),
  set its prompt to the new text (`pr-director/references/seats.md`, "The dead-man's switch"), or delete the task so
  the next Resume creates it.
- manual: add the `PostToolBatch` hook entry to `.claude/settings.json` (`install.md`, "Set up the seat hook"), on
  Claude Code 2.1.328 or later (#148).
- manual: if the owner wants it, add the read-batching line to the agent instructions file (`pr-setup` proposes it,
  #148).
- manual: a repo may set `requiredReads` per role in `config.json` (#145, `install.md`, "Set the required reads").
  Do it once every worktree runs v0.4.0 or later: an older checkout takes an entry with no `models` as its route.
- manual: a repo may move its top-level `compaction` into the role entries, with the same care. The next tag ships
  migration `0004-roles-compaction` (`auto:`) for this (#145).
- manual: in `.claude/settings.json`, the `SessionStart` (`compact`) hook entry may call `post-compact` in place of
  `session-compact`, and each entry may pass `--harness claude` (optional: the old form works) (#150).
- manual: end any second director session in a thread by hand (`SEAT|duplicate`, #140). A director with a scheduled
  `Director resume` run in a fresh session: delete that task.
- manual: tell each seat in a worktree on an older tag to merge main (`SKILLS|stale`, #149).
- manual: none for #143. A digest made before this tag may show false unrecorded rows for review reads, and window
  times from a local zone. To compare a window across the update, make its digest again on the new tag.

## v0.3.0
- manual: a repo with no `council` or `security-slice` entry (and no `"*"` entry) that wants the old effort adds
  `"council": { "models": ["@top"], "need": "all", "effort": "high" }` (and the same for `security-slice`) to
  `config.json` (#114).
- manual: none for #121. A pr-report or digest made before this tag may put some seats under the wrong role. To
  compare a window across the update, make its report again on the new tag.
- auto: 0003-compaction-config — when a role skill's `aos-compact-at` or `aos-compact-max` (as the repo had it before
  the update, read from `HEAD`) differs from the shipped value, writes it into `config.json`'s `compaction` section
  once. With no `config.json`, it refuses and names the entries to add. It rewrites `config.json` with 2-space
  indent. If the repo had edited that frontmatter line, the update gives a conflict on it: drop the line, keep the
  rest, then run again (the migration still reads the value from `HEAD`).
- manual: to keep the old compact points, add `"compaction": { "*": { "compactAt": "200k", "compactMax": "300k" } }`
  to `config.json` (#115).
- manual: pick `autoCompact` per role in `config.json`'s `compaction` section (for example on for `coordinator` and
  `implementer`, off for reviewers), then remove `AOS_AUTO_COMPACT` from `pr-skills.env`. It is read for this
  release only (#115).
- manual: if a catalog entry gets a `contextWindow`, run `aos-setup.py check`: a `SETUP|compaction|note|` line names a
  compact point at or above that window (#115).
- manual: optional: add a `security-reader` entry to `config.json` to give security reads their own effort. With
  none, security reads use the `review-reader` entry, as before this tag (#113).
- manual: start each ruling seat under `pr-ruler` (`Use the pr-ruler skill.`, model from `pick ruler`), not
  `pr-coordinator`. Add a `ruler` entry in `roles` and, if wanted, in `compaction` (#119).
- manual: run `lint` only in a worktree on the new tag once `config.json` names a new role key (#113, #119).
- manual: add the repo's own tools for repeated multi-turn tasks under `tools` in `config.json` (`run`, `use`), and
  give each a `--help` (#117).
- manual: a repo brief template or policy doc that repeats a standing rule in every message, or tells seats to
  `export AOS_AGENT` before every command, drops it: the launch brief carries the rule once; a seat in its own T3
  thread records its identity once (#118).
- manual: a repo doc or brief that says to start an agent "with exactly its fields", or "never choose a model", or
  "do not raise the effort", points to pr-protocol `references/models.md`, "The one rule" instead (#125).
- manual: a script that parses `IDENTITY|` lines reads `agent=` as the last field (a new `lane=` field comes before
  it) (#125).
- manual: board-mode coordinators record their lane (`identity set … --lane <x>`) or export `AOS_LANE`, so a kept
  `pick --use` override stays in their lane (#125).
- manual: optional: set `AOS_DIGEST_STANDING_RULE` in `pr-skills.env` to a regex for the repo's standing rule
  paragraph, so the digest shows how often messages repeat it (#120).
- manual: after the update, run a one-day digest and compare it with the repo's own baseline (spec rollout step 3).

## v0.2.0
- bootstrap, from v0.1.x only: the installed v0.1.x tool cannot do this update. Run `aos-skills-update.py bootstrap`
  from a clone of the new tag (pr-protocol `references/install.md`, "Bootstrap from v0.1.x").
- auto: 0001-config-dir — moves the env and lock files to `.aos-pr-skills/config/`, writes `.aos-pr-skills/.gitignore`,
  and pins `AOS_DIR=".aos"` when the repo has the v0.1.x root env or lock file. Each machine copies a gitignored root env file
  at its first seat on the new code (machine part).
- manual, later: remove the old root `.gitignore` lines once `AOS_DIR` points inside `.aos-pr-skills/`.
- auto: 0002-doc-tokens — pins the current doc paths as `AOS_DOC_*` lines.
- manual: with a gitignored env file, 0002 refuses and prints the `AOS_DOC_*` lines. Add them to the env file on
  each machine, or commit the env file. Then run `bootstrap` again.
- manual: a repo wrapper that calls `--tag`, `--base`, `--check`, `--render` or `--unrender` changes to `plan`,
  `run`, `check`, `render` or `unrender`, in the same PR as the update. A wrapper that runs as an
  `AOS_SKILLS_*_CMD` step calls `preview`, `merge` or `check`.
- manual: a script or doc of the repo that names `references/harness.md` names pr-protocol `SKILL.md` or
  `runtime/` instead.
- manual: rewrite `AOS_HEAVY_RECIPES` as full commands, comma-separated (end a single command with a comma). An old
  space-separated list reads as one command and prints one `WARN|heavy|` line.
- manual: set `AOS_PRUNE_WORKTREES_CMD`, and make the prune command print the `PRUNE-WORKTREES|` line. Until then
  `done` and the reap print `PRUNE|done` and `reap: done`.
- manual: `AOS_DONE_PRUNE` and `AOS_MERGE_REAP` now default to `AOS_PRUNE_WORKTREES_CMD` (the reap adds
  `--pr <n>`). Set one empty to turn it off.
- manual: the pr-session-analyze test-run usage section no longer calls `test-broker` from the PATH. It runs
  `AOS_TEST_USAGE_CMD` (unset: no section). A repo that uses test-broker sets the shipped adapter:
  `AOS_TEST_USAGE_CMD=".agents/skills/pr-session-analyze/scripts/test-broker-usage.py --runs"`. Another tool
  prints `schema: "test-broker-usage/2"` and the fields that `pr-session-analyze/scripts/run_usage.py` lists.
  (#93, #110)
- manual: install test-broker v2 (`test-broker-usage/2`) on each machine that runs pr-session-analyze before this
  update. With test-broker v1, the usage section prints `No data: … printed schema …`. (#110)
- manual: move any read model or effort from the pr-seats doc, "Models and effort", into `config.json` with
  `/pr-setup`. Then delete that section. (#91)
- manual: a director's `readers:` state line drops its model and effort parts. It keeps purpose and keep/fresh. (#91)
- manual: for two-vendor security reviews, set `security-slice` to one model per vendor with `need: all`. The
  pr-security doc "Reviewers" section is no longer read: delete it. (#91)
- manual: a repo whose `config.json` has no `council` or `security-slice` entry and no `"*"` gets new built-in
  entries for them. Each machine already set up then shows `SETUP|policy-changed` once: run `/pr-setup-machine`
  again to clear it. (#91)
- manual: a repo script or doc that reads `pr-sweep.sh`, `board.py sweep` or `board.py inbox` output by line
  position skips the new first line, `TIME|<UTC time>`. One that matches lines by kind needs no change. (#103)
- manual, optional: a repo policy doc (for example the doc `AOS_DOC_PR_SEATS` names) that says to export `AOS_AGENT`
  and `AOS_SKILL` on every call stays right for posts and writes. It may add: under T3, a seat in its own thread
  can record them once (`aos_seats.py identity set`) for reads only. (#103)
- manual: run `/pr-setup`. After its policy PR merges, run `/pr-setup-machine` on each machine. Until then the loader
  prints `SETUP|missing-policy`, and `pick` uses the built-in policy. (#90)
