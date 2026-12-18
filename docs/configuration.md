# Configure the first checkout

**Scoped work since RC12.** Use [review rules](scoped-policy.md), [native settings](native.md) and [test publication](test-broker.md). No enrollment is needed for scoped commands. The managed fleet and manual CI settings below describe the older workflow. Scoped landing ignores `AOS_GENERATED_*` and `AOS_MERGE_*`. See the [cutover checklist](../migrations/v0.9.0/README.md#before-you-start) before retiring old checks.

Run the following commands in the consumer's primary checkout after applying
`setup init`. For a running 0.8.5 fleet, follow [migration](migration.md)
before starting a new authority.

## Shared files

Initialization creates missing starter files under `.aos-pr-skills/`.
It preserves existing files, including an existing ignore file. Review and
commit the shared files with the installed runtime and skills. The repository
owns its configuration. Later runtime updates leave these files alone.

| Path | Initial behavior |
| --- | --- |
| `config/pr-skills.env` | Use the repository's default branch, require green CI and keep unified watch off. |
| `config/config.json` | Use available top-tier models. Prefer a different vendor for the reviewer when an implementer choice exists for the same PR. |
| `config/pr-skills.json` | Use the bundled runtime. The ordered list of [repository plugins](extensions.md) starts empty. |
| `policy/pr-review.md` | Apply the built-in review minimums. |
| `policy/docs-only-prs.md` | Keep normal review requirements for documentation changes. |
| `config/.gitignore` | Exclude local inventory and machine settings. |

If the consumer ignores the whole `.aos-pr-skills/` directory, correct that
rule before committing. Keep only the machine files below private. Verify
both ignore rules **before** adding any machine data. Each command should
print the corresponding ignored path.

```sh
git check-ignore .aos-pr-skills/config/config.local.json
git check-ignore .aos-pr-skills/config/pr-skills.local.env
```

## Give the machine its own inventory

Create `.aos-pr-skills/config/config.local.json` in the primary checkout.
Linked worktrees share it. Use the actual local instance ID, driver and
approved model IDs. The example below uses illustrative IDs. Replace
`team` and every occurrence of `chosen`. Include only options supported
by that instance. Credentials stay with the provider.

```json
{
  "schema": 1,
  "catalog": {"chosen": {"vendor": "openai", "tier": "top"}},
  "instances": {"team": {"driver": "codex", "models": ["chosen"]}},
  "options": {"team/chosen": {"reasoningEffort": "{effort}"}}
}
```

To use a native harness instead of a T3 instance, supply a model list in
the same file. Replace the example model and effort values with those
the harness accepts.

```json
{
  "schema": 1,
  "catalog": {"chosen": {"vendor": "openai", "tier": "top"}},
  "harnessModels": {"codex": [{"model": "chosen", "efforts": ["medium"]}]}
}
```

The installer never invents a machine inventory. Before configuration,
`runtime.invalid_machine` means to check this local file. Run the check
for your environment. Host and fleet checks also report missing enrollment
until you complete [enrollment](managed.md). An empty plugin list needs
no activation.

```sh
# T3
.aos-pr-skills/aos --operator setup check
# Native Codex
.aos-pr-skills/aos --operator setup check --harness codex
```

Model checks read local files only. Confirm the actual route before
dispatch. See [model choices](runtime.md) for panels, approval scopes
and temporary overrides.

## Set repository policy

Scoped review ignores `AOS_REVIEW_FINDINGS_ONLY`. Put any read-only reviewer
instructions in the repository policy. Use repository
permissions or a repository check when edits must be prevented.

### Managed workflow settings

Only managed review reads `AOS_REVIEW_FINDINGS_ONLY`. Set it to `"security"`
to exclude edited reader attestations in that class. See [review recovery](review-cutover.md)
before changing managed policy with signed work in the queue.

Write one literal `AOS_KEY="value"` per line in `config/pr-skills.env`.
The CLI reads these assignments as data. GitHub review and landing use
committed policy from trusted branches.

- To land on a development branch, set `AOS_BASE_BRANCH="develop"` on
  the repository's default branch. Keep the config and policy files on
  the target branch too. Its tip supplies the review and landing inputs.
- If a person starts CI, use `AOS_MERGE_CI_START="manual"`. Keep
  `AOS_MERGE_ASIS_CI="yes"` to require a successful run. When setting
  `AOS_GATE_RUNNER`, also commit the [gate manifest](review.md).
- To use existing policy, set `AOS_DOC_PR_REVIEW` or `AOS_DOC_DOCS_ONLY_PRS`
  to a repository-relative Markdown path. Append `#Heading` to select a
  unique section by title. Leave the docs-only template unchanged unless
  you intend to make the reports exemption available. A nonempty custom
  policy enables the root to grant that exemption on eligible PRs.

## Local switches

In ignored `.aos-pr-skills/config/pr-skills.local.env`, set
`AOS_MACHINE_ALIAS` before enrollment if using [telemetry](telemetry.md).
Set `AOS_HISTORY="yes"` for [local diagnostics](history.md). For [unified watch](supervision.md), merge the following into
`.aos-pr-skills/config/config.json`. Override individual fields in ignored
`config.local.json`. Values are seconds.

```json
{"watch":{"unified":true,"timeout":1800,"batch":{"normal":10,"low":300},
          "fallback":true,"fallbackAfter":120}}
```

Use `aos watch --unified --timeout 30 --batch 0 --low-batch 0` for a short
diagnostic. Flags override execution preferences for one wait. Fleet holds
still apply. Use `--no-unified` for manual inspection. Legacy AOS_UNIFIED_WATCH
and AOS_WATCH_TIMEOUT apply when JSON omits those settings.
`--fallback-after 30` returns an alert after 30 seconds of persistent source
failure. `--no-fallback` disables that alert only. The supervisor grace period
starts when delivery becomes eligible. Service restarts retain pending work.
Use `aos inbox list --order chronological` to reconstruct message order.
Follow printed next commands. Urgent arrivals appear above the saved page.

## Public PR comments

Shared or local pr-skills env files accept the following defaults.

```sh
AOS_SIGNATURE="– From {SKILL} | {MODEL} on {EFFORT} | {AGENT_SHORT}"
AOS_TAG_MODEL_FIELDS="runtime,harness,model,effort"
AOS_TAG_CONTRIBUTORS="yes"
```

Including `{MACHINE}` publishes the machine alias. Omit it for privacy.
Add `{RUNTIME}` to the footer for t3 or native. Empty AOS_SIGNATURE hides
the footer only. HTML comments remain public. Empty AOS_TAG_MODEL_FIELDS
omits both model fields. Selecting just model emits `model=::name:`.
Set AOS_TAG_CONTRIBUTORS to no to omit the roster alone.

## Manual CI

Only maintainers on the default branch can opt into workflow dispatch proof.
In `.aos-pr-skills/config/pr-skills.env` set AOS_MERGE_CI_START to "manual",
AOS_MERGE_CI_WORKFLOW to the exact path such as ".github/workflows/checks.yml"
and AOS_MERGE_CI_JOBS to comma-separated job names such as "tests".
Keep AOS_MERGE_ASIS_CI="yes". Verify the latest successful run on the same
repository, branch, unchanged workflow and reviewed commit. Missing or
conflicting evidence stops landing. The workflow comparison covers only the
entry file. Protect any reusable workflows and local actions separately. Branch protections still apply.

## Report upstream issues

The installed launcher reads the release tag from the checkout's skills lock.
In the primary checkout, set these optional entries in
`.aos-pr-skills/config/pr-skills.env`. Machine-local entries in
`pr-skills.local.env` override them. A fork can choose its own issue tracker.

```sh
AOS_SKILLS_UPSTREAM="airstack/pr-skills"
AOS_REPORT_PUBLIC_NAME="airship"
```

The public name is optional. Use a public alias of up to 63 letters, digits,
dots, underscores or hyphens, starting with a letter or digit. Leave it
empty to omit the consumer name. AOS never derives it from a Git remote.
The destination defaults to `airstack/pr-skills`. Use `owner/repository`
or a GitHub HTTPS or SSH URL. For a local mirror or another host, the
command prints a report to file manually.

Prepare a short Markdown file with reproduction steps, expected behavior
and actual results. Omit private information. A bound seat runs these
commands from the checkout. An unbound operator adds `--operator` before
`setup`.

```sh
.aos-pr-skills/aos --operator setup report --title "Watch missed a wake" --body-file issue.md
.aos-pr-skills/aos --operator setup report --title "Watch missed a wake" --body-file issue.md --publish
```

The preview compares titles locally against the 100 most recent tracker
entries. Use `--dry-run` before `setup` to skip GitHub entirely. Only publish
after checking the destination, duplicates and public content. The command
sends the title and supplied Markdown with the installed version and a footer
such as “– From airship pr-director on v0.9.0”. If the binding cannot be
verified, the footer says “unverified reporter”. The footer is attribution,
not proof of identity.

Use `--kind enhancement` for a feature request. The default is `bug`.
The command tries to attach existing version and kind labels after filing.
A missing label or insufficient permission does not invalidate the issue.
If the create response is lost, check GitHub before trying again.
When history is enabled and available, the local event identifies the
upstream issue without retaining its title or body.
