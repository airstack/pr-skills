# Upgrade from 0.8 to 0.10

This is a manual, one-time switch from **v0.8.5** to **v0.10.0**. It is a hard cutover.
You stop the 0.8 fleet, archive its state, install 0.10 and start fresh seats.

- The **v0.9.0-rc.\*** line is abandoned. Never install a 0.9 candidate. There is no 0.9 upgrade path.
- Nothing is imported. 0.10 starts with empty state. GitHub issues, PRs and repository files keep the lasting record.
  The director recreates open assignments after the switch.
- Install only from a published `v0.10.*` tag. You need Linux, Git, Python 3.15 and `gh` signed in to the fleet account and the reviewer account.
- Run every command in the consumer's primary checkout unless a step says otherwise.

| | 0.8 | 0.10 |
|---|---|---|
| Launcher | `.aos-pr-skills/aos` | `.aos/aos` |
| State | `.aos/` (`AOS_DIR=".aos"`) | `~/.airstack/aos/projects/<project id>/` |
| Settings | `.aos-pr-skills/config/pr-skills.env`, `config.json`, `config.local.json` | `.aos/config/project.jsonc`, `runtime.jsonc`, optional `runtime.local.jsonc` |
| Seat identity | Seat hooks in `.claude/settings.json` | `aos seat start <role>` |
| Waiting | Watchers and receivers | `aos inbox --wait` |
| Lanes | `area:<x>` labels | `boards.main.lanes` and `labels` in `project.jsonc` |
| Install | `aos skills update` | `scripts/install.sh` and `aos project init` |
| Merge gates | `AOS_MERGE_*`, `AOS_GENERATED_*`, `AOS_VERIFY_CMD` | None. Use required GitHub checks and repository docs. |

## 1. Stop the fleet

1. Tell each running session to stop new writes and report any action in flight. Let a running merge finish.
   Check every uncertain write on GitHub.
2. Make a private backup directory outside the checkout and pause 0.8. Keep the printed pause ID for rollback.

   ```sh
   backup="$HOME/aos-0.8-backup-$(date -u +%Y%m%dT%H%M%SZ)"
   mkdir -p "$backup"
   .aos-pr-skills/aos fleet pause --fleet "Upgrade to AOS 0.10" | tee "$backup/pause.txt"
   ```

3. Stop every watcher, receiver, background wait and scheduled prompt in **every** checkout and worktree.
   This includes T3 scheduled tasks such as a director switch. The tools cannot prove that they stopped.
4. Record the open work that will continue: open PRs, their owners and open questions.
   `gh pr list --state open` lists the PRs. The 0.8 assignments are in `.aos/fleet.json` under `assignments`.

## 2. Back up and free `.aos/`

0.8 keeps its state in `.aos/`. 0.10 installs its launcher and settings there. Move the old state out of the checkout.

```sh
git rev-parse HEAD > "$backup/commit"
mv .aos "$backup/aos-state"
cp -a .aos-pr-skills "$backup/aos-pr-skills"
cp -a .agents/skills "$backup/skills"
cp -a .claude/settings.json .gitignore t3.json "$backup/"
```

Check each linked worktree for its own `.aos/` directory with
`git worktree list --porcelain | awk '/^worktree /{print $2"/.aos"}' | xargs -r ls -d 2>/dev/null`.
Move any you find into the backup too. Do not edit the backup.

## Inventory 0.8 settings before removal

Set `TAG` to the approved release, for example `v0.10.0`.
Run this from the primary checkout, then repeat for every machine's private settings.

```sh
git clone --branch "$TAG" --single-branch https://github.com/airstack/pr-skills.git ../aos-release
python=$(../aos-release/scripts/python.sh) &&
"$python" ../aos-release/migrations/v0.10.0/inventory.py .aos-pr-skills/config
```

