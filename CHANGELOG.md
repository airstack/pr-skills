# Changelog

What each tag changes, for the agent that updates a target repo. One section per tag, newest first.
`aos-skills-update.py plan` and `run` print the sections after the repo's tag, up to the new one. `MIGRATION.md` says
what the repo must do. The release page of a tag is its section here (AGENTS.md, "Release").

## v0.2.0 — unreleased

### Breaking

- Config moved to `.aos-pr-skills/`: `config/pr-skills.env`, `config/pr-skills.lock`, and `state/` for what the fleet
  writes (default of `AOS_DIR`, was `.aos/`). Migration `0001-config-dir` moves it. Runtime code reads only the new
  paths. (#86)
- Skills cite repo docs as `{{AOS_DOC_<NAME>}}` tokens. The update tool renders each to the path in its key, else
  to `.aos-pr-skills/policy/<name>.md`. Migration `0002-doc-tokens` pins the old paths. (#87)
- `aos-skills-update.py` takes subcommands. The flags `--tag`, `--base`, `--check`, `--render` and `--unrender` are
  gone, with no aliases. (#88)
- `pr-protocol/references/harness.md` is gone. Its tool rules moved to the runbook pieces in `pr-protocol/runtime/`.
  The rest moved to pr-protocol `SKILL.md`. (#89)
- `AOS_HEAVY_RECIPES` is a comma-separated list of whole-suite commands, each given as its leading words
  (`make test, npm run test:all`). It was a space-separated list of `just` recipes. The default is empty. (#93)
- The skills name no consumer-repo command. `worktree-size.sh`, `t3-thread.py done` and the `pr-merge-land.sh` reap
  run the repo's `AOS_PRUNE_WORKTREES_CMD`, and no longer name `just prune-worktrees`. (#93)

### Interface

- New: `aos-skills-migrate.py [--repo|--machine]`, with `MIGRATE|applied|`, `MIGRATE|none`, `MIGRATE|refused|` and
  `MIGRATE|error|` lines. Migrations live in `pr-protocol/migrations/`. (#86)
- New `check` lines: `MIGRATE|pending|<id>|repo|…` (#86); `REF|missing|`, `TOKEN|unrendered|`, `TOKEN|stale|`,
  `TOKEN|refused|`, and `CONFLICT|path=<path> state=markers line=<n>` for a file with conflict markers; `unrender`
  refuses such a file (#87).
- New: `aos-skills-update.py plan|run|check|render|unrender|bootstrap`, and `preview|merge`, the built-in steps of
  `run`. New lines: `FROM|`, `TO|`, `CHANGELOG|`, `MIGRATION|`, `RUN|`, `STEP|`, `RESULT|`, `PREVIEW|`. (#88)
- New optional keys: `AOS_SKILLS_PREVIEW_CMD`, `AOS_SKILLS_UPDATE_CMD`, `AOS_SKILLS_VERIFY_CMD`, with `{tag}`. (#88)
- New: `CHANGELOG.md` and `MIGRATION.md` in the upstream repo root. (#88)
- New: skills name operations as `OP|<name>`. `aos-read-protocol.py` writes one runbook file per role, harness and
  runtime, and prints `RUNTIME|` first, then `ROLE|unsupported|<role>|<why>` where a runtime cannot serve a role.
  It accepts `--launched-by <role>`. `AOS_RUNTIME` and `AOS_T3` override the detection. (#89)
- New optional key `AOS_PRUNE_WORKTREES_CMD`: the repo's prune command. It takes `--dry-run`, `--root <dir>` and
  `--pr <n>`, and ends with `PRUNE-WORKTREES|pruned=<n>|kept=<n>`. `t3-thread.py done` prints `PRUNE|<fields>` from
  it. (#93)
- New optional key `AOS_TEST_USAGE_CMD`: the test-run usage section of pr-session-analyze. It is called as
  `<cmd> --days <n> --repo <owner/repo>` and prints JSON. (#93)
- Planned for this tag, not yet built: `aos-models.py pick|explain|approve|avoid|mark-failed`, `aos-setup.py check`,
  the `/pr-setup` and `/pr-setup-machine` skills, `config.json` and `config.local.json`, the output prefixes `PICK|`,
  `GAP|`, `SETUP|` and `NOTE|`, and the optional keys `AOS_APPROVAL_UNTIL`, `AOS_MACHINE_STALE_DAYS` and
  `AOS_QUOTA_RETRY`. (#90) Reads start through `aos-models.py pick`. (#91)

### Fixed

- None in this tag.
