# Migration

What each release asks you to do, newest first. Start with the [upgrade index](migrations/README.md).
The 0.8 updater prints these sections. Sections for older releases describe older tools.

## v0.10.48

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.47

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.46

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.45

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.44

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.43

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.42

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.41

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.40

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.39

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.
  The landing guide of the skills has a new section about merge trains. To get it, run `aos setup skills update v0.10.39`.

## v0.10.38

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.37

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.
  To go back to an older release after `aos serve enable`, run `aos serve disable` first.

## v0.10.36

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.35

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.34

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.33

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.32

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.31

- manual: update the command line tool with `aos setup update` on each machine. Then run `aos setup skills update` in the
  repository and commit the changed `pr-protocol` skill.

## v0.10.30

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.29

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.28

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.27

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.26

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.25

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.24

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.23

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.22

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.21

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.20

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.19

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.18

- manual: update the command line tool with `aos setup update` on each machine. `aos seat trace` now needs a current
  `pr-telemetry` on `PATH`.

## v0.10.17

- manual: update the command line tool with `aos setup update` on each machine before you set `traits` or `model_groups`.
- manual, optional: run `aos setup skills update` and mark the parts of your policy files that apply to one setup.

## v0.10.16

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.15

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine. A running
  wait keeps the old version.

## v0.10.14

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.13

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine. A running
  wait keeps the old version. Start each `aos inbox --wait` again after the update.

## v0.10.12

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine. A running
  wait keeps the old version. Start each `aos inbox --wait` again after the update.

## v0.10.11

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.10

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.9

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.8

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.
- manual: questions that old comments opened before the update stay open. End one with
  `aos inbox reply <id> "No answer needed" --local`. This posts nothing on GitHub.

## v0.10.7

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.6

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.5

- manual: update the command line tool with `aos setup update` on each machine. Do this before you update the skills.
- manual: optional. Run `aos setup skills update` and commit the new skill text.

## v0.10.4

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.
- manual: a script that reads the text of `aos config`, `aos seat list` or a board report needs `--verbose` or `--json`.

## v0.10.3

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.

## v0.10.2

- manual: no repository change is required. Update the command line tool with `aos setup update` on each machine.
- manual: update all checkouts of a project together. An older process on the same project still sends the old false notices.

## v0.10.1

- manual: from v0.10.0, no action is required. To update the command line tool without a commit in later releases, move
  the repository to the series pin. Follow [Upgrade](guides/install.md#upgrade).
- manual: update all checkouts of a project together. A v0.10.0 process on the same project still sends the old false
  notices. After a series is selected, never run `aos setup prune` from a v0.10.0 checkout.

## v0.10.0

- manual: do not use `aos skills update` for this release. It stops with `REFUSED` and changes nothing.
- manual: stop the fleet, then follow the [upgrade guide](migrations/v0.10.0/README.md) from v0.8.5. It covers the backup,
  every old setting, the installation and the rollback.
- manual: from a v0.9.0 candidate there is no upgrade. Archive the old files and install 0.10 as new.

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