The helper reads `pr-skills.env`, `pr-skills.local.env`, `config.json` and `config.local.json`.
It prints file and key names only. Keep the output local. Exit 0 means every key has a row,
1 flags unmapped keys and 2 means an input could not be read. Resolve each exception before removal.
This does not convert settings. Apply each row yourself. Check the result with `.aos/aos config` in step 7.

### Environment keys

These rows cover the [0.8.3 install reference](https://github.com/airstack/pr-skills/blob/v0.8.3/skills/pr-protocol/references/install.md)
and [0.8.5](https://github.com/airstack/pr-skills/blob/v0.8.5/skills/pr-protocol/references/install.md).

| Old keys | Disposition |
|---|---|
| `AOS_DIR` | Map storage to the private project home. Archive the actual old directory if it differs from `.aos/`. |
| `AOS_MACHINE_ALIAS` | Choose the public alias in step 5. |
| `AOS_FLEET_ID`, `AOS_REPOSITORY` | Choose a permanent project `id` and set `boards.main.repo` and `repo_id`. |
| `AOS_PROJECT` | Move the GitHub Project link to the issue tracker docs. A board is local. |
| `AOS_SKILLS_UPSTREAM`, `AOS_SKILLS_LOCK`, `AOS_SKILLS_LOCAL_EDITS`, `AOS_PR_SKILLS_ENV` | Retire the updater after checking the old lock and any custom config paths. Use tagged installs. |
| `AOS_SKILLS_PREVIEW_CMD`, `AOS_SKILLS_UPDATE_CMD`, `AOS_SKILLS_VERIFY_CMD`, `AOS_SKILL_NAME_CHECK`, `AOS_SKILL_NAME_ALLOW` | Move custom release checks into repo CI. The installer has no updater hooks. |
| `AOS_DOC_AGENTS`, `AOS_DOC_DEVELOPMENT`, `AOS_DOC_TESTING`, `AOS_DOC_ISSUE_TRACKER`, `AOS_DOC_DOMAIN` | Link these pages from `AGENTS.md`. Relocate pages under the old installation. |
| `AOS_DOC_PR_IMPROVE`, `AOS_DOC_PR_ISSUES`, `AOS_DOC_PR_MERGE`, `AOS_DOC_PR_REVIEW`, `AOS_DOC_PR_SEATS`, `AOS_DOC_PR_SECURITY` | Move policy to `docs/agents/` and link from `AGENTS.md`. |
| `AOS_DOC_WORKTREES`, `AOS_DOC_TREES`, `AOS_DOC_REVIEW_FOCUS`, `AOS_DOC_VERSIONS`, `AOS_DOC_DOCS_ONLY_PRS` | Link each section directly from repo instructions. Token rendering is retired. |
| `AOS_BASE_BRANCH`, `AOS_SIGNATURE` | Document the PR base (`pr create --base`) and any required footer in repo policy. |
| `AOS_REVIEW_FINDINGS_ONLY` | Preserve the review classes and no-edit rule in review docs and reader briefs. |
| `AOS_CI_CHECKS_DEFAULT`, `AOS_VERIFY_CMD`, `AOS_GATE_RUNNER`, `AOS_SUITE_STEP_PREFIX` | Move suite selection and verification to required checks and testing docs. |
| `AOS_GENERATED_PATHS`, `AOS_GENERATED_EXCEPT`, `AOS_GENERATED_INPUTS`, `AOS_GENERATED_MATCH`, `AOS_GENERATED_CI` | Move generator inputs, exceptions and freshness checks to CI. |
| `AOS_MERGE_CI_START`, `AOS_MERGE_ASIS_CI`, `AOS_MERGE_RISK_PATHS`, `AOS_MERGE_NOCI_PATHS` | Record who starts CI and permitted exceptions in merge docs. Configure GitHub protection. |
| `AOS_PRIORITIES`, `AOS_KINDS`, `AOS_PARKED`, `AOS_UNSCHEDULED`, `AOS_NOT_AREA` | Move label and scheduling rules into issue docs. Map only actual lane labels in `project.jsonc`. |
| `AOS_WORKTREE_ROOT`, `AOS_WORKTREE_HOOK`, `AOS_PRIMARY`, `AOS_WORKTREE` | Set worktree locations and preparation in the harness. Document hook inputs in repo setup. |
| `AOS_PRIMARY_LINK_CHECK` | Keep the optional primary checkout health check described below. |
| `AOS_WORKTREES_WARN_DIR`, `AOS_WORKTREES_WARN_GIB` | Move disk alerts to machine monitoring. |
| `AOS_PRUNE_WORKTREES_CMD`, `AOS_DONE_PRUNE`, `AOS_MERGE_REAP` | Document safe cleanup in the repo. Landing no longer runs prune hooks. |
| `AOS_SETTLE_GUARD`, `AOS_DONE_SETTLE`, `AOS_DONE_PREFIX`, `AOS_THREAD_TITLES` | Move thread linking, settlement and naming into the harness runbook. |
| `AOS_REPORTS_DIR`, `AOS_PRUNE_DAYS`, `AOS_SESSION_REPORTS` | Archive old reports. Retire workspace pruning and report gates. Configure machine retention separately. |
| `AOS_HEAVY_RECIPES`, `AOS_TEST_USAGE_CMD`, `AOS_EXPECT_CACHE_TTL`, `AOS_DIGEST_STANDING_RULE` | Preserve recipes and diagnostic expectations in testing docs. Cost analytics are deferred. |
| `AOS_TELEMETRY`, `AOS_TELEMETRY_BIN` | Retire shadow collection. Local events replace the log. The telemetry feed is deferred. |
| `AOS_AUTO_COMPACT`, `AOS_COMPACT_GUARD`, `AOS_SEAT_HOOK_LOCAL` | Retire seat hooks. Configure compaction in the harness. |
| `AOS_AGENT`, `AOS_LANE`, `AOS_RUNTIME`, `AOS_SUBAGENT_ID`, `AOS_SKILL` | Retire old session overrides. Use seat start and the assignment brief. |
| `AOS_APPROVAL_UNTIL`, `AOS_MACHINE_STALE_DAYS`, `AOS_QUOTA_RETRY` | Retire picker timers. Check current capabilities on dispatch. |

If a primary link check exists, keep its command in the repository's checkout health check.
Run it in the primary checkout with `AOS_PRIMARY` set to its absolute path before removing a worktree.
Check ignored dependencies even when Git is clean. Exit 0 means clear. On exit 1 report the count
from line one and repair advice from line two. On other errors report that the check failed.
Repair and recheck before cleanup. Skip this step if the repo has no check.

For example, if the old command now lives in `scripts/check-primary-links`, run this from the primary checkout.
Keep its diagnostics visible.

```sh
AOS_PRIMARY="$PWD" scripts/check-primary-links
```

### JSON keys

The [policy](https://github.com/airstack/pr-skills/blob/v0.8.3/skills/pr-setup/SKILL.md)
and [machine settings](https://github.com/airstack/pr-skills/blob/v0.8.3/skills/pr-setup-machine/SKILL.md)
use these paths. Each `<id>` matches one object key. Array items use their parent's path.

| Old keys | Disposition |
|---|---|
| `schema`, `discoveredAt`, `roleHashes`, `roleHashes.<id>`, `skills` | Retire discovery stamps. Start with new settings. |
| `allowProxy`, `roles.<id>.via`, `roles.<id>.differFrom` | Record allowed providers, billing preferences and independence in repo policy. |
| `roles`, `roles.*` | Expand the old wildcard into explicit runtime roles. |
| `roles.director`, `roles.coordinator`, `roles.designer`, `roles.implementer`, `roles.ruler` | Keep these role names in `runtime.jsonc`. |
| `roles.review-owner`, `roles.work-on-issue`, `roles.merger` | Brief an owner with the appropriate endpoint. The separate merger is retired. |
| `roles.review-reader`, `roles.reader`, `roles.council` | Brief independent reviewers. Preserve council size and coverage in design policy. |
| `roles.security-lead`, `roles.security-reader`, `roles.security-slice` | Brief a security-reviewer per required read. Give coordination to the owner. |
| `roles.<id>.models`, `roles.<id>.effort` | Map to the new role's `models` and `effort`. Replace tier selectors with explicit model IDs. |
| `roles.<id>.need` | Preserve first versus all in the brief or repository instructions (step 6). |
| `roles.<id>.requiredReads` | Link required documents in `AGENTS.md` and the role brief. |
| `compaction`, `compaction.<id>`, `compaction.<id>.compactAt`, `compaction.<id>.compactMax`, `compaction.<id>.autoCompact` | Move defaults and per-role limits to harness settings. |
| `roles.<id>.compaction`, `roles.<id>.compaction.compactAt`, `roles.<id>.compaction.compactMax`, `roles.<id>.compaction.autoCompact` | Apply role overrides there too. Seat hooks are retired. |
| `tools`, `tools.<id>`, `tools.<id>.run`, `tools.<id>.use` | Document repo commands and purposes in `AGENTS.md`. |
| `nudges`, `nudges.read-batch`, `nudges.read-batch.off`, `nudges.read-batch.after`, `nudges.read-batch.gapMinutes`, `nudges.read-batch.text`, `nudges.read-batch.reads`, `nudges.read-batch.reads.kinds`, `nudges.read-batch.reads.shell` | Retire hook reminders. Keep batching advice in repo docs. |
| `catalog`, `catalog.<id>`, `catalog.<id>.vendor`, `catalog.<id>.tier`, `catalog.<id>.aliases`, `catalog.<id>.contextWindow` | Retire the picker catalog. Confirm capabilities with the harness. |
| `instances`, `instances.<id>`, `instances.<id>.driver`, `instances.<id>.tag`, `instances.<id>.enabled`, `instances.<id>.models` | Recheck enabled provider routes in the harness. |
| `options`, `options.<id>`, `options.<id>.<id>` | Move supported role options to runtime settings. Use local overrides for machine differences. |
| `harnessModels`, `harnessModels.<id>`, `harnessModels.<id>.model`, `harnessModels.<id>.slug`, `harnessModels.<id>.efforts` | Retire cached availability. Verify exact IDs and efforts before launch. |
| `instances.<id>.unusable`, `instances.<id>.unusable.<id>`, `instances.<id>.unusable.<id>.class`, `instances.<id>.unusable.<id>.reason`, `instances.<id>.unusable.<id>.at`, `instances.<id>.unusable.<id>.until` | Retire cached route failures. Recheck availability. |
| `harnessModels.<id>.unusable`, `harnessModels.<id>.unusable.class`, `harnessModels.<id>.unusable.reason`, `harnessModels.<id>.unusable.at`, `harnessModels.<id>.unusable.until` | Retire cached harness failures too. |
| `approvals`, `approvals.role`, `approvals.roleHash`, `approvals.wanted`, `approvals.use`, `approvals.quote`, `approvals.at`, `approvals.until` | Archive old substitutions privately. Reconfirm current exceptions with the requester. |
| `seatHook`, `seatHook.run` | Retire the hook selector. Start seats explicitly. |

## 3. Remove 0.8

Work on a branch, for example `chore/aos-0.10`.

1. Inventory the skills, including local additions. Compare them with the 0.8 lock's `file` records.
   Use the configured lock if its location differs. Stop if the lock is missing or incomplete.
   The comparison prints only files that will stay. Review `$backup/installed-files` for local edits before removal.

   ```sh
   sed -n 's|^file [0-9a-f][0-9a-f]* \(\.agents/skills/pr-[^/]*/.*\)$|\1|p' .aos-pr-skills/config/pr-skills.lock > "$backup/installed-files"
   find .agents/skills -type f | sort > "$backup/all-files" && sort "$backup/installed-files" | comm -23 "$backup/all-files" -
   ```

   Remove only the reviewed, tracked files and the old installation. Move any policy pages you need
   out of `.aos-pr-skills/policy/` first.

   ```sh
   test -s "$backup/installed-files" &&
     git --literal-pathspecs rm -q --pathspec-from-file="$backup/installed-files" &&
     git rm -r -q .aos-pr-skills
   ```

   This also removes `pr-report`, `pr-session-report`, `pr-setup`, `pr-setup-machine` and `pr-security-review`.
   0.10 has no such skills.
2. Remove each hook entry that calls `aos-seat-hook.py` from `.claude/settings.json` and any Codex project hooks.
   Keep unrelated hooks. Check user-level settings too.
3. Find the remaining callers and update them to `.aos/aos` commands or remove them:

   ```sh
   git grep -n -e '.aos-pr-skills' -e 'agents/skills/pr-' -e 'AOS_DIR' -e 'aos watch' -e 'aos message'
   ```

   Check `AGENTS.md`, `CLAUDE.md`, `docs/agents/`, `justfile`, `scripts/` and `t3.json`.
4. Move the 0.8 merge rules that must still hold (`AOS_MERGE_*`, `AOS_GENERATED_*`, `AOS_VERIFY_CMD`,
   `AOS_CI_CHECKS_DEFAULT`) into required GitHub checks or `docs/agents/pr-merge.md`. 0.10 enforces none of them.
   Make the generator consistency check required on the current integrated tree. Require branches to be
   up to date before merging and rerun checks after any base change, even when the head stays fixed.
   If that rule is unavailable, document a scratch merge and generator check as advisory.
   The `AOS_DOC_*` pages stay where they are. Link the ones agents need from `AGENTS.md`.
5. In `.gitignore`, replace the `.aos/` line with:

   ```gitignore
   /.aos/*
   !/.aos/config/
   /.aos/config/runtime.local.jsonc
   ```

   The local `.aos/aos` launcher stays out of Git. Linked worktrees use the primary checkout's launcher.

## 4. Install

Use the release checkout and tag selected during inventory.

```sh
../aos-release/scripts/install.sh "$PWD" "$TAG"
.aos/aos --version
```

The installer checks `python3.15`, then `python3` for version 3.15. Set `AOS_PYTHON` to an absolute path to override the search. It precompiles the runtime once under `~/.airstack/aos/cli/0.10.0/`.
The machine launcher records the interpreter path. The local `.aos/aos` reads
the exact version from `.aos/config/project.jsonc`. Keep this pin when adding settings.
Bootstrap records this checkout in `checkout-pins.json` before registration.
The shared `projects.json` keeps its project ID to display name mapping.
Commit the tagged skills and their version and file hashes in `.agents/skills/.aos-skills`.
Resolve any local file conflicts before retrying.
If the checkout already links `.claude/skills` to `../.agents/skills`. Keep that link.
`seat start` prints the skills in `.agents/skills/` of the primary checkout.

## 5. Choose the machine alias

The alias names this machine in every public marker. Choose it yourself. Never use the hostname.
It uses letters, digits, `_` and `-`, at most 64 characters. 0.8 called this machine `studio`.
Reuse that name only if you want it public. AOS generates the machine ID once. A later alias change keeps the ID.

## 6. Write the settings

Get the values for the example:

```sh
gh api repos/acme/app --jq .id       # repo_id
gh api user --jq .login                     # project account
gh label list --search 'area:' --limit 100 --json name --jq '.[].name'
```

**Relabel lanes.** A lane name uses letters, digits, `_` and `-` only. Drop the `area:` prefix,
for example `area:deploy` becomes lane `deploy`. List only lanes that will have a coordinator.
Issues keep their labels. The `labels` map links each `area:` label to its lane.

`.aos/config/project.jsonc`:

```jsonc
{
  // Permanent. Names the private store under ~/.airstack/aos/projects/.
  "id": "acme",
  "aos": "0.10.0",
  "board": "main",
  "boards": {
    "main": {
      "repo": "acme/app",
      "repo_id": 123456789,            // from gh api repos/acme/app
      "lanes": ["deploy", "auth"]
    }
  },
  "labels": { "area:deploy": "lane:deploy", "area:auth": "lane:auth" },
  "routing": { "board": "director", "lane": "coordinator", "assignment": "owner" },
  "visibility": { "pr": "public", "issue": "public", "board": "local", "lane": "local" },
  "review": { "required": 1, "independent": true },   // advice only
  "adapters": { "forge": "github" },   // the tracker defaults to github-issues
  "account": "fleet-login",            // the login for fleet posts and PRs
  "bots": []                           // automation logins whose comments are news only
}
```

`.aos/config/runtime.jsonc`, from the consumer's 0.8 role models:

```jsonc
{
  "roles": {
    "director":          { "models": ["claude-opus-5-5"], "effort": "low" },
    "coordinator":       { "models": ["claude-opus-5-5"], "effort": "low" },
    "owner":             { "models": ["claude-opus-5-5"], "effort": "low" },
    "implementer":       { "models": ["claude-opus-5-5"], "effort": "medium" },
    "reviewer":          { "models": ["claude-opus-5-5", "gpt-6.3-astra"], "effort": "medium",
                           "account": "reviewer-login" },
    "security-reviewer": { "models": ["claude-opus-5-5", "claude-fable-5-2"], "effort": "high",
                           "account": "reviewer-login" },
    "designer":          { "models": ["gpt-6.3-astra", "claude-opus-5-5"], "effort": "medium" },
    "ruler":             { "models": ["claude-opus-5-5"], "effort": "medium" }
  }
}
```

- Keep the old `need` rule in the brief or repo policy. With `first`, select the first available alternative.
  With `all`, launch a separate independent reader for each required model or provider.
  Check advertised capabilities, including effort and options. Report gaps before substituting.
  The example lists alternatives. `aos config` does not verify availability or enforce coverage.
- The reviewer `account` lets GitHub accept approvals of PRs that the fleet account opened.
  Sign in to both accounts with `gh` on this machine. Without a reviewer account, use
  `aos pr review <n> --head <sha> --approve-comment --body "<evidence>"` for a labeled comment sign-off.
  Only native approvals count toward the configured review total.
- A role may also set `options` for its provider. Wait settings per role, in seconds: `timeout` (default 600),
  `batch_window`, `min_timeout`, `max_timeout`, `min_batch`, `max_batch`.
- A temporary local change goes in `.aos/config/runtime.local.jsonc`, for example
  `{"roles":{"coordinator":{"models":["claude-sonnet-5-5"]}}}`. It replaces only that key.
- Retention and backups are machine settings in `~/.airstack/aos/projects/acme/config.jsonc`.
  The defaults keep 30 days of mail and three daily backups.

## 7. Register the project

```sh
.aos/aos project init --name Acme --alias studio
.aos/aos config
```

Use your alias in place of `studio`. Check the project ID, the alias and the source of each value.
Run `.aos/aos config` in one linked worktree too. It must show the primary checkout's values.

## 8. Commit

Commit `.aos/config/project.jsonc`, `.aos/config/runtime.jsonc`, the installed skill files, `.gitignore`,
the hook changes and the removals. Merge the branch into `main` by PR. Keep the primary checkout on that commit.

## 9. Start the first seat

Use fresh schema 13 state. Keep databases from earlier candidates in their original
home. For a separate Git directory, register the primary checkout before
using a linked worktree. Use role names such as `reviewer` in briefs.
Only independent children use `--return-to`. AOS completes assignments when
their PRs and issues close. Use `aos board complete <id>` for work that ends
earlier. AOS retires idle seats after the harness process exits.
A paused assignment start prints the control and leaves the work pending.

1. End every 0.8 session. They carry 0.8 skills in context.
2. Start the director in a fresh T3 thread. Brief it to use `pr-director` and to run `.aos/aos seat start director` first.
3. The director recreates assignments for the open work from step 1: `aos board assign pr:<n> --role owner`
   for owners and `aos board assign lane:<x> --role coordinator` for lanes. Then it starts fresh sessions.

## 10. Verify

```sh
.aos/aos report board:main
.aos/aos seat list
```

The report should show the lanes, the director's seat with a waiter, and `Unsynced backlog 0 messages · 0 stuck`.
`.aos/aos events status` shows that history is recording.

## Upgrade within 0.10

For a compatible release, check the migration notes and back up state.
Run `.aos/aos setup update "$TAG"` to install the release and change the pin.
Run `.aos/aos setup skills update` to refresh owned skills. Save conflicting
edits elsewhere before retrying. Commit the pin, manifest and skills together.
After pulling that commit on another machine, run `.aos/aos setup update "$TAG"`
to refresh its local launcher. Keep the previous version for rollback.

## Rollback

For a compatible 0.10 upgrade, revert the pin and skills commit with
`git revert <upgrade-commit>`. Run `.aos/aos setup update <restored-pin>` and
check `.aos/aos --version`. A Git revert leaves machine state intact.

### Return to 0.8 after the initial cutover

**Before any 0.10 write** (no `seat start`, message or assignment yet):

1. Stop any 0.10 session.
2. Move the local launcher out of the checkout with `mv .aos/aos "$backup/launcher-0.10"`.
3. Save the 0.10 settings outside the checkout. Revert the upgrade commit, or restore the files from the commit in `$backup/commit`.
   This restores `.aos-pr-skills/`, the 0.8 skills, the hooks and `.gitignore`.
4. Restore the state into an absent directory. If any command fails, stop before resuming.
   Inspect unexpected files left by 0.10 and move them aside. Never copy into an existing `.aos/`.

   ```sh
   test ! -L .aos &&
     rm -rf .aos/config &&
     { test ! -e .aos || rmdir .aos; } &&
     cp -a "$backup/aos-state" .aos &&
     test -f .aos/fleet.json &&
     test ! -e .aos/aos-state
   ```

   Restore each linked worktree's own saved state to its original location.
5. Remove the `acme` key from `~/.airstack/aos/projects.json`. Move `~/.airstack/aos/projects/acme` aside.
6. Resume 0.8 with the pause ID from `$backup/pause.txt`:
   `.aos-pr-skills/aos fleet resume --fleet --id <id> --owner-confirmed`.

**After a 0.10 write**, stop again first. Keep the 0.10 store, settings and logs. Compare 0.10 actions with GitHub:
comments, reviews, merges and issue changes. 0.8 has no record of them. Give the director that list,
then follow the steps above. Never replay a 0.10 action from 0.8.

## Document roots and aliases

Installation seeds `docs` and `docAliases` independently when each key is absent
from `project.jsonc`. Check `aos read --dirs` and fill any gaps in `pr` and `docs`.
Keep existing custom mappings. Replace starter targets only for repo-owned guidance.
Preserve the path and heading, for example `"worktrees": "docs/DEVELOPMENT.md#Worktrees"`.
If a 0.8.5 key was unset, keep its starter mapping.

| 0.8.5 setting | Alias in `docAliases` |
|---|---|
| `AOS_DOC_TESTING` | `testing` |
| `AOS_DOC_WORKTREES`, `AOS_DOC_TREES` | `worktrees` |
| `AOS_DOC_DEVELOPMENT` | `development` |
| `AOS_DOC_VERSIONS` | `versions` |
| `AOS_DOC_REVIEW_FOCUS`, `AOS_DOC_PR_REVIEW` | `review` |
| `AOS_DOC_PR_SECURITY` | `security` |
| `AOS_DOC_PR_MERGE` | `landing` |
| `AOS_DOC_ISSUE_TRACKER`, `AOS_DOC_PR_ISSUES` | `issues` |

Use a custom alias for other repo files. Verify with `aos read --aliases` and
read each changed target, for example `aos read @worktrees`.
