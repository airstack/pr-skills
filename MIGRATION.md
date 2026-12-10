# Migration

What a target repo must do for each tag, for the agent that updates it. One section per tag, newest first. Each
line is `auto:` (a migration or the update tool does it) or `manual:` (the repo does it). `aos-skills-update.py
plan` and `run` print the sections after the repo's tag, up to the new one. `CHANGELOG.md` says what changed.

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
  `AOS_TEST_USAGE_CMD=".agents/skills/pr-session-analyze/scripts/test-broker-usage.py --runs --format aos-test-usage"`.
  Another tool prints the JSON contract in `pr-session-analyze/scripts/run_usage.py`. (#93)
- manual: update to this tag only after test-broker v2 (`test-broker-usage/2`) is installed on each machine that
  runs pr-session-analyze. With the v1 test-broker, the usage section prints `No data: … printed schema …`. (#110)
- manual, optional: the adapter line may drop `--format aos-test-usage`:
  `AOS_TEST_USAGE_CMD=".agents/skills/pr-session-analyze/scripts/test-broker-usage.py --runs"`. The adapter now
  passes test-broker's v2 output through, and it accepts and ignores `--format aos-test-usage`, so the old line
  keeps working. (#110)
- manual: a tool other than test-broker behind `AOS_TEST_USAGE_CMD` prints `schema: "test-broker-usage/2"` and the
  v2 fields that `run_usage.py` lists (install.md, "Give the repo its own scripts"). (#110)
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
