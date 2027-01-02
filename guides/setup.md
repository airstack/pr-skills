# Configure a checkout

Stay in your current role and session when a hint or request brings you here.
Follow the shared rules in `aos read pr:protocol.md`. For a status or inspection request, report gaps and change nothing.

## Check

Run `aos doctor` to identify gaps. For a fresh install or another machine, follow
`aos read aos:install.md`. For 0.8 upgrades, start with `migrations/v0.10.0/README.md`
in the release checkout. Preserve the permanent project `id` across machines.

- `aos config` prints the settings that this project or machine sets, below each source file. Its last line counts the defaults.
- `aos config --verbose` prints every setting with its source. `aos config --json` prints the same data as JSON.
- `aos config runtime.roles.<role>` prints one configured role in full. Any setting path works as a prefix, also with `--json`.
- `aos --version` prints the installed release.
- AOS reads settings only from the primary checkout's `.aos/config/`. Copies in linked worktrees are ignored.

| File | Holds | Committed |
|---|---|---|
| `project.jsonc` | Exact `aos` version, project ID, boards with repo and lanes, labels mapped to lanes, routing, visibility, review advice, adapters, project `account`, bots, message limits | Yes |
| `runtime.jsonc` | Per role: `model` or `models`, `effort`, `options`, GitHub `account` and wait settings; `hooks` | Yes |
| `runtime.local.jsonc` | Local overrides of runtime keys only | No |
| `~/.airstack/aos/projects/<id>/config.jsonc` | Machine schedules: retention, sweep, history, logs and backups | No |

- `AIRSTACK_AOS_HOME` moves the machine home. It holds the machine alias, the project registry, state and backups.
  Never commit or share it.
- Review settings are advice. Missing reviews show on `pr ready` and `pr merge`. They block nothing.

Confirm the remote with `git remote get-url origin` and the numeric GitHub
`repo_id` with `gh api repos/OWNER/REPO --jq .id`. Compare each board's repo,
lanes and label routes with existing labels and team ownership. Offer one
`main` board and only the lanes the owner needs. Check routing, adapter choices,
project login and role overrides against current assignments and repo instructions.
Inventory policy links in AGENTS.md, contributor docs and any old setup files.

## Doc directories and aliases

Run `aos read --dirs`. Check the paths against this checkout. A new project starts with
`"docs": {"pr": ".agents/skills/pr-protocol", "docs": "docs"}` in `project.jsonc`.
Keep existing entries and add only missing keys. Choose a checkout-relative directory
for each prefix. Add extra names under `docs` for other guides the team uses.
If you change `pr`, move the existing directory with `git mv` before updating skills.
Run `aos read pr:` and `aos read --aliases` to verify the result.

## Aliases and starters

In `project.jsonc`, each `docAliases` entry maps a name to one file or section.
When the key is absent, setup points review, security, testing, landing, issues,
worktrees, development, versions and improve to their matching starters under `aos:starters/`.
Setup leaves existing mappings alone, including partial sets. Check `aos read --aliases`.
For an existing set, add `"improve": "aos:starters/improve.md"` or map it to repo policy.

- Reuse existing guidance. Set just the relevant entry, for example
  `"testing": "docs:testing.md"` or `"worktrees": "docs/DEVELOPMENT.md#Worktrees"`.
- For missing guidance, find the `aos` directory with `aos read --dirs`. Copy
  `starters/review.md` from there to a new repo file such as `docs/pr-review.md`.
  Never overwrite a file. Replace the starter notice and prompts with repo facts
  and links, then set `"review": "docs:pr-review.md"` and verify with `aos read @review`.
- If guidance is undecided, leave the starter in place. Follow the repo's own
  instructions and report the gap to the requester.

Commit the mapping and repo copy together. Setup reruns and skill upgrades preserve
both. Shipped starters update with the CLI. To move policy later, edit only the mapping.

For an upgrade from 0.8, carry over only links to repo-owned files that still exist. Resolve
conflicting links with the owner. Leave old bundled defaults on starters.

| 0.8 key | 0.10 alias |
|---|---|
| `AOS_DOC_TESTING` | `testing` |
| `AOS_DOC_WORKTREES`, `AOS_DOC_TREES` | `worktrees` |
| `AOS_DOC_DEVELOPMENT` | `development` |
| `AOS_DOC_VERSIONS` | `versions` |
| `AOS_DOC_PR_IMPROVE` | `improve` |
| `AOS_DOC_REVIEW_FOCUS`, `AOS_DOC_PR_REVIEW` | `review` |
| `AOS_DOC_PR_SECURITY` | `security` |
| `AOS_DOC_PR_MERGE` | `landing` |
| `AOS_DOC_ISSUE_TRACKER`, `AOS_DOC_PR_ISSUES` | `issues` |
| Others, such as `AOS_DOC_DOMAIN` | A repo alias, only if the repo still has the file |

## Documents that agents need

```sh
aos docs list     # every repo document that the settings, roles and installed pr-* skills point to, and who uses it
aos docs check    # only the missing and invalid ones, for CI
```

