# Developing pr-skills

This guide is for work on the upstream repository. For a consumer install or upgrade, follow the
[install guide](../skills/pr-protocol/setup/install.md).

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

## Repository layout

- `aos/core` holds authority, delivery, transactions and diagnostic history.
- `aos/plugins` owns domain operations. Use the [CLI guide](commands.md) and [contracts](contracts.md).
- `skills/pr-*` holds role guides and private reporting tools. The installed runtime lives under
  `.aos-pr-skills/runtime`. Use the checkout launcher from the consumer root.
- `scripts/` holds package builders, upgrade tooling and offline rehearsal drivers.
  Migrations stay upstream. Keep historical migrations with their original release documentation.
- `tests/` separates unit, integration and installation suites. Check the [test map](test-map.md)
  when moving a behavior from an older release.
- Use [writing-skills](../.agents/skills/writing-skills/SKILL.md) for installed procedures.
  Keep them short. Keep repo policy in config files and optional approved plugins.
  Check skill links, headings, examples, route names and options against the installed launcher.

## Tests

Use a fresh full clone with v0.8.5 available and run the following from its root.

```sh
uv sync --locked --python 3.14
scripts/test.sh test-file tests/integration/test_cli.py
scripts/test.sh test
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python scripts/rehearse.py --upstream .
```

The wrapper uses test-broker on shared development hosts. Push the current commit
for a remote run. Respect busy and duplicate-run responses. Never override a busy
decision. CI also checks the stopped-fleet rehearsal independently of the suites.
CI skips both for a change limited to `docs/`, root Markdown files and `LICENSE`.
Run the [boundary and performance probes](implementation.md) where supported.
Do not run a fleet against upstream. Use disposable, offline consumer fixtures.
Get explicit owner approval for live harnesses or tests that spend provider quota.

## Branches

Keep 0.8 fixes on main until the owner promotes `release/0.9.0`. Check for
new fixes before promotion and port their intent to the new implementation.
Use the previous `next/0.9` branch as historical design evidence only.

## Release

Before tagging v0.8.0, run `python3 scripts/rehearse-fleet.py` on the committed candidate
with the v0.7.2 tag available. Record all phases from the [cutover rehearsal](fleet-cutover.md).

For a fresh test installation, publish an annotated candidate such as `v0.9.0-rc.1` with its own dated changelog section. The workflow marks it as a prerelease and keeps the latest stable release unchanged. Before tagging stable, include all changes since the previous stable tag in the stable section, including breaking changes and migration steps from the candidates.

1. Record changes as they land under `## vX.Y.Z — unreleased` in [CHANGELOG.md](../CHANGELOG.md)
   and `## vX.Y.Z` in [MIGRATION.md](../MIGRATION.md) (#88). Write for updating agents.
   Use `### Breaking`, `### Interface` or `### Fixed`. Cite each issue. Include new commands,
   flags, keys and output lines. Write one action per migration line with `auto:` or `manual:`.
   Check migration guidance for each intervening release.
2. Breaking changes or new config keys require a minor bump. Fixes alone use a patch. The release PR
   replaces `unreleased` with the tag date. Check the release evidence and get any required owner
   approval. Merge after review and CI.
3. On the verified release commit on main, create an annotated tag with a one-line message such as
   `git tag -a vX.Y.Z -m "vX.Y.Z: <summary> (#<issues>)"`. Push only that tag with `git push origin vX.Y.Z`.
   Never move tags. Fixes after release require a new version. Keep pyproject.toml and uv.lock aligned with the release.
4. Verify the [release workflow](../.github/workflows/release.yml) published the GitHub release.
   [release-notes.sh](../.github/scripts/release-notes.sh) reads the dated changelog section and adds
   commits and a compare link. Missing or unreleased sections fail the build.
5. Follow the [tagged install guide](../skills/pr-protocol/setup/install.md) and [upgrade index](../migrations/README.md).
