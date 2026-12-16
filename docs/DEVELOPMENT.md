# Developing pr-skills

This guide is for work on the upstream repository. For a consumer install or upgrade, follow the
[install guide](../skills/pr-protocol/references/install.md).

## Choose the change path

- **Bug fix or small feature.** Work on a branch and open an implementation PR directly. Link the
  issue if one exists. Include the failure, the expected behavior and the test that proves the fix.
- **New feature or design change.** Find the issue or file one. Open a separate spec PR. Get the
  design reviewed, mark it Accepted and merge it before implementing in a new PR. Link the issue and
  accepted spec in the implementation PR. Keep the issue open until the work it tracks is done.
- **Documentation.** Correct current guidance directly. Preserve the historical record in specs.

Keep the scope of a PR easy to review. Use the user’s instructions about approval and who merges.

## Write a spec

Use `docs/specs/YYYY-MM-DD-short-name.md`. Follow the [Batch 1.1 example](specs/2026-12-11-token-efficiency-batch-1-1.md).
Start with these three fields in this order. Use a single Tag line even if the work spans several tags.

```md
# Feature name

**Status:** Draft

**Issues:** #123 (tracking), #124 (specific change).

**Tag:** vX.Y.Z

## Summary
```

Name the target release or use `Unscheduled`. Explain the problem, evidence, proposed behavior,
alternatives that matter, failure handling and acceptance tests. Cover compatibility, migrations and
rollout when relevant. A spec’s Draft status is independent of GitHub’s draft PR setting.

1. Open with **Draft**. Resolve review findings on the PR. Get explicit sign-off on the design.
2. Change the status to **Accepted** in that PR before merge. A status-only commit needs no new design
   review. Recheck substantive edits. Wait for required checks on the final commit.
3. When another accepted design replaces this one, change the old header to **Superseded** and link
   directly to the replacement, for example `**Status:** Superseded by [New design](date-new-design.md)`.
   If only part changes, identify the affected scope in the new spec. Keep the old decision Accepted
   unless the design as a whole has been replaced.

Specs record decisions at a point in time. Accepted means the design was agreed. It does not promise
that every part shipped. Preserve the original rationale, examples, paths and target tag. Generally
edit a merged spec only to record acceptance or supersession. Track progress in issues and PRs.
Keep current behavior in the skills, references, tests, changelog and migration instructions.

## Keep a T3 thread open across PRs

Link each PR to the working thread as soon as it exists. Verify the link after creation. If another PR
in the same effort will follow, **open and link its draft before merging the last linked PR**.
T3 can automatically settle the thread when its last linked PR merges. A mention in a PR body
does not create a T3 link.

For a spec handoff, a draft with a scope note is enough. Start implementation after the accepted spec
merges. Update the draft against the merged base and remove any temporary note. For a hand merge,
link the next draft before telling the user the current PR is ready. If no PR follows, let the thread
settle normally.

## Review and merge

Unless the user directs otherwise, ask a subagent or independent reviewer to review every spec and
non-trivial implementation. Prefer a second provider for an independent perspective, such as Opus
reviewing Astra’s work. **Get user confirmation before using another provider** to protect quota.
Without that permission, use a same-provider reviewer or the designated human reviewer.

- **Author.** Put the scope, issue and spec links, test evidence and remaining risks in the PR body.
  Include a short signature such as `Implemented by gpt-6.3-astra (medium)` or `Drafted by …`.
  Give the reviewer the PR link, head commit, acceptance criteria and relevant checks.
- **Reviewer.** Read the diff against the base. For a spec, check the decisions, missing cases and
  testability. For code, check behavior, regressions, compatibility and tests. Post the review on
  the PR. Identify the reviewed head, separate blockers from suggestions and state the verdict.
  Give a file, impact and concrete fix for each blocker. Include what you verified and any gaps.
  Sign with the actual model and effort, for example `Reviewed by opus (high) on abc1234`.
  Use `unknown` for unavailable details. Never publish private machine, account or session IDs.
- **Follow-up.** The author monitors checks and reviews, fixes findings and replies with evidence.
  Explain disagreements. Request a recheck of material changes. The reviewer posts explicit sign-off
  on the PR. A PR comment is sufficient when the shared account cannot submit a formal review.
- **Merge.** The author normally merges after reviewer sign-off, resolution of blockers and passing
  required checks. Check the T3 handoff first. If the user reserves the merge, leave the PR open
  and report its readiness. Do not treat green CI alone as review approval.

These are ordinary PR comments and reviews. No fleet roles, tags or automation are needed.

## Repository layout and implementation