Look at the list before you move, rename or delete a document. A document that is not listed can still be in use:
AOS does not follow links between repo documents, and it does not read the repo's own skills or `runtime.local.jsonc`.

- `aos docs check` is for CI. Exit 0 means that each file and heading exists, 1 that one is missing or invalid. Exit 2
  means that AOS could not read the settings or the skills, so the list is not complete. It needs an installed AOS,
  but no registered project.
- Both commands read the settings and the files of the checkout in which they run. So one PR can rename a document and its alias.
  `aos read` and `aos doctor` take the settings from the primary checkout.
- `--json` gives all users of each document. `aos docs list --verbose` does this as text.
- If a PR deletes a document and everything that points to it, the check passes.

## Role reading

Run `aos setup steering` for a read-only migration proposal including local overrides.
Set the protocol alias to `pr:protocol.md` in project.jsonc. In the same
config PR, classify legacy reads (including runtime.local overrides).
Inject essentials and list optional material as references. Old reads
keep their expectation tracking until removed. Remove obsolete 0.8.5
requiredReads, @builtin and @runbook entries during migration.

```json
{"roles":{
  "*":{"startup":{"inject":["@protocol"]}},
  "reviewer":{"startup":{"instructions":"Check transaction boundaries."},
              "references":["@review","@testing"]}
}}
```

In runtime.jsonc the wildcard injection key enables steering, even when
empty. Without it legacy protocol rendering continues. Each role appends
instructions, injections and references to shared lists. Use
`{"replace":[]}` to clear an inherited list. Instructions take literal
text or a file object. Inject takes selectors or text objects. References
take selectors or file objects with a description. Each list accepts up
to 16 entries per role. Override format keys instructions_heading,
references_heading, references_hint, separator and source individually.
The default source label is `<!-- aos:source {selector} -->`.
Use `{selector}` and `{path}` in a custom label. Set `source` to `""` to hide it.

Run `aos doctor`, inspect `aos seat protocol reviewer` and retrieve the
full library with `aos read --references --role reviewer`. Use
`aos read --references` for your role and add `--seat @owner-1` for a peer.

## Parts for one setup

One document can serve several setups. Put markers around a part that applies only to some of them:

```md
<!-- aos:when thread.t3 -->
With a T3 thread: settle your thread when your work is done.
<!-- aos:end -->
```

`aos seat start` and `aos seat protocol` leave out a part whose condition is false. This applies to the Markdown files
in `startup.inject`. `aos read`, the `references` list and other tools show the whole file. So say in words when a part
applies.

| Condition | True when |
|---|---|
| `harness.claude`, `harness.codex`, `harness.opencode` | The seat runs in this harness. |
| `thread.t3` | The seat has its own T3 thread. False for a native subagent of Claude Code and with `--delegated`. |
| `os.linux`, `os.macos`, `os.windows` | The machine runs this system. |
| `machine.<alias>` | The machine has this alias in `~/.airstack/aos/machine.json`. |
| `trait.<name>` | `traits` in the runtime settings sets this name to `true`. |
| `model.<name>` | The model ID contains these parts. `model.opus-5` matches `claude-opus-5-6`. |
| `model.@<group>` | One name in this `model_groups` list matches the model. |

- Join conditions with `or`, or put `not` before a single one. There is no `and`, no `else` and no part inside a part.
- Each marker has its own line. Markers in a code block are plain text.
- A condition can be unknown. Then the part shows with its markers, and the agent decides.
- Only `pr-telemetry` can tell the model of a session. Without it, or when the session has no answer yet, `model` conditions
  are unknown.
- When a part is left out, the source label says `parts for other setups left out`. A document with nothing left prints
  nothing.
- After a mistake in a marker, the whole file shows. `aos doctor` reports the mistake, and names that it does not know.

Declare each trait in `runtime.jsonc`. Change it for one machine in `runtime.local.jsonc`:

```jsonc
// runtime.jsonc
{"traits": {"docker": true}, "model_groups": {"top": ["opus", "gpt-6.3-astra"]}}
// runtime.local.jsonc
{"traits": {"docker": false}}
```

Earlier 0.10 versions reject these two keys, so update every machine first. They ignore markers and show every part.

## pr-telemetry

`pr-telemetry` is a separate tool that is not published yet. It is optional. `aos seat trace`, `model` conditions and the
skills `pr-session-analyze` and `pr-skills-improve` need it. Install it as its README describes, and put `pr-telemetry` on
`PATH`. Without it, everything else works.

## Roles and accounts

Walk the routed and review roles with the owner. Start with the team's usual
model and effort. For each role, choose a single `model` or rank `models` in
fallback order. Confirm effort and provider-specific `options` for each choice
against the harness's current inventory. Leave options unset unless needed.
Inherit the project account where possible. Choose a separate reviewer login
so GitHub accepts approvals. Keep credentials in the harness and GitHub CLI.

Under T3, ask the owner which seats get their own top-level thread. The default is delegates. Record the answer in the
seat policy. See `aos read 'aos:runtime/t3.md#where-a-new-seat-runs'`.

