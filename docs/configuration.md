# Configure the first checkout

For an existing installation start with the [paused migration](../migrations/v0.9.0/README.md).
For a new checkout, run setup and commit the generated shared files. Setup
creates missing files once. It leaves existing files and comments intact.

## Shared files

The default installation root is `.aos/`. For a custom installation, place a
single literal assignment such as `AOS_DIR=tools/aos` in the repository root's
`.aos.env` before installing. A process `AOS_DIR` takes priority and must agree
with the committed location for trusted operations. Use that same value across
installations, worktrees, harnesses and CI. AOS ignores `.env`. Use a checkout-relative
directory without symlinks. Reinstall after a move so installed skill examples
use the new launcher path.

Run `.aos/aos --operator setup doctor` after installation. A ready runtime can
still report `policy_warning` before the first publication. Scoped commands
read shared policy and optional signature settings from the local
`refs/remotes/origin/HEAD` snapshot. Doctor checks it offline. If the ref
is missing, run `git fetch origin` and `git remote set-head origin --auto`.
If the config is missing or invalid, check the installation path, run
`.aos/aos config validate`, publish the shared files to the default branch
and fetch again. Repeat doctor and [check account selection](native.md).

| Path relative to the installation | Purpose |
| --- | --- |
| `config/config.jsonc` | Committed repository configuration, including [extensions](extensions.md). |
| `config/config.local.jsonc` | Optional private machine preferences shared across linked worktrees. |
| `config/.gitignore` | Excludes the local file. |
| `policy/pr-review.md` | Review instructions. |
| `policy/docs-only-prs.md` | Optional policy for a managed review exemption. |

Use UTF-8 JSON up to 64 KiB per file. Line and block comments and one trailing
comma are allowed. Duplicate keys, non-finite numbers and unknown settings fail
validation. Write newlines in strings as `\n`. Quote numeric identifiers.

A sample shared file follows. Choose review requirements using
[review rules](scoped-policy.md) and configure [native accounts](native.md)
on the trusted default branch. See [test publication](test-broker.md) before
enabling automatic broker evidence.

```jsonc
{
  "schema": 1,
  "extensions": {"plugins": []},
  "roles": {
    "review-reader": {"models": ["@top"], "differFrom": "implementer"}
  },
  "telemetry": {
    // Env override AOS_TELEMETRY_EVENT_TAG
    "eventTag": "baseline",
    // Env override AOS_TELEMETRY_LOG_LEVEL
    "logLevel": "off",
  },
}
```

## Inspect and validate

Run commands from the checkout root. Use `--json` for a structured response.

```sh
.aos/aos config defaults
.aos/aos config validate
.aos/aos config show
.aos/aos config get telemetry.eventTag
.aos/aos config explain telemetry.logLevel
```

`defaults` lists supported fields, types, readers and allowed sources.
`validate` checks the candidate checkout and primary local file separately from
process overrides. It does not approve plugins. Use setup checks to verify
installed packages and model availability. `show`, `get` and `explain` inspect
effective settings and mask private inventory and account information.
Telemetry uses the primary checkout’s shared file. Trusted policy such as
review requirements and account routing comes from the default branch.
If the trusted default branch cannot be resolved locally, use `validate` to
check your candidate and configure the origin default branch before retrying.

Layers apply in increasing priority from built-in values through shared JSONC,
local JSONC, permitted process overrides and supported command flags. Omitted
fields inherit. Objects merge by key and arrays replace earlier arrays. Use
only listed overrides. Local required reads add to mandatory shared reads. Naming a variable after a field does not grant override
permission. Edit JSONC directly and run `config validate` after changes.

## Local switches

In the primary checkout verify that the shared file is tracked and the local
file is ignored and untracked before adding any machine settings.

```sh
git ls-files --error-unmatch .aos/config/config.jsonc
git check-ignore .aos/config/config.local.jsonc
```

Example `config.local.jsonc` for a temporary [telemetry](telemetry.md) experiment

```jsonc
{
  "schema": 1,
  "telemetry": {
    "mode": "shadow",
    // Compare this tag with baseline after changing policy.
    "eventTag": "review-trial",
    "components": {"forge": "debug"}
  }
}
```

Use `off` or `shadow` for collector mode. Event tags contain 1–64 ASCII letters,
digits, dots, underscores or hyphens. Levels are `off`, `error`, `warn`, `info`,
`debug` and `trace`. Component levels override the general level. Keep credentials
with their providers. Set `machine.alias` locally only if needed.
The collector reads its fleet pin from local `machine.fleetId`. A local
`repository` pin overrides the shared value. Configuration commands redact
both pins. The local collector status interface reports them for verification.

## Give the machine its own inventory

