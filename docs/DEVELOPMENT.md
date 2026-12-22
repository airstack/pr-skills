# Develop pr-skills

This guide is for work on this repository. To use pr-skills in your own repository, read the
[install guide](../guides/install.md).

## Set up

You need Linux, Git and Python 3.15. The code uses the standard library only, so there is nothing to install.
`gh`, `t3` and `test-broker` are optional. The tests use stand-ins for them.

```sh
git clone https://github.com/airstack/pr-skills.git
cd pr-skills
scripts/test.sh tests.test_docs
```

`.aos/aos` in this repository runs the source tree and reports version `0.10.0-dev`.
Never run agents or a fleet on this repository. Use a temporary repository with a temporary home:

```sh
export AIRSTACK_AOS_HOME="$(mktemp -d)/home"
cd "$(mktemp -d)" && git init -q
/path/to/pr-skills/.aos/aos project init --id demo --alias dev
```

## Layout

| Path | Content |
|---|---|
| `aos/` | The command line tool. See [Architecture](architecture.md). |
| `skills/pr-*/` | The role skills. `skills/pr-protocol/` holds the shared rules. |
| `guides/` | Documents that ship with each version, for `aos read aos:` |
| `migrations/` | Upgrade guides |
| `docs/` | Documentation for people |
| `tests/` | The offline test suite. T3 tests are in `aos/integrations/t3/tests/`. |
| `benchmarks/` | Offline load tests |
| `scripts/` | Installer, test runner and rehearsal |
| `.agents/skills/` | Skills for work on this repository only |

A release installs `aos/`, `skills/` and `guides/`. Everything else stays here. `pr-skills.json` exists only for
the 0.8 updater. It lets that updater find the migration guide and stop.

## Choose the change path

- **Fix or small feature.** Open a PR. Explain the failure and the expected behavior. Add a test that fails
  without the change.
- **New feature or design change.** Open an issue first and agree on the design there.
- **Documentation.** Correct it directly. Put each fact in one place and link to it.

Keep a PR small enough to review.

## Test

```sh
scripts/test.sh tests.test_delivery         # one module, class or test, by its unittest name
scripts/test.sh                           # the full suite
scripts/rehearse.sh                       # install, upgrade and roll back in a temporary repository
```

- Run focused tests while you work. Run the full suite once before you ask for review.
- Tests are offline. Never add a test that needs an account, a network or a model.
- Keep real transcripts, account names, session IDs and private paths out of fixtures.
- On a shared host with `test-broker`, the script asks it for permission. Exit 75 means that the host is busy and nothing
  ran. Exit 76 means that it advises against the run. Follow its text. `TEST_BROKER_OFF=1` is for hosts where the broker is broken.
- A test can fail with a `BUDGET` or `STATE_BUSY` error on a loaded host. Run that test again alone and report both results.

`uvx ruff check .` finds unused names and syntax errors. There is no enforced code format.

CI runs the full suite for each PR and each push to `main`. For a change to `docs/`, root Markdown files or `LICENSE` alone, it
runs the documentation tests.

### Load tests

```sh
scripts/load.sh cold
scripts/load.sh --quiet-host steady
scripts/load.sh burst-32
```

These profiles simulate up to 64 agents on temporary data. Each runs three times. Use them for changes to
transactions, waits or startup. With `--quiet-host`, a run stops if the one-minute load is 4 or more. Never commit the output.

### Live tests

Get explicit approval from the maintainer before you run a test that starts agents, uses a provider quota or
writes to GitHub.

## Write documentation and skills

- Use short sentences and active voice. Give one idea per sentence and one action per step.
- Explain a term where you first use it, or link to [Concepts](concepts.md).
- Follow [writing-skills](../.agents/skills/writing-skills/SKILL.md) when you change a skill.
- `tests.test_docs` checks links and commands in the documentation. `tests.test_skills` checks the skills.

## Review

- **Author.** Put the reason, the scope, the test results and the remaining risks in the PR.
- **Reviewer.** Read the diff against the base. Check behavior, compatibility and tests. Separate blockers from
  suggestions. Name the commit you reviewed.
- Resolve every blocker and wait for the `tests` check before you merge.

## Release

A pushed `v*` tag publishes a release. Nothing else does. A merge to `main` never releases.

1. Collect user-visible changes under `## vX.Y.Z — unreleased` in [CHANGELOG.md](../CHANGELOG.md). Put required actions
   under `## vX.Y.Z` in [MIGRATION.md](../MIGRATION.md).
2. Choose the version. A change of state schema or a breaking change needs a new minor version while the major version is 0.
   A fix needs a new patch version. Within a series, keep the state schema, settings and commands that installed
   skills use compatible in both directions. Say in each changelog section whether a repository change is needed.
3. For a breaking change, add `migrations/vX.Y.0/README.md`. Rehearse it on a temporary repository, including the rollback.
4. Run `scripts/test.sh` and `scripts/rehearse.sh` on the release commit.
5. Replace `unreleased` with the date. Merge this change and wait for CI.
6. Create an annotated tag on the merge commit and push only that tag:

   ```sh
   git tag -a vX.Y.Z -m "vX.Y.Z: <summary>"
   git push origin vX.Y.Z
   ```

7. Check that the [release workflow](../.github/workflows/release.yml) published the notes. It fails if the changelog
   section is missing or still says `unreleased`.
8. Install the tag into a temporary repository with the commands from the [README](../README.md#quick-start).

Tags never move. After a mistake, release a new version. A tag such as `v0.11.0-rc.1` publishes a pre-release and
does not become the latest release. It needs its own changelog section.