## Config PR

Draft shared changes under `.aos/config/` in a worktree. Keep machine-only
changes in the primary checkout's ignored `runtime.local.jsonc`. Set only
the role keys that differ. Lists replace earlier lists.

Run this from the candidate worktree with the current release.

```sh
python3.15 -IB "$(aos read --dirs | sed -n 's/^aos: *\(.*\) · built in$/\1/p')/check-config.py" .
```

For a proposed pin change, set `PIN` to an exact release that matches the proposed pin. Run `aos setup install "$PIN"`,
then `python3.15 -IB "${AIRSTACK_AOS_HOME:-$HOME/.airstack/aos}/cli/$PIN/guides/check-config.py" .`.
This leaves the live pin unchanged.

The offline check reads both candidate files, primary local overrides and
the proposed project's machine settings (defaults on a new machine). Fix
the reported file and rerun. For a merged role conflict, compare the local
override with the proposed runtime. No registration or state changes are needed.
From a development checkout use `python3.15 -IB guides/check-config.py /path/to/worktree`.
Development checks pin syntax only. Installed checks also check compatibility.

Open one PR for owner review with shared settings, alias targets and any
starter copies. List remaining gaps. After merge, refresh the primary checkout
and verify sources and directories again.
Run `aos read @<name>` for each changed alias or run `aos doctor`.
Ordinary commands still use the primary settings until then.

## Local machine checks

1. Verify `python3.15 --version`, `gh --version`, `aos --version`, the machine
   home and `aos doctor`. Use `log.level` `debug` for benchmark and telemetry runs.
2. Check each configured login with `gh auth status` without sharing credentials.
   With the intended account, try `aos report board:main`, `aos pr diff <n>`
   and `aos issue view <n>` on known objects. Substitute each board and its
   own numbers. Record missing samples or unavailable access as untested.
3. On each machine, compare every model, effort and option with the runtime's
   available providers. Report unavailable choices and label unlaunched routes
   **untested**, even if listed. Offer a minimal launch on a chosen route with
   the owner's consent. Ask it to reply OK without tools and report the result to the owner
   for that route alone.

## T3 MCP connection (T3 only)

If `aos doctor` suggests `aos t3 mcp enable`, ask the user. Do not decide alone. Tell the user:

- It is recommended for T3. It is faster and reads threads in pages. Without it, a project with many threads can time out.
- It creates a sign-in with full access to T3. It covers all projects on this machine.
- `aos t3 mcp disable` revokes the sign-in. If it prints a cleanup warning, follow it. The sign-in may still be active.

If the user agrees, run `aos t3 mcp enable`, then `aos t3 status --check`. If the user declines, offer to set
`{"t3": {"mcp": "off"}}` in `runtime.jsonc` or `runtime.local.jsonc`. This hides the suggestion.

## Test broker (optional)

Install test-broker on each machine that runs suites. Run `test-broker doctor`.
List the suite names and commands in the policy that `aos read @testing` opens.
To publish automatically, set `"test_broker": {"backfill": true}` in
`.aos/config/runtime.jsonc` or its sibling `runtime.local.jsonc`.
The default is off. After a confirmed non-draft creation, readiness, approval
or request for changes, AOS publishes completed runs for that head.
A failure leaves the original action confirmed.
See [Test-broker evidence](https://github.com/airstack/pr-skills/blob/main/docs/test-broker.md) for matching and recovery.

## Adapters in 0.10

| Slot | Available in project config | Test doubles only |
|---|---|---|
| Forge | `github` | `fake-github`, `gitlab` |
| Tracker | `github-issues` | None |
| Chat | None | `slack` |
| Harness | `local`, `claude`, `codex`, `t3` | `fake` |

## Optional scoped memory

Before upgrading, rename any custom docs roots named `workspace` or
`machine` and update their selectors. Both names are reserved even
when memory is off. New projects omit the optional memory aliases.

Enable with `"memory":{"enabled":true,"retention_days":30}` in runtime.jsonc.
Add memory and session-report aliases targeting aos:starters/memory.md and
aos:starters/session-report.md in project.jsonc. Inject @memory after
@protocol and add @session-report to supervisor references. Omit the
aliases and steering together when disabling. A seat gets a private local
workspace on next start. Use `aos read workspace:` to inspect it.
For a truncated note, run the printed `aos memory read --seat ID NAME
--resume LINE` command to continue in the same workspace.

## Machine notes

Machine notes work with memory on or off. Create `AGENTS.local.md` in the
primary checkout and add it to `.gitignore`. AOS refuses the file if Git
does not ignore it. Linked worktrees use the same file.

Read it with `aos read machine:AGENTS.local.md`. To include it at startup,
add `machine:AGENTS.local.md` to the role's `startup.inject` list. You can
also set `"machine": "machine:AGENTS.local.md"` in `docAliases` and use
`@machine`. If the file is missing, AOS skips it in `startup.inject` and
`references`. A direct read still reports the missing file.