Create `.aos/config/config.local.jsonc` in the primary checkout.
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
.aos/aos --operator setup check
# Native Codex
.aos/aos --operator setup check --harness codex
```

Model checks read local files only. Confirm the actual route before
dispatch. See [model choices](runtime.md) for panels, approval scopes
and temporary overrides.

## Set repository policy

Set `review.requireSignoff: true` in shared JSONC to request an explicit
[review exception](scoped-policy.md#trusted-configuration) on incomplete
review evidence. Unreadable or invalid trusted configuration falls back to
advisory defaults with a warning.

Scoped review ignores `AOS_REVIEW_FINDINGS_ONLY`. Put any read-only reviewer
instructions in the repository policy. Use repository
permissions or a repository check when edits must be prevented.

### Managed workflow settings

Only managed review reads `AOS_REVIEW_FINDINGS_ONLY`. Set it to `"security"`
to exclude edited reader attestations in that class. See [review recovery](review-cutover.md)
before changing managed policy with signed work in the queue.

Use string values in the shared `managed.environment` object for supported
managed-only settings. Existing names here denote JSONC keys. For example,

```jsonc
{
  "managed": {
    "environment": {
      "AOS_BASE_BRANCH": "develop",
      "AOS_MERGE_ASIS_CI": "yes"
    }
  }
}
```

Scoped landing ignores `AOS_GENERATED_*` and `AOS_MERGE_*`.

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

### Managed watch

Set `AOS_HISTORY` to `"yes"` under local `managed.environment` for
[local diagnostics](history.md). For [unified watch](supervision.md), merge
the following into the shared configuration and override individual fields
in the local file. Values are seconds.

```json
{"watch":{"unified":true,"timeout":1800,"batch":{"normal":10,"low":300},
          "fallback":true,"fallbackAfter":120}}
```

Use `aos watch --unified --timeout 30 --batch 0 --low-batch 0` for a short
diagnostic. Flags override execution preferences for one wait. Fleet holds
still apply. Use `--no-unified` for manual inspection. Migration maps legacy `AOS_UNIFIED_WATCH`
and `AOS_WATCH_TIMEOUT` to `watch.unified` and `watch.timeout`.
`--fallback-after 30` returns an alert after 30 seconds of persistent source
failure. `--no-fallback` disables that alert only. The supervisor grace period
starts when delivery becomes eligible. Service restarts retain pending work.
Use `aos inbox list --order chronological` to reconstruct message order.
Follow printed next commands. Urgent arrivals appear above the saved page.

## Public PR comments

The shared `signatures` object controls public attribution. These are the
defaults for a fresh installation with trusted configuration.

```jsonc
{
  "signatures": {
    "footer": "– From {LABEL}",
    "reference": "{LABEL}",
    "tagFields": ["runtime", "harness", "model", "effort"],
    "contributors": true
  }
}
```

AOS signs new issue claims, board posts, readiness notices, reviews,
signoffs, test reports and landing exceptions. Direct `aos gh` commands
pass through unchanged. A scoped publisher reads the default branch’s
configuration. If that configuration is unavailable it omits the footer.

`{LABEL}` joins the known skill or operation, model and effort, and public
agent alias. Missing parts drop out. For example, a post can end with
“– From pr-director | director-1”. A [board template](board-templates.md)
can name a different owner as “pr-reviewer | security-reader” using
`{{aos.assignment.owner.signature}}`. Set `reference` independently to change
how that person appears. Neither signature proves reviewer independence.

Set `footer` to an empty string to hide the publisher signature. HTML
comments remain public. Set `tagFields` to `[]` to omit optional run facts
from tags and footers, and `contributors` to `false` to omit the roster.
Legacy placeholders such as `{MODEL}` print `-` for missing or suppressed
values. Scoped posts require both `machine` in `tagFields` and `{MACHINE}`
in the format to show a machine alias in the footer. Selecting `machine`
also makes it public in supported tags.

## Manual CI

Only maintainers on the default branch can opt into workflow dispatch proof.
Under shared `managed.environment` set AOS_MERGE_CI_START to "manual",
AOS_MERGE_CI_WORKFLOW to the exact path such as ".github/workflows/checks.yml"
and AOS_MERGE_CI_JOBS to comma-separated job names such as "tests".
Keep AOS_MERGE_ASIS_CI="yes". Verify the latest successful run on the same
repository, branch, unchanged workflow and reviewed commit. Missing or
conflicting evidence stops landing. The workflow comparison covers only the
entry file. Protect any reusable workflows and local actions separately. Branch protections still apply.

## Report upstream issues

The installed launcher reads the release tag from the checkout's skills lock.
A fork can choose its own issue tracker under shared `managed.environment`.

```jsonc
{
  "managed": {
    "environment": {
      "AOS_SKILLS_UPSTREAM": "airstack/pr-skills",
      "AOS_REPORT_PUBLIC_NAME": "airship"
    }
  }
}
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
.aos/aos --operator setup report --title "Watch missed a wake" --body-file issue.md
.aos/aos --operator setup report --title "Watch missed a wake" --body-file issue.md --publish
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
