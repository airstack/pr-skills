# AGENTS.md

This repo is the upstream source of the pr-* agent skills: a fleet of AI agents that takes GitHub issues through
implement, review and merge. Other repos install the skills; this repo does not run them on itself.

## Install the skills into another repo

Follow `skills/pr-protocol/references/install.md`. The short form is in `README.md`. Install and update
only from a `v*` tag, never from `main`. The updater maps the tagged skills tree to consumer `.agents/skills/`. This file does not go to
the target repo, and the `AGENTS.md` the skills cite (`{{AOS_DOC_AGENTS}}`) is the target repo's own.

## Develop in this repo

- **Layout.** Read `pr-skills.json` for the skills and migrations roots. Reserve upstream `.agents/skills/` for development skills. `skills/pr-protocol/` holds the shared scripts, references and role tests. Upstream-only transitions and their tests live in migrations/. Each
  other `skills/pr-*/` is one role's skill.
- **Do not run the fleet here.** This repo has no `.aos-pr-skills/` directory, no policy docs and no fleet labels.
  Do not run `pr-work-on-issue`, the board, or `pr-merge-land.sh` against this repo. Fix bugs as ordinary code
  changes on a branch.
- **Tests.** Run them through `scripts/test.sh`. It sends the run through test-broker, which admits a run by the dev
  box's load. The dev box is shared: parallel `-n auto` runs from agents overload it.
  - `scripts/test.sh test`: the full suite, as CI runs it. It is heavy: run it once, when the change is done.
  - `scripts/test.sh test-file <path>... [pytest args]`: one or more test files or dirs, paths from the repo root.
    For example `scripts/test.sh test-file skills/pr-protocol/tests/test_board.py -k watch`.
  - **Exit 75** means busy: nothing ran. Do other work, then try again later (the message says when).
  - **Exit 76** means advised against: nothing ran. Read the advice it prints. It usually names an earlier pass of
    the same code, or tells you to run only the files your change touches.
  - Never pass `--here` to get past a busy or advised answer. Never set `TEST_BROKER_OFF` for it either.
  - Any other code is pytest's own: 0 passed.
  - `scripts/test.sh` runs the direct command by itself when `test-broker` is not on the `PATH`, or when `CI` or
    `TEST_BROKER_OFF` is set. CI runs the direct command (`.github/workflows/ci.yml`):
    `uv run --no-project --python 3.13 --with pytest --with pytest-xdist python -m pytest -q -n auto -p no:cacheprovider -m "not consumer" skills/pr-*/tests migrations/*/tests`.
    Run it by hand only when the broker is down.
  - `.test-broker.json` has two suites. `test` (heavy) runs on an ssh host (devops2) through test-broker, not on the
    dev box: one remote shard of 2 units (4 CPUs) runs `.test-broker/remote.sh`, which checks out the commit there
    and runs the CI pytest command with `-n $CIB_CPUS`. When no host is free, it runs here with a lease of 4 CPUs,
    or answers busy. `test-file` (2 CPUs) always runs here. pytest gets `-n $TEST_BROKER_CPUS` in place of
    `-n auto` for a run here. Add each new `pr-*/tests` or `migrations/*/tests` directory to the shard's args.
    `tests/test_test_broker.py` checks the config, the shard's dirs, remote.sh and the wrapper.
  - Tests marked `consumer` check a target repo's docs, so they are skipped here.
- **Lint:** `uvx ruff check skills migrations && uvx ruff format --check skills migrations` (`ruff.toml`: 120 columns, quotes kept).
- **Every behavior change gets a test** that fails without the change. Script tests drive the real script with
  fakes for `gh` and its helpers (for example `tests/merge_land_harness.py`). Extend those fakes; do not mock
  inside the script.
- **Scripts decide by exit code, never by matching text:** 0 goes on, 1 is STOP or a refusal, 2 is INSTRUMENT
  (a broken read). Keep that contract when you add a branch.
- **Paths in a skill's docs resolve from that skill's directory.** `tests/test_skill_paths.py` checks this.
- **Doc tokens (#87).** Skill Markdown cites a target repo's doc as a token, never as a literal path:
  `{{AOS_DOC_TESTING}}, "Which command"`. The token stands alone, never in backticks, and only in Markdown, never in
  scripts. In Markdown: never in a code block with a language (shell, Python, JSON…); a plain fence that holds a
  prose template may hold tokens. A script names a repo doc through `aos_env.doc` or `aos_doc` in
  `lib/aos-env.sh`, never by a literal path. A new key goes in `scripts/aos_tokens.py` (`KEYS`), in `install.md`
  ("Map the doc tokens", "Write the docs the skills cite") and gets a template. `tests/test_doc_tokens.py` and
  `tests/test_literal_refs.py` check this. To read a token by hand:

  > `{{AOS_DOC_X}}` means the path set for `AOS_DOC_X` in `.aos-pr-skills/config/pr-skills.env`. If the key is not set,
  > the path is `.aos-pr-skills/policy/<x>.md`. `<x>` is the key's suffix in lower case with dashes
  > (`AOS_DOC_ISSUE_TRACKER` → `issue-tracker.md`). One exception: `AOS_DOC_AGENTS` defaults to `AGENTS.md`.
- **Doc style:** short sentences, one idea each, close to ASD-STE100. Name the issue a rule comes from (`#38`).
- **Keep docs and code in step.** A change to a script's output line or flag updates every doc that cites it
  (`grep -rn` the line across `skills`).

## Release

1. A release PR adds the tag's sections to `CHANGELOG.md` and `MIGRATION.md` (#88). Both are written for agents. A
   change that lands before the release adds its lines under `## vX.Y.Z — unreleased` (CHANGELOG) and `## vX.Y.Z`
   (MIGRATION). The release PR writes the tag date in place of `unreleased`. `release-notes.sh` fails on a heading
   that still says `unreleased`.
   - `CHANGELOG.md`: `### Breaking`, `### Interface` (new commands, flags, keys, output lines) and `### Fixed`, with
     the issue of each line.
   - `MIGRATION.md`: one line per action, `auto:` (a migration does it) or `manual:` (the repo does it).
   - `aos-skills-update.py plan` and `run` print the sections between the repo's tag and the new one.
2. Merge the PR to `main` after its CI passes.
3. On `main`, tag with an annotated tag: `git tag -a vX.Y.Z -m "vX.Y.Z: <one-line summary> (#<issues>)"`, and
   push the tag. The tag message stays one line. There is no version file.
   `.github/workflows/release.yml` then makes the GitHub release page: the tag's `CHANGELOG.md` section, the
   commits since the previous `v*` tag (`.github/scripts/release-notes.sh`), and a compare link. It fails when the
   tag has no `CHANGELOG.md` section. Check that the page exists.
4. Tags never move. A fix after a tag is a new patch version. Pick the version from the CHANGELOG section: a tag
   with a `### Breaking` section, or with new config keys, is a minor bump (`v0.3.0` → `v0.4.0`). A tag with only
   `### Fixed` lines is a patch (`v0.4.0` → `v0.4.1`).
5. A target repo moves to the new tag with `aos-skills-update.py run vX.Y.Z` (`install.md`, "Update the skills").
   The first update from v0.1.x uses v0.4.0 bootstrap. See migrations/README.md.
