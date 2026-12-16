# Installing the pr-* skills in another repo

Start with [Install](#install-the-skills) or [Update](#update-the-skills). Check [migrations](#run-the-migrations) before upgrading.

Skills and scripts are the same in every repo. Repo facts go in `.aos-pr-skills/config/pr-skills.env` (scripts) and
the dev docs (agents).

For installation and checks, use `.aos-pr-skills/aos` in the checkout you are updating.
For fleet work, stay in the seat’s worktree. Start with the path in the brief or the launcher
in the checkout that supplied the skill. Both `aos protocol <role>` and the installed
`.agents/skills/pr-protocol/scripts/aos-read-protocol.py` print `AOS|launcher=<quoted absolute path>`.
Copy the value after `=`, including any quotes, for `aos` and `<aos>` in commands, briefs and recovery.
The loader prefers the primary checkout’s launcher. For a separate Git directory it uses the
verified record below. In a bare clone it uses the launcher in the worktree that supplied the loader.
Never change a PR head to install the launcher.

## Work entry points

Use pr-assistant for a read-only progress or planning conversation. Use pr-work-on-issue for a
specific assignment. Start pr-director explicitly on T3 to coordinate a fleet. On other harnesses
use a standalone pr-coordinator for a queue. For a user-requested merge check
`aos scheduler admit merge --pr N` with the linked issues. Follow [scheduling](scheduling.md).
An ordinary standalone merge needs no fleet startup. Reuse an existing landing route when present.
Before an upgrade from older roles follow the draining and handoff steps in the migration notes.

## Tools

`bash`, `git`, `gh` (logged in), `jq`, `uv`. Run Python scripts with `uv run --script`, never `python3`.

## The .aos-pr-skills directory

Every pr-skills file in the target repo sits under one directory:

```
.aos-pr-skills/
  aos                 executable command launcher, committed with the skills
  .gitignore          committed: ignores state/ and config/*.local.*
  config/
    pr-skills.env     the fleet settings ("Write pr-skills.env"); committed
    pr-skills.lock    what aos-skills-update.py installed; committed
    config.json       the repo's model policy (/pr-setup); committed; read from the primary checkout only
    config.local.json what this machine can run (/pr-setup-machine); ignored
  state/              what the fleet writes at run time (AOS_DIR); ignored
```

- Scripts read `pr-skills.env` and `pr-skills.lock` from the checkout they run in first, then from the primary
  checkout. `AOS_PR_SKILLS_ENV` and `AOS_SKILLS_LOCK` override the paths.
- A gitignored file (`state/`, `config/*.local.*`) is read from the primary checkout only. A worktree has none.
- The skills write the state dir as `<state>/`. It is `AOS_DIR`, default `.aos-pr-skills/state/`.
- The root `.gitignore` needs no pr-skills line.

### Separate Git directories

Skip this step for ordinary and bare clones. Bare repositories (`core.bare=true` in the shared
Git config) have no primary checkout. Their linked worktrees keep using the parent of the Git
directory for shared files.

For `git clone` or `git init` with `--separate-git-dir`, Git gives linked worktrees no path back
to the primary checkout. Before using them, run this once **in the trusted primary checkout**.
Repeat after moving it. The file stays local to this clone.

```sh
(
  set -eu
  root=$(git rev-parse --show-toplevel)
  common=$(git rev-parse --path-format=absolute --git-common-dir)
  test -f "$root/.git"
  test "$(git rev-parse --absolute-git-dir)" = "$common"
  tmp=$(mktemp "$common/pr-skills-primary.XXXXXX")
  printf '%s\n' "$root" > "$tmp"
  mv -f "$tmp" "$common/pr-skills-primary"
)
```

The config and state helpers check that the recorded path points back to the same Git directory.
On a missing or invalid record, stop and repeat the setup. A separate directory named exactly
`.git` looks like an ordinary clone without this record, so always record it too. Use an ordinary
clone for worktree maintenance scripts that assume the Git directory sits inside the checkout.

## Install the skills

The upstream repo is `airstack/pr-skills`. Each release is a `v*` tag, and tags never move.

1. From the target repo's root, run the update tool from a clone of the tag:
   ```sh
   git clone -q --depth 1 --branch <tag> https://github.com/airstack/pr-skills.git /tmp/pr-skills
   skills=$(python3 /tmp/pr-skills/scripts/layout.py skills)
   uv run --script "$skills/pr-protocol/scripts/aos-skills-update.py" run <tag>
   ```
   It maps the skills root in the tag’s `pr-skills.json` to local `.agents/skills/`, writes `.aos-pr-skills/config/pr-skills.lock`, and creates
   the ignore file. Initialize fresh state once ("Run the migrations"). Other repos'
   skills go in the same directory and stay untouched. A copy of the skills with no lock is refused: delete
   `.agents/skills/pr-*` first.
   - Its last step, `verify`, runs `check`. On a fresh install it stops on `REF|missing|` lines until the docs exist
     ("Write the docs the skills cite"). Write them, then run `aos skills update check` until it exits 0.
2. Point each harness the repo uses at `.agents/skills` (remove a real directory first):

   | harness | where it finds skills | setup |
   | :--- | :--- | :--- |
   | Claude Code | `.claude/skills` | `mkdir -p .claude && ln -s ../.agents/skills .claude/skills` |
   | Codex | `.agents/skills` | none: it reads them in place |

   A harness with no row (Grok Build, Antigravity, Pi, OpenCode): point it at `.agents/skills` by hand, as its docs
   say. Add no second link to the same skills: Grok Build, for one, may also read Claude Code's skill directory, and
   would then load each skill twice. The runbook for a harness the loader does not know uses `runtime/generic.md`.
3. Run the skill tests from the repo root with
   `.aos-pr-skills/aos skills test <tracked-doc-paths> -- uv run --no-project --with pytest python -m pytest`.
   Pass the tracked docs named by your token map before `--`. The wrapper copies tracked skill and doc inputs to
   a scratch repo and clears inherited session markers. Direct pytest runs can touch live fleet state. Tests marked `consumer` check
   the target's own docs; the rest use `tests/fixture.pr-skills.env`.
4. Add `__pycache__/` and `.pytest_cache/` to `.gitignore`.
5. Commit the executable `.aos-pr-skills/aos`, `.aos-pr-skills/.gitignore`, `config/pr-skills.env` and `config/pr-skills.lock`. Ignoring the env file or
   the lock works on one machine only: scripts read the primary checkout's copy from a worktree, but CI and other
   clones have none.
6. Fleet hooks are optional, Claude Code only, and go in `.claude/settings.json`, never in skill frontmatter. The
   one hook: "Set up the seat hook (optional)". Other harnesses run without it.
7. Session analysis (pr-session-analyze) reads Claude Code transcripts only. In another harness it prints
   `ANALYZE|unsupported|<harness>`.
8. Set the models: run `/pr-setup` (the repo policy, `.aos-pr-skills/config/config.json`, by a PR), then
   `/pr-setup-machine` on each machine (`.aos-pr-skills/config/config.local.json`, gitignored). Until then the loader prints `SETUP|missing-policy` and every
   role uses the built-in policy ([Models](models.md)).

## Update the skills

Work in an update worktree. First read the target tag's upstream migrations index.
Prepare each required transition before updating the managed tree. A v0.4.0 client must explicitly target v0.5.0.
For v0.5.x, run the v0.6.0 tag’s installer once from the temporary clone as in "Install the skills".
The old updater stops at the v0.6.0 notice. Keep the lock and fleet. No state conversion is needed.
After committing that upgrade, use the installed updater.

**First update with the launcher.** For step 1, use the target tag's updater from a temporary
clone as in [Install the skills](#install-the-skills). Older installers copy only skill directories.
If one already copied the new skills, resolve conflicts, then rerun the newly installed updater
against the same tag. Keep the original lock history. Check custom update and verification commands
for the new file. Run the installed updater's `check` even if the repo overrides verification.

Commit `.aos-pr-skills/aos` with execute permission, the lock and skills together.
Before committing, check that `git ls-files -s .aos-pr-skills/aos` starts with `100755`.
If it shows `100644`, use `git add --chmod=+x .aos-pr-skills/aos` even when `core.fileMode` is false.
Run `.aos-pr-skills/aos help` from the checkout root. For a missing or non-executable launcher,
use the original updater path in step 1 with the locked tag. Move aside any unmanaged collision.
To roll back, stop writers and restore the previous skills, lock and tracked launcher together
from version control. For an older release without a launcher remove only the new tracked launcher.
Keep local config and state. Verify with the restored checker before restarting.

1. Run `.agents/skills/pr-protocol/scripts/aos-skills-update.py run [<tag>]`. With no tag it takes the newest.
2. Put its plan lines (`FROM|`, `TO|`, `CHANGELOG|`, `MIGRATION|`, `TRANSITION|`, `RUN|`) in the PR body. After a stop, keep
   the plan lines of the first run.
3. Follow the repo's "Sync" section in {{AOS_DOC_PR_IMPROVE}}.

The first update from v0.1.x is different: see "Bootstrap from v0.1.x" below.

`run` prints the plan first. `aos skills update plan [<tag>]` prints the same lines and writes nothing:

| line | meaning |
| :--- | :--- |
| `FROM\|<tag>` | the tag of the lock at HEAD, else of the working lock; `none` with no lock |
| `TO\|<tag>` | the tag of the update |
| `CHANGELOG\|<tag>\|<line>` | a line of the new tag's `CHANGELOG.md`, from each section after `FROM`, up to `TO` |
| `MIGRATION\|<tag>\|<line>` | the same from `MIGRATION.md`: what the update does, and what to do by hand |
| `CHANGELOG\|none\|<why>`, `MIGRATION\|none\|<why>` | the tag has no such file, or no section in the range |
| `RUN\|<step>\|<cmd>` | a step, in order: `preview`, `update`, `verify` |

Then `run` runs each step in the repo root. It prints `STEP|<step>|ok|<cmd>` after each one. The last line is
`RESULT|ok`, or `RESULT|stopped|<step>|<what to do>` at the first step that fails. Exit 0 means done. Exit 1 is a
stop: do what the line says, then run it again. Exit 2 is a broken read. A second `run` finds nothing left to merge
and goes on from where it stopped. Its `FROM|` still comes from the lock at HEAD, so commit nothing between runs.

- `preview`: the merge, but it writes nothing. It prints each line the merge would print as `PREVIEW|<line>`. It
  stops on a refused token value.
- `update`: the merge. It renders the doc tokens, merges each file three ways, and writes the lock. Read each line:
  - `UPDATED|`, `REMOVED|`: the file now matches the tag.
  - `LOCAL|`: a local edit stays. `state=merged` means it was merged with an upstream change.
  - `CONFLICT|`: resolve the markers by hand. `reason=upstream-deleted`: keep the file or delete it. A conflict
    stops `run` (exit 1). The lock already names the new tag, so a second merge never merges a marker file again.
    A second `run` with the markers left in stops at `verify`: `check` prints `CONFLICT|path=<path> state=markers`.
  - `PATCH|... state=expired`: the tool dropped that patch line. Check that the upstream fix landed.
- `verify`: `aos skills update check` of the new tree ("Check").

Commit the files, the lock and the migrations' changes in one PR.

### Repo overrides

A repo with its own update wrapper sets its commands in `pr-skills.env`. Each one is optional. A command runs with
`sh -c` in the repo root, and `{tag}` in it becomes the tag:

```sh
AOS_SKILLS_PREVIEW_CMD="./scripts/update-skills.sh --dry-run {tag}"
AOS_SKILLS_UPDATE_CMD="./scripts/update-skills.sh {tag}"
AOS_SKILLS_VERIFY_CMD="./scripts/check-skills.sh"
```

The defaults are `aos skills update preview <tag>`, `aos skills update merge <tag>` and the new tree's
`aos skills update check`. A wrapper calls `preview`, `merge` or `check`, never `run`.

### Bootstrap from v0.1.x

Use bootstrap from the v0.4.0 tag. Finish its migrations and commit v0.4.0 before installing v0.5.0.

### Check

`aos skills update check` writes nothing. It prints `LOCAL|` per edited or deleted file, `PATCH|` per allowed
edit, and `BEHIND|tag=<locked> newest=<tag>` when a newer tag exists. `BEHIND|` does not change the exit code. Under
`AOS_SKILLS_LOCAL_EDITS="no"` it exits 1 on a `LOCAL|` line: run it in CI. An interrupted prepare prints
`MIGRATE|pending|v0.5.0|fleet|prepare`. Retry prepare with the same inputs. Once prepared, check prints
`MIGRATE|pending|v0.5.0|fleet|verify` until the upstream verifier completes.
`REFUSED|prepare outstanding transitions before installation` stops run and merge before files change.
A pending fleet can pass file checks. Keep writers paused.

Doc tokens ("Map the doc tokens"). The update renders each `{{AOS_DOC_<NAME>}}` in a Markdown file to its key's
path, then merges. It renders both the locked tag (with the locked values) and the new tag (with the current values),
so a rendered cite never reads as a local edit. The lock gets a `token <KEY> <value>` line per key the skills use and
a `rendered <blob> <path>` line per file a token changed. `check` compares each file with its `rendered` blob. It
needs no fetch, so it works in a worktree and in CI. It exits 1 on any of these lines:

| line | meaning |
| :--- | :--- |
| `REF\|missing\|<key>\|<path>` | the file the key names does not exist |
| `REF\|missing\|<key>\|<path>#<section>` | the file has no heading with that name |
| `TOKEN\|unrendered\|<path>:<line>` | an installed file still holds a token |
| `CONFLICT\|path=<path> state=markers line=<n>` | an installed file still holds conflict markers from an update or `render` |
| `TOKEN\|stale\|<key>\|run aos-skills-update.py render` | the key changed since the last render |
| `TOKEN\|refused\|<key>\|<value>\|<reason>` | a `#Section` on a file key, or a value that is not a path |

- `render` re-renders the skills after a key changed. It merges like an update: the base is the old values, the new
  side is the current values. It prints `RENDERED|path=<path>` per file and `CONFLICT|path=<path>` per conflict.
- `render --file <upstream file>` prints that file rendered with this repo's values, and writes nothing. Use it to
  merge an upstream file by hand.
- `unrender <file>` prints an installed file with its tokens put back, for an upstream PR. It writes nothing. It
  works line by line from the locked upstream file, so two keys with the same path stay apart. A line it cannot map
  goes to stderr as `UNRENDER|refused|<file>:<line>|upstream line changed` (exit 1): edit that line by hand. A file
  with conflict markers is refused whole (`UNRENDER|refused|<file>:<line>|conflict markers: resolve them first`).

## Run the migrations

For v0.6.0 and later, run `python3 scripts/layout.py migrations` in the upstream tag checkout.
Read README.md in that directory. Earlier tags use migrations/README.md. Plan prints
`TRANSITION|required|<tag>|<link>` in order. Review each transition in a temporary checkout.
Finish v0.4.0, then install and verify v0.5.0 before later tags. Never copy migration tools into the repo.

For a fresh install run `aos seats init owner/repo --alias build` from the consumer root.
Keep machine settings in ignored `.aos-pr-skills/config/pr-skills.local.env`. Set AOS_REPOSITORY,
AOS_MACHINE_ALIAS and AOS_FLEET_ID to the registered values. The process environment wins over local settings,
then shared settings. Share an absolute local AOS_DIR between checkouts on this host only. Verify the mount.
Remote paths and network filesystems are unsupported. Recover missing state from backup.
Set AOS_SIGNATURE to a single line such as `– From {SKILL} | {MODEL} on {EFFORT} | {AGENT_SHORT}@{MACHINE}`.
An empty template hides the footer. MACHINE always means the public alias. Attach `@{MACHINE}` to the seat ID.
A standalone `@alias` can mention a GitHub user.
AGENT_SHORT shows a generated seat ID as `s-` plus its first eight hex characters, for example `s-f7010160`.
Other IDs show in full. It is for display only. The action tag, state, telemetry and commands keep the full ID.
Use AGENT_ID to show the full ID.

## Make local edits

- **Default (`AOS_SKILLS_LOCAL_EDITS="yes"`):** edit any upstream file. The next update merges it three ways
  against the locked tag. A file you add under `.agents/skills/` is yours: the tool never reads or touches it.
- **Strict (`"no"`):** every change goes upstream first, and so does a new file inside an upstream skill's
  directory (`LOCAL|... state=added`). Your own skills go in their own directories. For an urgent fix, edit or add
  the file and add `patch <path> <upstream PR or issue url>` to the lock. `check` allows it until the next update
  drops the line.
- To offer a change upstream, open an issue on the upstream repo. `aos skills update unrender <file>` gives the
  file in upstream form, with its doc tokens back.

## Write pr-skills.env

The path is `.aos-pr-skills/config/pr-skills.env`. Each value line is `KEY="value"` only, and each key matches
`AOS_[A-Z_]+` (no digits). Scripts read, in order: the file `AOS_PR_SKILLS_ENV` names, the checkout's own file, the
primary checkout's file. List values split on spaces: check and label names must have none.

| key | what the scripts do with it |
| :--- | :--- |
| `AOS_SKILLS_UPSTREAM` | optional: `aos skills update` source, `owner/repo` on GitHub or a git URL or path; default `airstack/pr-skills` |
| `AOS_SKILLS_LOCK` | optional: the lock file, relative to the repo root; default `.aos-pr-skills/config/pr-skills.lock` |
| `AOS_SKILLS_LOCAL_EDITS` | optional: `yes` (default) or `no`; `no` makes `aos skills update check` exit 1 on an edit or an added file with no patch line, and refuses an ignored env file or lock |
| `AOS_SKILLS_PREVIEW_CMD`, `AOS_SKILLS_UPDATE_CMD`, `AOS_SKILLS_VERIFY_CMD` | optional: the repo's own commands for the `preview`, `update` and `verify` steps of `aos skills update run` ("Repo overrides"); `{tag}` becomes the tag |
| `AOS_DOC_*` | optional: the path of each repo doc the skills cite ("Map the doc tokens"). `aos skills update` reads them when it installs, updates or runs `render`, and `check` checks them |
| `AOS_DIR` | optional: the machine-local state dir (workspaces, board, seats, reports, upstream cache), relative to the primary checkout or absolute; default `.aos-pr-skills/state`. Change it only while no watch runs |
| `AOS_CI_CHECKS_DEFAULT` | checks `ci-signoff` starts; `--bring-forward` waits on them; `aos status` reads red or running as not ready (absent passes). Never required in branch protection (a default landing runs no CI) |
| `AOS_VERIFY_CMD` | `--bring-forward` pre-merge verify, called with `<pr> <head>`; not on PATH = every landing refused |
| `AOS_GATE_RUNNER` | the pre-merge gate runner, relative to the repo root |
| `AOS_SUITE_STEP_PREFIX` | the CI step-name prefix that means a suite ran |
| `AOS_SIGNATURE` | optional. Defaults to `– From {SKILL} \| {MODEL} on {EFFORT} \| {AGENT_SHORT}@{MACHINE}`, for example `– From pr-owner \| gpt-6.3-astra on medium \| s-f7010160@devops1`. AGENT_ID (the full seat ID), LANE, HARNESS and VERSION are also available. Empty disables the footer. |
| `AOS_BASE_BRANCH` | the branch a new draft PR starts from |
| `AOS_GENERATED_PATHS`, `AOS_GENERATED_EXCEPT` | optional: generated-file globs (`*` matches `/`) and exceptions. `aos merge land` stops a PR touching one when its signoff head lacks the base tip and the base changed a generated path or generator input since that head's merge base. The repo's CI must check its generated files on each push to the base: the narrow rule relies on it. Empty: never stops |
| `AOS_GENERATED_INPUTS` | optional: generator-input globs (a generator's code, templates, config). A base change to one stops like a generated path. A PR that changes one keeps the strict rule: its signoff head must hold the base tip. Limit: the guard checks only a PR that changes a generated path. A PR that changes only a generator input is not checked. The repo's CI check on each push to the base finds a stale output that such a PR leaves |
| `AOS_GENERATED_MATCH` | optional: `any` (default) or `file`. `file`: the guard stops only when the base changed a generated file that the PR also changes (or renamed away); a generator input still counts. Risk: a base change in one package can leave another package's output stale. Set it only when the repo's CI checks its generated files on each push to the base |
| `AOS_GENERATED_CI` | optional: `yes` or `no` (default). `yes`: where the guard would stop, `aos merge land` brings the PR forward instead, and the CI run on the merged head decides. No seat refresh and no re-signoff. The turn is held for that CI run. Set it only when the repo's CI fails on a stale generated file on every head it checks |
| `AOS_REVIEW_FINDINGS_ONLY` | Space-separated review classes in committed `pr-skills.env`. Example: `AOS_REVIEW_FINDINGS_ONLY="security performance"`. Choose from `reports`, `docs`, `standard`, `performance`, `security`. Map trusted-code reviews to `security` at classification. Readers in listed classes return suggested lines. Else edits still need explicit permission. |
| `AOS_MERGE_CI_START` | Default `auto`. Set `manual` if only humans may start CI. Agents must not add the CI label. Preflight and landing stop before any bring-forward, including forced updates and resumes. Have a human update and rerun CI if necessary, then review the new head. |
| `AOS_MERGE_ASIS_CI`, `AOS_MERGE_RISK_PATHS`, `AOS_MERGE_NOCI_PATHS` | For one exception that repo policy allows and a human explicitly approves for this PR, a nonempty caller value (`yes` or `no`) overrides the file for `AOS_MERGE_ASIS_CI` only. Step 1b shows its source. With `yes`, `aos merge land` merges as is only on a green CI run at the signoff head (human-started CI is also valid), with no file the base gained since among the PR's files or the risk globs; else it brings the PR forward. A PR whose every file matches a no-CI glob (no `/` = root-level only) merges as is with no run and no label. Absent: neither check |
| `AOS_WORKTREE_ROOT` | where every worktree lives, relative to the primary checkout |
| `AOS_WORKTREE_HOOK` | optional: shell command preparing a new tree ("Set up T3 worktrees") |
| `AOS_PRIMARY_LINK_CHECK` | optional: a command that finds the primary's `node_modules` links into a worktree. `aos worktree dirty` runs it with `bash -c` in the primary, with `AOS_PRIMARY` set. Exit 0: none. Exit 1: found; stdout line 1 is the count, line 2 the fix. Then the sweep prints `PRIMARY\|NODE_MODULES\|<n> link(s) into a worktree\|fix=<text>`. Another exit: `PRIMARY\|ERROR`. Empty: no check |
| `AOS_PRIORITIES`, `AOS_KINDS` | the priority and kind labels, highest priority first |
| `AOS_PARKED` | labels never scheduled, where a missing priority is no news |
| `AOS_UNSCHEDULED` | labels not scheduled, where a missing priority is still news |
| `AOS_NOT_AREA` | provenance or process labels, never an area a lane could own |
| `AOS_SETTLE_GUARD` | optional: `aos thread guard` when T3 settles threads on merge: `pin` (until `done`) or `none` (default: stop) |
| `AOS_DONE_SETTLE` | optional: `yes` makes `aos thread done` settle the thread; `no` is the default |
| `AOS_DONE_PREFIX` | optional: title mark `done` adds and `start` removes; default `✅ ` |
| `AOS_PRUNE_WORKTREES_CMD` | optional: the repo's worktree prune command (contract in "Give the repo its own scripts"). `aos worktree size` names it in its `WARN\|worktrees\|` line. Empty: the line says to remove unused worktrees, and names no command |
| `AOS_DONE_PRUNE` | optional: a worktree prune command `done` runs; unset = `AOS_PRUNE_WORKTREES_CMD`; set empty = none; it prints `PRUNE\|<fields>` from the contract line; a failure prints one `WARN\|` line |
| `AOS_MERGE_REAP` | optional: a command `aos merge land` runs with the PR number after it lands it (remove that PR's worktrees); unset = `AOS_PRUNE_WORKTREES_CMD --pr`; set empty = none; its note is `reap: <fields>` from the contract line; a failure is one `WARN reap:` note |
| `AOS_WORKTREES_WARN_DIR` | optional: the worktree root `aos worktree size` measures; default under T3 `~/.t3/worktrees` (`aos runtime`), else none: no check |
| `AOS_WORKTREES_WARN_GIB` | optional: its size limit in GiB; over it, one `WARN\|worktrees\|` line on stderr; `0` = off; default `50` |
| `AOS_THREAD_TITLES` | optional: `template` (default, from `aos board title`) or `generate` (T3 regenerates after the first answer) |
| `AOS_REPORTS_DIR` | optional: the report store of `aos reports` and pr-report (its `pr-reports/` folder); default `$AOS_DIR/reports` (machine-local) |
| `AOS_PRUNE_DAYS` | optional: `aos prune` deletes a closed PR's workspace and an issue brief this many days after their newest file; default 7 |
| `AOS_SESSION_REPORTS` | optional: roles owing a session report, e.g. `pr-director pr-coordinator`; `aos thread done` refuses them until it exists |
| `AOS_HEAVY_RECIPES` | optional: the repo's test commands that run a whole suite, comma-separated, each as its leading words (`make test, npm run test:all`). pr-session-analyze counts each as a test run, and as a whole-suite run when it has no path argument. Empty (default): pytest is the only test run it knows, and it reports no whole-suite runs. A value with spaces and no comma (the old space-separated recipe list) prints one `WARN\|heavy\|` line; end a single command with a comma (`make test,`) |
| `AOS_TEST_USAGE_CMD` | optional: a command that reports the repo's test runs as `test-broker-usage/2` JSON (contract in "Give the repo its own scripts"); pr-session-analyze adds a usage section from it. For test-broker: `.agents/skills/pr-session-analyze/scripts/test-broker-usage.py --runs` (an old line with `--format aos-test-usage` still works). Empty: no section, and nothing runs |
| `AOS_PROJECT` | optional: project board `<owner>/<number>`; `aos project status` works without |
| `AOS_EXPECT_CACHE_TTL` | optional: expected cache TTL, e.g. `main=1h sub=5m`; pr-session-analyze flags others |
| `AOS_DIGEST_STANDING_RULE` | optional: a regex for the repo's standing rule paragraph; pr-session-analyze shows the share of sent messages that repeat it. Empty: `unset` |
| `AOS_AUTO_COMPACT` | deprecated, kept for one release: `on` or `off` is the `"*"` default of `autoCompact` in `config.json`'s `compaction` section. Set `autoCompact` per role there instead |
| `AOS_APPROVAL_UNTIL` | optional, for `aos models`: how long an `approve --until` lasts when no time is given; default `24h` |
| `AOS_MACHINE_STALE_DAYS` | optional, for `aos setup check`: the age in days after which `config.local.json` is stale; default `14` |
| `AOS_QUOTA_RETRY` | optional, for `aos models pick`: when a route that failed on quota is offered again; default `24h` |
| `AOS_SKILL_NAME_CHECK`, `AOS_SKILL_NAME_ALLOW` | optional, read by `tests/test_pr_protocol_core.py`: `off` stops its check that no file under `pr-*/` names the repo (default `on`). The allow list holds words that contain a common-word repo name and may stay, e.g. `docs/agents` for a repo named `docs` |

## Give the repo its own scripts

- **Verify** (`AOS_VERIFY_CMD`, required): takes `<pr> <head>`; exit 0 only if the head may land; last line
  `RESULT: OK` or `RESULT: FAILED`; prints `moved under head` when the base moved.
- **Gate runner** (`AOS_GATE_RUNNER`, required only if a signoff names gates): `<runner> <pr> <oid> <cmd>...`; runs
  each gate on the head in its own installed worktree; exit 0 green, 1 red, 2 nothing ran; last line `RESULT:`.
  For `aos merge land --known-red` it also prints, untagged and after every part's output:
  1. `GATE-PARTS|<name>,<name>,…`: every part (a shard or a step) the gate planned. Take it from the plan, never
     from the results, so a part that died without a result is still named.
  2. One `GATE-PART|<name>|pass|fail|not-run` line per planned part. The runner decides each result from its own
     tools.

  `<name>` is the `[name] ` prefix of that part's output lines, or `-` for output with no prefix. Lines printed
  before a part's output ends do not count, so a test cannot speak for a part. Without these lines,
  `--known-red` accepts no red.
- **Worktree prune** (`AOS_PRUNE_WORKTREES_CMD`, optional): removes worktrees that are clean, idle and merged.
  It keeps a dirty or busy tree. Flags: `--dry-run` lists and removes nothing; `--root <dir>` works only under
  `<dir>`; `--pr <n>` removes only the trees of PR `<n>` (its head branch). Exit 0 on success; any other exit is a
  failure. Set only this key and `done` runs it as is, and a landing runs it with `--pr <n>`. Its last summary line on stdout is
  `PRUNE-WORKTREES|pruned=<n>|kept=<n>`, optionally with more `|<key>=<value>` fields. `aos thread done`
  (`AOS_DONE_PRUNE`) and `aos merge land` (`AOS_MERGE_REAP`) read the last such line and print its fields. With
  no such line they print `PRUNE|done` and `reap: done`.
- **Test-run usage** (`AOS_TEST_USAGE_CMD`, optional): called as `<cmd> --days <n> --repo
  <owner/repo>`; exit 0 and one JSON object on stdout. The contract is the fields pr-skills reads from test-broker's
  schema `test-broker-usage/2`, listed in full in
  `pr-session-analyze/scripts/run_usage.py`. Another test runner may print only these fields:
  - `schema`: `test-broker-usage/2` (or `test-broker-usage/2.<x>`). Any other value gives `No data: …` with the
    schema name. There is no v1 fallback.
  - `providers[]`: `id`, `billing.unit`, and `meters[]` (`metric`, `scope`, `window.size`, `window.rolling`,
    `unit`, `used`, `policy.target`). The digest's "Today" lines read each provider's `scope: machine` day meters
    `billedUnits` and `busyHours`.
  - `runs[]`: `startedAt` (no offset = UTC), `suite`, `shape`, `where`, `whereReason`, `whereMessage`, `exitCode`,
    `cpuMin`, `secs`, `worktree`, `heavy`, `checks[{name, mode}]`, `providers[{id, billedUnits, busyHours}]` and
    `shards[{host}]`.

  `where` is `remote`, `local` or `advised`. `exitCode` 3 means the remote runner did not start. Unknown fields are
  ignored. Every enum is open: a new value counts under its own name. A missing field reads as null. The digest never
  prints `providers[].account`, `providers[].details` or `machine.id`. A repo that uses test-broker sets the shipped
  adapter, which passes `test-broker usage --runs --json` through:
  `AOS_TEST_USAGE_CMD=".agents/skills/pr-session-analyze/scripts/test-broker-usage.py --runs"`. The adapter accepts
  and ignores `--format aos-test-usage`, so a line written for the earlier adapter keeps working.
- **Optional:** the `AOS_WORKTREE_HOOK` script, and any other script a doc section names. Absent: write "None: skip
  this step." under the doc section that names it.

## Set up CI and labels

1. Unless CI is manual, the `ci-signoff` label starts checks. Branch protection must not require them.
2. CI names each suite step with `AOS_SUITE_STEP_PREFIX`.
3. Create labels `ready`, `held`, `design-wanted`, `active-board`, `ci-signoff`, `lane:<x>` per lane, and those
   `.aos-pr-skills/config/pr-skills.env` names.

## Set up the project board (optional)

View only (forge → board).

1. Pick a project. The seats' `gh` needs Write on it and `gh auth refresh -s project`.
2. Set `AOS_PROJECT="<owner>/<number>"`.
3. Run `aos project setup` (adds fields; never deletes; re-runnable).
4. Add the views and workflows its `VIEW` and `WORKFLOW` lines print.
5. Run `aos project sync`; after that `aos board watch` runs it.

## Set up T3 watching

A T3 watch wakes only on comments from accounts other than T3's own forge account.

1. Make a second forge account that can read the repos; give T3 its token. Never log the seats' `gh` in with it.
2. Write both account names in the machine's local notes (`runtime/t3.md`, `OP|watch-pr`).

## Set up T3 worktrees (optional)

`aos worktree create <name>` cuts a tree under `AOS_WORKTREE_ROOT` and runs `aos worktree prepare`,
which runs `AOS_WORKTREE_HOOK`. Hook contract:

- Runs via `bash -c` in the tree root, never in the primary; env `AOS_PRIMARY`, `AOS_WORKTREE`.
- Non-zero exit: not ready; both scripts exit 1 (`aos worktree create` keeps the tree).
- To link untracked files: `aos worktree link <pattern>…` (globs over the primary's top level; existing names
  skipped).

For T3-made trees: commit a `t3.json` action (`command` = the repo's recipe or
`.agents/skills/pr-protocol/scripts/prepare-worktree.sh`, `runOnWorktreeCreate: true`, `async: false`). On each
machine, pull, choose "Import from t3.json", and remove other run-on-create actions.

## Set up the seat hook (optional)

Codex. Start with hooks off. For each supported event SessionStart, PreCompact and PostCompact,
configure a project command hook in the Codex project hooks file. Run `aos-seat-hook.py --harness codex <event>`
from the scripts directory by absolute path. Feed the event on stdin. Check the loaded configuration and
exercise a real compaction before enabling the adapter fleet-wide. Use the same loader --recover command
without hooks. A notice never starts another session.

Restart. A migrated assignment already has an ended execution. Use the original seat ID with
the loader after routing checks. Reconcile old lane orders against the handoffs before dispatch.
`aos seats guard --monitor` checks the execution, competing live receivers and the legacy, fleet, lane and seat
pauses before a poll. Never bypass a refusal. Check protected holds for each action.
Update existing switch prompts to use `aos fleet paused`. Reconcile receivers with
`aos seats inventory` before broad wakes. See [Reconcile receivers](inbox.md#reconcile-receivers).

For a live execution: Pause watches and schedules. Save the handoff. Disable the old process and prove it cannot
receive messages. Verify delivery in the new runtime after a server restart. If ambiguous, stay paused and alert
the owner privately. Never schedule a fresh session as a restart. In the verified replacement run
`aos seats continue --seat <id> --execution <previous> --routing-verified` and reload with --seat.
Repeat the delivery check on wakes. Settlement alone cannot prove process exit.
For a dead receiver with no replacement, run `aos seats retire --seat <id> --execution <old> --receiver-disabled`.
This also closes a seat the upgrade imported that will not resume. Name its `upgrade` execution from `aos seats show --seat <id>`. Inventory prints `execution=-` for it.
Its supervisor may retire conclusively finished child work. For any other receiver, the operator first
confirms it is disabled ([Retire receivers](inbox.md#retire-receivers)). Retirement preserves execution history.
Give root starts a unique `--new --request <id>` and reuse that ID on retry. Set AOS_SUBAGENT_ID when the
harness exposes a child ID. Codex markers take precedence over inherited Claude markers. Use AOS_RUNTIME
to override detection on a mixed host.

### Claude Code

Per-role compaction for Claude Code under T3 (no-op without T3, and Claude Code only: in another harness, its
runbook's `OP|compact` section says how to compact). The limits are in `.aos-pr-skills/config/config.json`, in
each role entry's `compaction`, with `"*"` as the fallback:

```json
"roles": {
  "*":           { "compaction": { "compactAt": "150k", "autoCompact": false } },
  "coordinator": { "compaction": { "autoCompact": true } },
  "implementer": { "compaction": { "autoCompact": true } }
}
```

The top-level `compaction` section of v0.3.0, keyed the same way, still works. Move it into the role entries
once every worktree runs v0.4.0 or later: an older checkout does not read a role entry with no `models`.

- `compactAt`: a notice at the end of a turn past it. It repeats after min(50k, `compactMax` − `compactAt`) more.
- `compactMax`: past it, a notice at every stop. Default 1.2 × `compactAt`.
- `autoCompact`: `true` queues `/compact aos-seat-hook: …` once per crossing of the max. Default `false`.
- Merge, key by key: built-in `"*"`, built-in role, the top-level `"*"`, `roles."*".compaction`, the top-level role,
  the role entry's. Built-in: `"*"` `150k`, `review-owner` `250k`, `review-reader` `150k`. There is no
  `config.local.json` layer. The section is not in the role hashes, so a change needs no `/pr-setup-machine`. The hook
  reads it at every stop.
- The hook finds a seat's role key from the role skill it loaded (`aos_models.py` `ROLES`). A review read in its own
  thread gets the `review-reader` values only when it loads `pr-reviewer` as a skill. A read started as a
  harness subagent has no thread of its own: the hook skips it.
- A catalog entry may carry `contextWindow`. A compact point at or above the window of a role's model is an error in
  `aos models lint` and a `SETUP|compaction|note|` line in `aos setup check`.

When a fleet role skill loads through Claude Code's skill loader, the hook also names
`aos protocol <role>` once per session, and again after each compaction.

Add to `.claude/settings.json` `hooks`, each running
`"${CLAUDE_PROJECT_DIR:-.}/.agents/skills/pr-protocol/scripts/aos-seat-hook.py" --harness claude <arg>`:

| event | matcher | arg | timeout |
| :--- | :--- | :--- | :--- |
| `PostToolUse` | `Skill` | `skill` | 5 |
| `UserPromptExpansion` | — | `expansion` | 5 |
| `Stop` | — | `stop` | 15 |
| `PreCompact` | — | `pre-compact` | 5 |
| `SessionStart` | `"compact"` | `post-compact` | 5 |
| `PostToolBatch` | — | `tool-batch` | 5 |

`--harness` names the harness adapter (`aos_hook_<name>.py`); the default is `claude`, so an entry without it
works. `session-compact` is the old name of `post-compact` and still works. Run the hook directly, as above, or
through a shell: a wrapper process between Claude Code and the hook (`uv run`, `timeout`) hides the harness's
process id, so the record never reads as live. Records go under
`<state>/fleet/seats/`. Remove older `prompt`, `record`, `subagent-stop` entries. Optional backstop in `env`, above
every `compactMax`: `"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "400000"`.

What the hook does besides the notices:

- **One `/compact` at a time.** While the hook's own `/compact` waits in the thread (up to 15 minutes), the notice
  says it is queued and asks for no second one. A manual `/compact` less than 10 minutes after the last compaction,
  with the context below the compact point, is blocked (`PreCompact`). `AOS_COMPACT_GUARD=off` in the environment
  turns the block off. An automatic compaction is never blocked.
- **One session per thread.** Each record holds the harness's process id and start time (Linux; on other platforms
  the record is "unverified"). When another live session names the same thread, the hook queues no `/compact`, and
  `aos board sweep` prints `SEAT|duplicate`.

**The read nudge.** `PostToolBatch` gives the hook each batch of tool calls. After three single read-only
batches in a row (one call each: a `Read`, `Grep`, `Glob`, or a shell read such as `cat` or `sed -n`), the hook adds
one line: batch the reads. At most once per 20 minutes per seat. It needs a seat record, not T3. `PostToolBatch` is in
Claude Code 2.1.328 and later. An older Claude Code may refuse a settings file with an event it does not know: update
Claude Code before you add the entry. Tune it in `config.json`:

```json
"nudges": {
  "read-batch": { "after": 3, "gapMinutes": 20,
                  "reads": { "kinds": ["read", "search"], "shell": "^\\s*(cat|sed -n|head|tail|grep|rg)\\b" },
                  "text": "Batch independent reads in one call." }
}
```

A repo entry replaces the built-in one key by key. `"read-batch": null` or `"off": true` turns it off. A shell command
is matched after its no-write redirections (`2>/dev/null`, `2>&1`, `>nul`) and one leading `cd <dir> &&` are
removed; a command that writes (`>`, `>>`, `tee`) is no read. A `>` anywhere counts as a write, even inside quotes
(`grep '->' f`): such a command breaks a run, so the nudge comes later, never wrongly. A compound command is matched
on its first part only. With no T3, Claude Code seats do not register through `aos protocol` (a subagent
shares its parent's session id), so they get no nudge.

**Which copy of the hook runs.** A worktree may hold an older or newer copy of the scripts than the primary
checkout. The hook runs the copy with the newer tag in its skills lock; equal tags run the worktree's own copy. Set
it per machine in `.aos-pr-skills/config/config.local.json` (primary checkout):

```json
"seatHook": { "run": "newest" }
```

`run` is `newest` (default), `primary`, `tree`, or a path to a `pr-protocol/scripts` directory (a relative path
is from the primary checkout).
`AOS_SEAT_HOOK_LOCAL=1` in a session's environment forces the worktree's copy. A worktree whose copy is too old to
switch (v0.3.0 or older) shows in `aos pr sweep` as `SKILLS|stale|<tree>|tree=<tag>|primary=<tag>`: merge main in
that tree.

## Set the required reads (optional)

`aos protocol <role skill>` prints what a role reads before it acts, in full, and registers the
seat. The built-in lists hold the [pr-protocol](../SKILL.md) sections the role's skill cites (or the whole file),
the references it needs, then `@runbook`. A repo sets its own list in a role entry of `config.json`:

```json
"roles": {
  "*":           { "requiredReads": ["@builtin", "<repo doc path>#<heading>"] },
  "implementer": { "requiredReads": [".agents/skills/pr-protocol/SKILL.md#Operations", "@runbook",
                                     "<repo doc path>#<heading>"] }
}
```

- An entry is a path from the repo root (the whole file), `<path>#<heading>` (the Markdown section with that heading,
  to the next heading of the same or a higher level), or `@runbook`.
- The list is taken whole: the role's entry, else `"*"`, else the built-in list. `@builtin` stands for the role's
  built-in list at its place, so `["@builtin", "<more>"]` adds to it.
- Do not list the agent instructions file ({{AOS_DOC_AGENTS}}, `CLAUDE.md`) or the files it imports: the harness
  loads them in every session. `lint` gives a note.
- A role entry with only `requiredReads` or `compaction` takes its route (models, effort) from `"*"`, then the
  built-in entry, so it needs no `models`. Neither key is in the role hash: a change needs no `/pr-setup-machine`.
- A role skill that cites a [pr-protocol](../SKILL.md) section needs that section (or the whole file) in its list:
  `aos setup check` prints `SETUP|reads|note|<role> cites "<X>"; its requiredReads leave it out`. A missing
  file or heading prints `READ|missing|<entry>|<why>` in the output and a `SETUP|reads|note` line.
- To see what a role gets: `aos protocol <role skill> --preview [--harness <h>] [--t3 yes|no]`, or `--list`
  for the entries and where each comes from.
- A worktree on v0.3.0 or older reads the same `config.json` with old scripts: its `lint` refuses these keys, and its
  `pick` takes an entry with no `models` as its whole route. Add them once every worktree runs v0.4.0 or later.

## Give seats tools (optional)

The runbook's `## TOOLS` section lists the tools seats use for a repeated task, so a task that takes several turns
takes one call. Each line: `TOOL|<name>|<use>|<command>`. The built-in tool is `read-files`
(`<aos> read-files`): several files, line ranges or regex matches in one call, with
line numbers, under a 25k-character cap. Add the repo's own tools in `config.json`:

```json
"tools": {
  "read-files": { "run": ".agents/skills/pr-protocol/tools/read-files.py --max-chars 20000",
                  "use": "Read several files or line ranges in one call, with line numbers" },
  "test-reds":  { "run": "scripts/fleet/test-reds.sh", "use": "List failing tests by class" }
}
```

A repo entry replaces a built-in one whole; `null` turns one off. `run` is a command from the repo root, and a tool
prints its full usage with `--help`. `aos setup check` notes a repo tool whose `run` names no file. The key is
top-level: an older checkout ignores it.

## Write the policy docs

Policy docs hold the repo's choices; a policy rule replaces the skill default; a script refusal still wins.

1. Copy `references/templates/*.md` to `.aos-pr-skills/policy/`. A repo that keeps its docs elsewhere copies each
   template to the path its key names ("Map the doc tokens").
2. Keep every heading. Replace "None: skip this step." with numbered rules where the repo has some; cite, never copy.
3. Give {{AOS_DOC_TESTING}} a "Test economy" section. To make some PRs lighter, map each review class and
   priority to a test plan there, and to a row in {{AOS_DOC_PR_REVIEW}}, "Review depth" ([The PR plan](../SKILL.md#the-pr-plan)).
4. Point the issue doc at {{AOS_DOC_PR_ISSUES}} and the testing doc at {{AOS_DOC_PR_MERGE}}, "Merge economy".

## Map the doc tokens

The upstream skills cite a repo doc as a token, `{{AOS_DOC_<NAME>}}`, which is the exact key in
`.aos-pr-skills/config/pr-skills.env`. `aos skills update` renders each token to the key's path when it
installs or updates the skills. So the installed skills name real paths, and an agent does no lookup.

- Set `AOS_DOC_<NAME>="<path>"` in `pr-skills.env`, relative to the repo root. A **section key** may name a section:
  `AOS_DOC_WORKTREES="docs/DEVELOPMENT.md#Worktrees"` renders as the path in backticks, a comma, and the section
  in quotes.
- A **file key** must name a file. The skills write its section names after it. `check` refuses a `#Section` on it.
- A key that is not set uses its default: `.aos-pr-skills/policy/<name>.md`, the key's suffix in lower case with
  dashes. `AOS_DOC_AGENTS` defaults to `AGENTS.md`. A key added upstream renders by this rule and never stops an
  update.
- Migration `0002-doc-tokens` pins the old paths of a repo that has them, so the repo keeps its layout. It pins
  each section key (`docs/DEVELOPMENT.md#Worktrees` and the others) when `docs/DEVELOPMENT.md` exists, with or
  without that heading. A missing heading then makes `check` print `REF|missing|<key>|<path>#<section>` right
  after the upgrade: add the heading (with "None: skip this step."), or point the key at another file.

| key | kind | default | the old path that `0002-doc-tokens` pins |
| :--- | :--- | :--- | :--- |
| `AOS_DOC_TESTING` | file | `.aos-pr-skills/policy/testing.md` | `docs/agents/testing.md` |
| `AOS_DOC_ISSUE_TRACKER` | file | `.aos-pr-skills/policy/issue-tracker.md` | `docs/agents/issue-tracker.md` |
| `AOS_DOC_PR_IMPROVE` | file | `.aos-pr-skills/policy/pr-improve.md` | `docs/agents/pr-improve.md` |
| `AOS_DOC_PR_ISSUES` | file | `.aos-pr-skills/policy/pr-issues.md` | `docs/agents/pr-issues.md` |
| `AOS_DOC_PR_MERGE` | file | `.aos-pr-skills/policy/pr-merge.md` | `docs/agents/pr-merge.md` |
| `AOS_DOC_PR_REVIEW` | file | `.aos-pr-skills/policy/pr-review.md` | `docs/agents/pr-review.md` |
| `AOS_DOC_PR_SEATS` | file | `.aos-pr-skills/policy/pr-seats.md` | `docs/agents/pr-seats.md` |
| `AOS_DOC_PR_SECURITY` | file | `.aos-pr-skills/policy/pr-security.md` | `docs/agents/pr-security.md` |
| `AOS_DOC_DOMAIN` | file | `.aos-pr-skills/policy/domain.md` | `docs/agents/domain.md` |
| `AOS_DOC_AGENTS` | file | `AGENTS.md` | `AGENTS.md`: the default, so `0002-doc-tokens` writes no pin |
| `AOS_DOC_DEVELOPMENT` | file | `.aos-pr-skills/policy/development.md` | `docs/DEVELOPMENT.md` |
| `AOS_DOC_WORKTREES` | section | `.aos-pr-skills/policy/worktrees.md` | `docs/DEVELOPMENT.md#Worktrees` |
| `AOS_DOC_TREES` | section | `.aos-pr-skills/policy/trees.md` | `docs/DEVELOPMENT.md#Trees` |
| `AOS_DOC_REVIEW_FOCUS` | section | `.aos-pr-skills/policy/review-focus.md` | `docs/DEVELOPMENT.md#Review focus` |
| `AOS_DOC_VERSIONS` | section | `.aos-pr-skills/policy/versions.md` | `docs/DEVELOPMENT.md#Versions` |
| `AOS_DOC_DOCS_ONLY_PRS` | section | `.aos-pr-skills/policy/docs-only-prs.md` | `docs/DEVELOPMENT.md#Docs-only PRs` |

After a change to a key, run `aos skills update render`. It merges the new paths into the installed skills, as an
update does. `check` prints `TOKEN|stale|<key>|run aos-skills-update.py render` until then.

## Write the docs the skills cite

Give the file each key names the headings below (`—` = the whole file, or the section a section key names).
With nothing to say, keep the heading and write "None: skip this step." `test_pr_protocol_core.py` checks that every
token in the skills has a row, that every row has a token, and that every row's heading exists.

| key | section | what it holds |
| :--- | :--- | :--- |
| `AOS_DOC_AGENTS` | — | the rules every role needs; the council models for a name |
| `AOS_DOC_DEVELOPMENT` | — | the repo's policies; the entry after AGENTS.md |
| `AOS_DOC_WORKTREES` | — | cutting a tree, a detached reviewer's tree, reaping |
| `AOS_DOC_TREES` | — | the top-level trees a sweep covers |
| `AOS_DOC_DOCS_ONLY_PRS` | — | PRs that land with no suite, or sign off with no rounds |
| `AOS_DOC_VERSIONS` | — | how the merger reports and bumps versions, and any checks before the bump |
| `AOS_DOC_REVIEW_FOCUS` | — | what counts as a defect, and what is left to the operator |
| `AOS_DOC_TESTING` | — | every test command and rule |
| `AOS_DOC_TESTING` | Which command | which command runs which suite |
| `AOS_DOC_TESTING` | Running a suite | running a suite, worker count, watching a live run |
| `AOS_DOC_TESTING` | Checks before a push | a seat's checks before each push |
| `AOS_DOC_TESTING` | Full suite and merge gates | the full suite, and the gates a signoff may require |
| `AOS_DOC_TESTING` | Reporting a run | quoting a run; finding a red run's failing tests |
| `AOS_DOC_TESTING` | Test tiers | which tier a new test goes in |
| `AOS_DOC_TESTING` | Coverage | proving a test fails; the mutation tool |
| `AOS_DOC_TESTING` | Move and rename PRs | proving a test-moving PR conserves the collection |
| `AOS_DOC_TESTING` | Scratchpad | how seats name their scratch files |
| `AOS_DOC_TESTING` | Test economy | targeted checks per push; each PR's test plan by class and priority |
| `AOS_DOC_ISSUE_TRACKER` | — | how to file and read issues |
| `AOS_DOC_ISSUE_TRACKER` | Labels | what each `.aos-pr-skills/config/pr-skills.env` label set means |
| `AOS_DOC_ISSUE_TRACKER` | The issue skills | the triage, design-sweep and spec skills |
| `AOS_DOC_ISSUE_TRACKER` | Backlog files | files of deferred ideas, promoted to an issue when scheduled |
| `AOS_DOC_PR_ISSUES` | — | the repo's issue policy: filing, superseding, PR cuts |
| `AOS_DOC_PR_ISSUES` | Who files | who may file, and how a filer tells a live director |
| `AOS_DOC_PR_ISSUES` | Parent issues | how a build issue names its design or umbrella parent, and who closes the parent |
| `AOS_DOC_PR_ISSUES` | Superseding issues | a director replacing small issues with one batch issue |
| `AOS_DOC_PR_ISSUES` | Batching and PR cuts | issues per PR, size target, large waves, cut order, when a ready PR lands |
| `AOS_DOC_PR_REVIEW` | — | how deep the repo reviews each PR |
| `AOS_DOC_PR_REVIEW` | Review classes | which changed files make a PR security, performance, standard or docs |
| `AOS_DOC_PR_REVIEW` | Review depth | rounds, reads and cold read per review class (and priority) |
| `AOS_DOC_PR_REVIEW` | Review speed | when a round gets one reader per area |
| `AOS_DOC_PR_REVIEW` | Arc security round | the security round over all an arc landed, run by the coordinator |
| `AOS_DOC_PR_MERGE` | — | the repo's merge policy |
| `AOS_DOC_PR_MERGE` | Merge economy | when a signed-off PR merges as is; wave size; gating main; a red gate |
| `AOS_DOC_PR_MERGE` | Merge turn | the merge turn: who takes it, who orders, when it frees |
| `AOS_DOC_PR_SEATS` | — | the repo's rules for the long-running seats |
| `AOS_DOC_PR_IMPROVE` | — | what pr-skills-improve reads and may change |
| `AOS_DOC_PR_IMPROVE` | Reports to read | reports read beyond the session and analyze reports |
| `AOS_DOC_PR_IMPROVE` | Scope | files the improver may change; the rest becomes an issue |
| `AOS_DOC_PR_IMPROVE` | Sync | where a pr-\* skill change is synced (another repo's issue), or none |
| `AOS_DOC_PR_IMPROVE` | Hot fixes | broken steps the improver fixes and merges, not drafts |
| `AOS_DOC_PR_SEATS` | Compaction | when a seat resets context; when a coordinator starts a fresh implementer |
| `AOS_DOC_PR_SEATS` | Seats at once | how many implementers may build while suites run on this machine |
| `AOS_DOC_PR_SECURITY` | — | the repo's facts for a security review (pr-security-review) |
| `AOS_DOC_PR_SECURITY` | The system | the line every slice brief uses to name the system |
| `AOS_DOC_PR_SECURITY` | Contract docs | docs whose promises the code must keep, and sections to read |
| `AOS_DOC_PR_SECURITY` | Reports | report location, naming, index, baseline |
| `AOS_DOC_PR_SECURITY` | Code search | the code-search command the lead and slice briefs name |
| `AOS_DOC_PR_SECURITY` | Slices | slices, the lead's own reads, the apps variant |
| `AOS_DOC_PR_SECURITY` | Checklist | each slice's questions, by numbered section |
| `AOS_DOC_PR_SECURITY` | Where this repo breaks | the defect shapes earlier reviews found |
| `AOS_DOC_DOMAIN` | The design record | where specs, contracts, gates and rejected alternatives live |

## Point AGENTS.md at them

Include this routing block in the consumer's AGENTS.md. Replace conflicting old
dispatch instructions. Keep it visible at startup since some harnesses list only
skill names and paths. Preserve unrelated project guidance.

```markdown
For repo work choose the first skill by intent.
- Current status, blockers, board, handoff, advice or planning → pr-assistant, even during a pause.
- One user-requested change, PR review or merge → pr-work-on-issue.
- Explicit T3 fleet operation → pr-director. Standalone queue or assigned lane → pr-coordinator.
- Historical metrics or dashboard → pr-report.
- Use pr-owner, pr-implementer, pr-reviewer and pr-merger only on explicit seat assignments.
```

1. Read order: {{AOS_DOC_AGENTS}}, the machine's local notes, {{AOS_DOC_DEVELOPMENT}}, the skill.
2. For every session that opens or merges a PR: run `aos protocol <role>` and read its output:
   the required reads, the runbook last.

## Optional operational activity

Leave capture off unless the operator requests it. Upgrade participating writers together.
Use [Fleet activity](activity.md) for activation, readers, analysis, retention and recovery.
This local SQLite log works without a collector. Keep existing messages and wakes.

## Shadow telemetry

This opt-in needs no hook. Leave it unset for normal operation. Set `AOS_TELEMETRY="shadow"` in
`pr-skills.env`, or in `pr-skills.local.env` for one machine. Empty or `off` is off. Any other value is off and
warns. Each checkout must use the same local fleet authority.
Keep the state directory private. The scripts append starts, ends, verified tags and confirmed merges
to `events.sqlite` beside the fleet snapshot. They do not start a collector or change a board cursor.
A write failure can lose an observation. Check stderr. Never repeat a successful Git or forge action.

For a staged commit, run `aos events commit PR -m MESSAGE` from the assigned
checkout. Resolve the script from this skill directory. Keep the usual tests and Git hooks. The only
public addition is the `AOS-Seat-Session` trailer. To retry evidence on the same execution, use
`record PR FULL_SHA`. For a separate merge path, the landing seat can run `confirm PR METHOD` with
`merge`, `squash` or `rebase`. Supply the method actually used. The script verifies the forge result.

pr-telemetry collects from the primary machine. It reads this repository through the fleet adapter
`scripts/pr-telemetry-fleet.py` and its own config, `.aos-pr-skills/config/pr-telemetry.json`.
pr-telemetry owns that file. Collection reads settings from the files only, so keep `AOS_TELEMETRY`,
`AOS_DIR`, `AOS_MACHINE_ALIAS`, `AOS_FLEET_ID` and `AOS_REPOSITORY` in the settings files of the primary
checkout, not in exports. `AOS_MACHINE_ALIAS` must equal the fleet's primary alias.

1. Install pr-telemetry on the primary machine. If it is not on `PATH`, set `AOS_TELEMETRY_BIN` to its
   absolute path in `pr-skills.local.env`.
2. Run `pr-telemetry init --repo <primary checkout>` once. Commit `pr-telemetry.json`.
3. Run `aos telemetry register` from the primary checkout.
   Fix every `TELEMETRY|warn|` line it prints. It refuses while `AOS_PR_SKILLS_ENV` is set.
   `aos skills update run` and `aos seats init` repeat the registration, best effort.

pr-telemetry runs the adapter only if its path check passes. You must own the adapter file, its
directory and every `*.py` file in that directory. Group and others must not have write access to them.
Otherwise registration prints `TELEMETRY|warn|register|adapter_path_invalid` and exits 1. Collection also
stops. The next line, `TELEMETRY|detail|adapter_path_invalid|<reason>|<path>`, names the first path that
fails. `<path>` is relative to the primary checkout. `mode` means group or others can write it. `owner`
means another user owns it. `unknown` means pr-skills cannot name the path. Then check that the adapter
file in `pr-telemetry.json` exists in the checkout.

For the default adapter, stay in the consumer's primary checkout. Stop writers. Set `PR_SKILLS`
to the absolute path of a separate trusted pr-skills checkout at the released tag in the lock. Use that
copy because the installed updater imports helpers from the directory under inspection before it can
verify them. The updater refreshes the upstream cache. Check custom adapters separately.

1. Set `UPDATER="$PR_SKILLS/skills/pr-protocol/scripts/aos-skills-update.py"`.
   Run `python3 -I "$UPDATER" adapter`. It leaves installed files unchanged. Exit 0 prints
   `DONE|adapter state=ok`. Exit 1 prints `ADAPTER|mode|<path>|<mode>` for each path group or others can
   write, or `ADAPTER|refused|<reason>|<path>`. Exit 2 is a broken read, such as no lock.
2. For `owner`, stop. Do not change the owner. Ask the machine owner. Run telemetry as the user who owns
   the checkout.
3. For another refusal, stop. `link`, `hardlink`, `type`, `unexpected`, `changed`, `missing` and `release` mean
   the directory or its `*.py` files differ from the locked release. Inspect the path. Restore the release
   content before a repair. `python3 -I "$UPDATER" check` lists local edits.
4. For `mode` only, run `python3 -I "$UPDATER" adapter --repair`. It verifies every path first.
   It reads the files through no link, and it compares each one with the lock and the locked release.
   If validation passes, it removes only group and other write access from the `scripts/` directory
   and its direct `*.py` files. It keeps the owner, the execute bits, the contents and machine settings.
   An I/O error or concurrent edit during repair may leave some modes changed.
   Check again after resolving the cause. A second clean run prints `DONE|adapter state=ok`.
5. Run `aos telemetry register` again. Repeat until it prints
   `TELEMETRY|registered|active|` or a different warning.

Do not change the umask. Checks and updates never change these modes. Only `adapter --repair` does.

Git writes files with the umask. Under umask 002, Git gives a new or changed file mode 664 and a new
directory mode 775. A later pull, merge, checkout or skills update in that directory can fail the check
again. Collection then stops. Run the check and repair above after each, then register again.

For reports, run `aos telemetry capabilities` and then `health`. Use the same command
with `usage`, `coverage`, `activity`, `execution`, `seat` or `lineage` and API 1 query arguments.
Exit 1 means disabled. Exit 2 means unavailable. Read coverage on a partial result. Never use missing
usage as zero. To stop, set `AOS_TELEMETRY="off"` and run `pr-telemetry unregister --config <absolute path of
pr-telemetry.json>`. Keep the outbox for replay.