Read [pr-skills.json](../pr-skills.json) for the distribution and migration roots. Resolve them with
`python3 scripts/layout.py skills` and `python3 scripts/layout.py migrations` (#181).

- `skills/pr-*/` holds the installed roles. `skills/pr-protocol/` holds shared scripts, references
  and role tests. Reserve upstream `.agents/skills/` for development skills.
- [Migrations](../migrations/README.md) and their tests stay upstream. Keep each transition contained.
- Do not run `pr-work-on-issue`, the board or `pr-merge-land.sh` against this repo. Use disposable
  consumer fixtures for fleet behavior.
- External consumers call only adapter scripts. An adapter is one file with an `--api N` flag and fixture
  tests. Adapters are the only pr-skills files with a stability promise. Core scripts can change freely.
  `scripts/pr-telemetry-fleet.py` serves pr-telemetry; its expected output is in
  `tests/fixtures/telemetry-fleet/v1/`. `aos_telemetry.py` is the only file that calls pr-telemetry (#197).
- Decide script outcomes by exit code. Zero continues, 1 means STOP or refusal, 2 means INSTRUMENT
  (a broken read). Never branch on output prose. Update every current caller and reference when
  changing a flag or output line. Search the distribution for the old contract.

## Write skills and references

Start with the upstream [writing-skills](../.agents/skills/writing-skills/SKILL.md) workflow.

Use short sentences and one idea per sentence, close to ASD-STE100. Never cite PRs or issues in
skills or references. Put the history in commits and PR descriptions. Use placeholders for work identifiers.
Resolve scripts from the skill directory and Markdown links from the file that contains them. Check `test_skill_paths.py`.

Follow the [doc token rules](../CONTRIBUTING.md#cite-a-repo-doc-with-a-token). A skill cites
a consumer document with a standalone token such as {{AOS_DOC_TESTING}}, "Which command".
Use tokens only in Markdown, never in backticks, never in a code block with a language (shell,
Python, JSON…); a plain fence that holds a prose template may hold tokens. Scripts use `aos_env.doc`
or `aos_doc` in `lib/aos-env.sh`. Add new keys to `aos_tokens.py`, both token tables in the install
guide and the policy templates. Check `test_doc_tokens.py` and `test_literal_refs.py`.

## Tests

For PRs and pushes to main, changes confined to `docs/`, CHANGELOG.md, MIGRATION.md, LICENSE
and CLAUDE.md skip lint and tests. If these changes also include README.md, AGENTS.md or
CONTRIBUTING.md, or only those guides change, run just the doc-token guide checks.
Any other path triggers full CI. Keep the required tests check enabled for all three cases.

The [portable checks](../.github/workflows/portable-locks.yml) run `test_portable_locks.py` and
`test_platform_checks.py` on macOS and Windows. Those files start no Bash script or shell stub.
Linux reads processes from `/proc`. On other systems, the checks expect an unverified record.
Add a module path to the workflow's path list when one of those files starts to depend on it.

Give each behavior change a regression test that fails without the change. Drive real scripts with
fake dependencies such as `gh`. Extend fixtures such as `skills/pr-protocol/tests/merge_land_harness.py`
instead of mocking inside the script. Upstream runs exclude tests marked `consumer`.

Use [scripts/test.sh](../scripts/test.sh) on the shared dev box. Run focused tests while editing.
Run the heavy suite once when done. The remote shard checks out the commit, so push the tested head.

```sh
scripts/test.sh test-file skills/pr-protocol/tests/test_board.py -k watch
scripts/test.sh test
```

Pass one or more repo-relative paths and optional pytest arguments to `test-file`. The broker admits
work by load. The file suite uses two local CPUs. The full suite normally uses a four-CPU remote
shard on devops2, with a local lease when available. Add new test directories
to [.test-broker.json](../.test-broker.json). Keep `.test-broker/remote.sh` and `test_test_broker.py` in sync.

- Exit 75 means busy. Nothing ran. Do other work and retry at the advised time.
- Exit 76 means the broker advised against the run. Nothing ran. Read its advice. Cite a matching
  earlier pass or narrow the selection as directed.
- Otherwise use pytest’s exit code. Exit 0 means the tests passed. Never bypass admission with `--here` or
  `TEST_BROKER_OFF`. Avoid parallel unleased runs. The wrapper runs directly in CI or when the
  broker is unavailable. Consult [CI](../.github/workflows/ci.yml) and the wrapper for the exact command.

Run lint and formatting checks before pushing code. Ruff uses 120 columns and preserves quotes.

```sh
uvx ruff check skills migrations scripts/layout.py benchmarks benchmarks/bench
uvx ruff format --check skills migrations scripts/layout.py benchmarks benchmarks/bench
```

## Benchmarks

The [benchmark design](specs/2026-12-14-skill-benchmarks.md) separates offline tests from
live evidence. The offline runner requires Python 3.10+ on Linux or macOS.

### Offline checks

Run gates during editing. Commit the candidate before planning. Fetch missing release refs separately.

```sh
benchmarks/bench gates
benchmarks/bench plan --release v0.6.0 --compare v0.5.1 HEAD --preset smoke
benchmarks/bench plan --profiles astra --suite compliance --skill pr-implementer --reps 3
benchmarks/bench report PLAN
benchmarks/bench replay PLAN --evidence EVENTS.json
benchmarks/bench probe-harness --profiles astra,opus,hydrogen > HARNESS.json
benchmarks/bench replay-tools HARNESS.json
```

Use the printed directory for PLAN. See [profiles and replay](../benchmarks/README.md).
Gates run through test-broker. Plans and replay need neither a model nor pr-telemetry.

### Live runs

Use the [Codex smoke procedure](../benchmarks/README.md#codex-smoke) for the first live comparison.
For inbox decisions use the [multi-harness diagnostic](../benchmarks/README.md#inbox-decisions). Other plans stay offline. Ask for explicit user approval before any live harness
test, including baselines, smoke tests and retries. Present profiles, cases, repetitions, limits and
estimated usage first. Offer the [T3 choice card](../benchmarks/README.md#live-approval)
for one run or a session covering the named plans. Provider review permission does not authorize a benchmark.

### Release evidence

Record tested profiles, skipped cases and known gaps. Offline replay gives no live coverage.
For v0.6.0, discuss benchmark results with the owner before cutting the release.

## Keep a patch line open

When the next release needs several PRs, keep `main` ready for patches until promotion.
For example, while v0.8.x is live, start `next/0.9` from the current `origin/main`.

1. Send fixes that apply to v0.8.x to `main`. Use the next patch section in both release
   files. Cut a patch from main with the usual release procedure when needed.
2. Branch features and specs from `next/0.9`. Set that branch as each PR's base.
   Use the v0.9.0 sections there. Link a draft promotion PR from `next/0.9` to `main`
   after the first change. Track issues until promotion. GitHub closes linked issues
   automatically only on the default branch.
3. Bring main forward into the integration branch after patches and before promotion.
   Fast-forward when possible. Otherwise merge main on a sync branch and open a PR
   into `next/0.9`. Keep both release histories in version order. Avoid duplicate
   commits from cherry-picks. Never rebase a shared integration branch.
4. Test candidates in disposable fixtures using local tags. Never push a candidate
   `v*` tag. A pushed tag triggers publication. Consumers install only released tags.
5. Before promotion, reconcile any unreleased patch notes. If those fixes will ship
   first in v0.9.0, fold their notes and actions into that release. Verify the upgrade
   from the last published patch. Mark the promotion PR ready, review the combined
   diff and wait for CI. Merge with a merge commit to preserve ancestry. Cut the
   release from main and retire the integration branch after verification.

## Release

Before tagging v0.9.0, follow the [upgrade rehearsal](upgrade-0.9.md) on the committed
candidate with the v0.8.3 tag available. Record both SHAs and each result.

1. Record changes as they land under `## vX.Y.Z — unreleased` in [CHANGELOG.md](../CHANGELOG.md)
   and `## vX.Y.Z` in [MIGRATION.md](../MIGRATION.md) (#88). Write for updating agents.
   Use `### Breaking`, `### Interface` or `### Fixed`. Cite each issue. Include new commands,
   flags, keys and output lines. Write one action per migration line with `auto:` or `manual:`.
   The updater prints the intervening sections during plan and run.
2. Breaking changes or new config keys require a minor bump. Fixes alone use a patch. The release PR
   replaces `unreleased` with the tag date. Check the release evidence and get any required owner
   approval. Merge after review and CI.
3. On the verified release commit on main, create an annotated tag with a one-line message such as
   `git tag -a vX.Y.Z -m "vX.Y.Z: <summary> (#<issues>)"`. Push only that tag with `git push origin vX.Y.Z`.
   Never move tags. Fixes after release require a new version. There is no version file.
4. Verify the [release workflow](../.github/workflows/release.yml) published the GitHub release.
   [release-notes.sh](../.github/scripts/release-notes.sh) reads the dated changelog section and adds
   commits and a compare link. Missing or unreleased sections fail the build.
5. Update consumers from the tag with `aos-skills-update.py run vX.Y.Z` following the install guide
   and upgrade index. Use the v0.4.0 bootstrap for v0.1.x and the one-time v0.6.0 installer for v0.5.x.

## Operational event log

Use disposable consumer fixtures for the [operational event log](specs/2026-12-15-operational-event-log.md).
Exercise capture with shadow telemetry both enabled and disabled. Keep the companion outbox independent.
Do not activate capture in a live repository during development.
