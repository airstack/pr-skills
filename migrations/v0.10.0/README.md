# Upgrade from 0.8 to 0.10

This guide moves a repository from **v0.8.5** to **v0.10.0**. You do it once, by hand. You stop the 0.8 fleet,
archive its state, install 0.10 and start fresh sessions.

> **The 0.8 updater cannot do this upgrade.** `aos skills update run v0.10.0` prints
> `TRANSITION|required|v0.10.0|…` and `REFUSED|prepare outstanding transitions before installation`.
> It changes no files. Follow this guide instead. A 0.8 installation keeps working until you start.

- The rehearsed baseline is **v0.8.5**. From an earlier version, first update to v0.8.5 with its
  [upgrade index](https://github.com/airstack/pr-skills/blob/v0.8.5/migrations/README.md).
- The **v0.9.0-rc.\*** candidates are abandoned. Never install one. They have no upgrade path.
- **Nothing is imported.** 0.10 starts with empty state. GitHub issues, PRs and repository files keep the lasting
  record. You assign the open work again after the switch.
- Install only from a published `v0.10.*` tag. You need Linux, Git, Python 3.15 and `gh`, signed in to each GitHub
  account that the fleet uses.
- Run every command in the primary checkout, in one shell, unless a step says otherwise.
- The examples use the project ID `acme`, the repository `example/app` and the machine alias `studio`. Use your own values.

| | 0.8 | 0.10 |
|---|---|---|
| Launcher | `.aos-pr-skills/aos` | `.aos/aos` |
| State | `AOS_DIR`, by default `.aos-pr-skills/state/` | `~/.airstack/aos/projects/<project id>/` |
| Settings | `.aos-pr-skills/config/pr-skills.env`, `config.json`, `config.local.json` | `.aos/config/project.jsonc`, `runtime.jsonc`, optional `runtime.local.jsonc` |
| Seat identity | Seat hooks in `.claude/settings.json` | `aos seat start <role>` |
| Waiting | Watchers and receivers | `aos inbox --wait` |
| Lanes | `area:<x>` labels | `boards.main.lanes` and `labels` in `project.jsonc` |
| Install | `aos skills update` | `scripts/install.sh` and `aos project init` |
| Merge gates | `AOS_MERGE_*`, `AOS_GENERATED_*`, `AOS_VERIFY_CMD` | None. Use required GitHub checks and repository docs. |

## 1. Stop the fleet

1. Tell each running session to stop new writes and report any action in flight. Let a running merge finish.
   Check every uncertain write on GitHub.
2. Get the 0.10 release and make a private backup directory. Both are outside the checkout. Set `TAG` to the
   approved release.

   ```sh
   TAG=v0.10.0
   git clone --branch "$TAG" --single-branch https://github.com/airstack/pr-skills.git ../aos-release
   python=$(../aos-release/scripts/python.sh)
   cutover() { "$python" -B ../aos-release/migrations/v0.10.0/cutover.py "$@"; }
   backup="$HOME/aos-0.8-backup-$(date -u +%Y%m%dT%H%M%SZ)"
   mkdir -m 700 "$backup" && echo "$backup"
   ```

   `cutover` is a helper for this guide. It copies and moves files and never deletes one. It checks
   first, and `STOP` from a check means that nothing changed. Do not continue after `STOP`. In a new shell, set `python`, `cutover` and `backup` again.
3. Pause 0.8. Only the running 0.8 director can do this, because the command needs a bound seat. Ask it to run:

   ```text
   .aos-pr-skills/aos fleet pause --fleet "Upgrade to AOS 0.10"
   ```

   It prints `SENT|<id>`. Write this pause ID down. You need it for a rollback. From another shell
   the command prints `REFUSED|export AOS_AGENT AOS_SKILL AOS_EXECUTION`. Without a running director, skip the pause
   and continue. Check the result with `.aos-pr-skills/aos fleet paused`.
4. Stop every watcher, receiver, background wait and scheduled prompt in **every** checkout and worktree.
   This includes scheduled tasks in the harness. The tools cannot prove that they stopped.
5. Record the open work that will continue: open PRs, their owners and open questions.
   `gh pr list --state open` lists the PRs. The 0.8 assignments are in `fleet.json` under `assignments`, in the
   old state directory.

## 2. Back up the old installation

1. Use the shell environment of the old fleet. If you exported `AOS_DIR` or `AOS_PR_SKILLS_ENV` for it, export them here too.
2. Name the repository of the fleet and make the backup. If this repository never started a fleet, use `--no-fleet`
   in place of `--repository`.

   ```sh
   cutover backup "$backup" --repository example/app
   ```

   - It asks the installed 0.8 helper for the state directory. It stops if that directory holds another fleet or none.
   - It stops if an 0.8 file is a symbolic link. The backup would miss the real content.
   - It copies the old installation, the skills, the lock and the settings files. It then moves the state into the backup.
   - It also copies the Claude Code and Codex settings of this repository and of your user account, because step 3
     edits hooks there. Add `--file <path>` for each other file you will edit.
   - Continue only after `Backup complete`. If it stops, 0.8 is unchanged. Correct the cause and use a new backup directory.

   Check the printed `State` and `Settings` paths.
3. If you paused 0.8, write the pause ID into `$backup/pause.txt`.
4. Check that `.aos` is free. 0.10 puts its launcher and settings there. This must print nothing:

   ```sh
   ls -d .aos 2>/dev/null
   ```

   If it prints `.aos`, look at the files and move them into the backup.
5. Look for old state in linked worktrees. Move any directory you find into the backup and note where it was.

   ```sh
   git worktree list --porcelain | sed -n 's/^worktree //p' |
     while IFS= read -r tree; do ls -d "$tree/.aos" "$tree/.aos-pr-skills/state" 2>/dev/null; done
   ```

Do not edit the backup. It can hold private settings.

## Inventory 0.8 settings before removal

Run this from the primary checkout. Repeat it on every machine that has private settings.
If the backup printed a `Settings` path outside `.aos-pr-skills/config`, add that path at the end of the command.

```sh
"$python" ../aos-release/migrations/v0.10.0/inventory.py .aos-pr-skills/config
```

The helper reads `pr-skills.env`, `pr-skills.local.env`, `config.json` and `config.local.json`.
It prints file and key names only. Keep the output local. Exit 0 means every key has a row,
1 flags unmapped keys and 2 means an input could not be read. Resolve each exception before removal.
It does not see exported variables. The backup prints the names of those.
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
| `AOS_DOC_PR_IMPROVE`, `AOS_DOC_PR_ISSUES`, `AOS_DOC_PR_MERGE`, `AOS_DOC_PR_REVIEW`, `AOS_DOC_PR_SEATS`, `AOS_DOC_PR_SECURITY` | Move policy into the repository docs. Set an alias for each page ([mapping](../../guides/setup.md#aliases-and-starters)). |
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
| `AOS_HEAVY_RECIPES`, `AOS_TEST_USAGE_CMD`, `AOS_EXPECT_CACHE_TTL`, `AOS_DIGEST_STANDING_RULE` | Preserve recipes and diagnostic expectations in testing docs. 0.10 has no cost analytics. |
| `AOS_TELEMETRY`, `AOS_TELEMETRY_BIN` | Retire shadow collection. Local events replace the log. Use `aos events export` for a local feed. |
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

1. Compare each installed 0.8 file with the hash in its lock.

   ```sh
   cutover check "$backup"
   ```

   - `edited` means that the file differs from the release, also if you committed the change. `STOP` follows. Keep the
     changes you need. Then run `cutover check "$backup" --accept-edits`.
   - `keep` marks your own files. They stay.
   - It also stops if a file changed after the backup.

   Move any policy pages you need out of `.aos-pr-skills/policy/`. Then remove the checked files and the old installation.

   ```sh
   test -s "$backup/installed-files" &&
     git --literal-pathspecs rm -q --pathspec-from-file="$backup/installed-files" &&
     git rm -r -q .aos-pr-skills
   find .agents/skills -path '*/pr-*/__pycache__/*' -name '*.pyc' -delete
   find .agents/skills -mindepth 1 -type d -empty -delete
   ```

   If Git reports local modifications, commit them first or add `-f` after you check the backup.
   This also removes `pr-report`, `pr-session-report`, `pr-setup`, `pr-setup-machine` and `pr-security-review`.
   0.10 has no such skills.

   Git leaves ignored files behind, such as `config.local.json`. The backup already has them.
   Look at what is left, then move it away:

   ```sh
   test ! -e .aos-pr-skills || { find .aos-pr-skills; mv .aos-pr-skills "$backup/leftover"; }
   ```

2. Remove each hook entry that calls `aos-seat-hook.py` from `.claude/settings.json` and any Codex project hooks.
   Keep unrelated hooks. Check user-level settings too, such as `~/.claude/settings.json` and `~/.codex/`.
   The backup has a copy of each file that it listed as `Saved`. Do not edit another file before you copy it.
3. Find the remaining callers and update them to `.aos/aos` commands or remove them:

   ```sh
   git grep -n -e '.aos-pr-skills' -e 'agents/skills/pr-' -e 'AOS_DIR' -e 'aos watch' -e 'aos message'
   ```

   Check agent instructions, docs, scripts, CI and harness settings.
4. Move the 0.8 merge rules that must still hold (`AOS_MERGE_*`, `AOS_GENERATED_*`, `AOS_VERIFY_CMD`,
   `AOS_CI_CHECKS_DEFAULT`) into required GitHub checks or a repository doc such as `docs/pr-merge.md`. 0.10 enforces none of them.
   Make the generator consistency check required on the current integrated tree. Require branches to be
   up to date before merging and rerun checks after any base change, even when the head stays fixed.
   If that rule is unavailable, document a scratch merge and generator check as advisory.
   The `AOS_DOC_*` pages stay where they are. Link the ones agents need from `AGENTS.md`.
5. In `.gitignore`, remove an `.aos/` line if there is one. Add these lines:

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

- The version is now installed under `~/.airstack/aos/cli/0.10.0/`. `.aos/aos` starts it.
- The installer writes the version pin, `docs` and `docAliases` into `.aos/config/project.jsonc`. Keep them when you
  add settings.
- It copies the skills to `.agents/skills/` and records their hashes in `.agents/skills/.aos-skills`.
  If it reports a conflict, move that file away and run the command again.
- It creates the `.claude/skills` link to `../.agents/skills`, or keeps an existing one.
- See the [install guide](../../guides/install.md) if it cannot find Python 3.15.

## 5. Choose the project ID and machine alias

**Project ID.** It names the private store on this machine and never changes. Another project must not use it. Two checkouts
with the same ID share one store. That is right only for clones of the same project. Check your ID:

```sh
cutover new-id "$backup" acme
```

**Machine alias.** It names this machine in every public marker, for **all** projects on it. If the command above prints
an alias, keep it and omit `--alias` in step 7. A different alias changes it for the other projects too.
Never use the hostname.

IDs, names and aliases use letters, digits, `_` and `-`, start with a letter or digit and have at most 64 characters. Reuse the 0.8 `AOS_MACHINE_ALIAS`
only if you want it public. AOS generates the machine ID once. A later alias change keeps the ID.

## 6. Write the settings

Get the values for the example:

```sh
gh api repos/example/app --jq .id    # repo_id
gh api user --jq .login              # project account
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
      "repo": "example/app",
      "repo_id": 123456789,            // from gh api repos/example/app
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
  // Keep the "docs" and "docAliases" that the installer wrote.
}
```

`.aos/config/runtime.jsonc`. Take the models from your 0.8 `roles`. This is an example:

```jsonc
{
  "roles": {
    "*":                 { "startup": { "inject": ["@protocol"] } },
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
aos="$PWD/.aos/aos"
```

Use your alias in place of `studio`. Check the project ID, the alias and the source of each value.
A linked worktree has no launcher of its own. In one of them, run `"$aos" config` with the path that you just saved.
It must show the primary checkout's values.

**If you use T3 Code**, we recommend the T3 MCP connection. It is faster than the `t3` command and reads threads in pages.
Without it, a project with many threads can time out. It is off by default. An agent asks the user before it runs this:

```sh
.aos/aos t3 mcp enable
```

This creates a sign-in with full access to T3. It covers all projects on this machine.
`.aos/aos t3 mcp disable` revokes the sign-in. If it prints a cleanup warning, follow it. The sign-in may still be active.

## 8. Commit

Commit `.aos/config/project.jsonc`, `.aos/config/runtime.jsonc`, the installed skill files, `.gitignore`,
the hook changes and the removals. Merge the branch by PR. Keep the primary checkout on that commit.

## 9. Start the first seat

Use fresh state. AOS refuses a database from a pre-release. Keep such a database in its original
home. For a separate Git directory, register the primary checkout before
using a linked worktree. Use role names such as `reviewer` in briefs.
Only independent children use `--return-to`. AOS completes assignments when
their PRs and issues close. Use `aos board complete <id>` for work that ends
earlier. AOS retires idle seats after the harness process exits.
A paused assignment start prints the control and leaves the work pending.

1. End every 0.8 session. They carry 0.8 skills in context.
2. Start the director in a fresh session. Brief it to use `pr-director` and to run `.aos/aos seat start director` first.
3. The director recreates assignments for the open work from step 1: `aos board assign pr:<n> --role owner`
   for owners and `aos board assign lane:<x> --role coordinator` for lanes. Then it starts fresh sessions.

## 10. Verify

```sh
.aos/aos report board:main
.aos/aos seat list
```

The report should show the lanes, the director's seat with a waiter, and `Unsynced backlog 0 messages · 0 stuck`.
`.aos/aos events status` shows that history is recording.

## Rollback

If a command stops, read the message before you continue. Nothing is deleted. The 0.10 files go to `$backup/new`.

**Before any 0.10 write** (no `seat start`, message or assignment yet), do these steps.

1. Stop every 0.10 session. In a new shell, set `python`, `cutover` and `backup` as in step 1 of the upgrade.
2. Return the files. Use **one** of these two ways.

   - **The upgrade is committed.** Revert that commit: `git revert <upgrade commit>`.
   - **The upgrade is not committed.** Move the 0.10 files away first. Git does not remove untracked files, so 0.10 skills would
     stay behind. The reset discards your other uncommitted changes. Save them first.

     ```sh
     cutover clear "$backup" &&
       git reset --hard "$(git rev-parse HEAD)"
     ```

3. Put the state and the private settings back. This also compares the skills with the backup.

   ```sh
   cutover restore "$backup"
   ```

   - It checks everything before it moves a file, and works once per backup.
   - It leaves the 0.10 project store in place, because AOS cannot prove who created it. See the next step.
   - `Not in the backup` lists skill files that you added after the backup. They stay.
   - `Differs` names a settings file that changed. Git restored the files that it tracks. For the others, such as
     `~/.claude/settings.json` or `~/.codex/hooks.json`, run the printed `diff` and put the removed hook entries back.
     Do not copy the whole file if you changed other settings since then.

4. Remove the 0.10 project by hand, or leave it. It does not affect 0.8. `cutover restore` names the checkouts that use it.
   Continue only if no other checkout uses the ID and you registered it in step 7 of the upgrade. If in doubt, leave it.

   1. Move `~/.airstack/aos/projects/<id>` into the backup.
   2. Remove the `<id>` entry from `~/.airstack/aos/projects.json`.

   To try the upgrade again later, use a new backup directory. If you left the project, choose another ID.
5. Return the saved state of each linked worktree to its original place.
6. If you changed the machine alias and other projects use it, set it back with
   `aos project init --alias <old alias>` in one of them.
7. Check 0.8 with `.aos-pr-skills/aos skills update check`. It reports `BEHIND` because a newer tag exists. That is normal.
8. If you paused 0.8, resume its director session. Ask it to run this with the ID from `$backup/pause.txt`:

   ```text
   .aos-pr-skills/aos fleet resume --fleet --id <id> --owner-confirmed
   ```

   Check it with `.aos-pr-skills/aos fleet paused`.

**After a 0.10 write**, keep the 0.10 store, settings and logs. Compare the 0.10 actions with GitHub: comments,
reviews, merges and issue changes. 0.8 has no record of them. Give the director that list. Then follow
the steps above. Never repeat a 0.10 action from 0.8.

For a later upgrade within 0.10, see [Upgrade](../../guides/install.md#upgrade).
