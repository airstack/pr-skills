# Repo config, doc tokens, update flow and runtime layers

**Status:** Draft

**Issues:** filled in when filed (one per part, see "Rollout").

## Summary

The pr-* skills assume one repo layout (`docs/agents/`, `docs/DEVELOPMENT.md`, `AGENTS.md`), one harness (Claude
Code), one runtime (T3 Code) and one model family (Claude). The config files sit in the target repo's root. This spec
removes those assumptions before a general release. It has five parts:

1. **One directory** for all pr-skills files in a target repo: `.aos-pr-skills/`.
2. **Doc tokens.** Skills cite repo docs as `{{AOS_DOC_<NAME>}}`. The update tool renders the tokens into the repo's
   own paths. No runtime lookup.
3. **An update flow** that works in any repo: `aos-skills-update.py plan|run|check|render|unrender`, repo-set commands,
   a migrations framework, `CHANGELOG.md` and `MIGRATION.md`.
4. **A runtime layer.** Skills name operations ("start a seat"), never tools. A loader writes one runbook file per
   role, harness and runtime.
5. **Repo policy and machine capabilities.** A committed `config.json` says which model fills which seat. A gitignored
   `config.local.json` says what this machine can run. `aos-models.py pick` merges them and prints one action line.
   Two interactive skills write them: `/pr-setup` and `/pr-setup-machine`.

All parts land in one tag. The first update to that tag is done by hand (see "Rollout").

## Goals

- Any repo layout. A repo keeps its docs where they are.
- Any harness that can run the skills: Claude Code, Codex, Grok Build, Antigravity, Pi, OpenCode and others. A
  multi-model harness keeps all its models.
- With T3 Code or without it. Without T3, a session uses its harness's own subagent tool.
- Team-shared model choices per repo, with no silent fallback away from them.
- Terms-of-service control: a repo can refuse routes that reuse one vendor's subscription in another vendor's harness.
- Weak models make no model or harness choice at run time. They copy one line.
- Normal skill runs stay as cheap as today: no MCP calls and no big tool output at load or dispatch.
- A pr-skills update never stops work in flight.

## Non-goals

- Automatic quota detection. The owner says "this harness is low on quota"; a seat records it.
- A machine-wide (per user) config layer. Skills install per repo, and a newer pr-skills in one repo could break a
  shared file. Everything is per repo.
- Legacy reads of old paths in the runtime code. Only the migrations and the one-time bootstrap know old paths.

## 1. The `.aos-pr-skills/` directory

```
.aos-pr-skills/
  .gitignore             # committed: state/ and config/*.local.*
  config/                # committed, except *.local.*
    pr-skills.env        # fleet settings that scripts source (was the root .aos-pr-skills.env)
    pr-skills.lock       # the installed tag, file blobs, patch lines, token values (was .aos-pr-skills.lock)
    config.json          # repo policy: models and effort per role (/pr-setup)
    config.local.json    # this machine: instances, models, proxy marks, approvals (/pr-setup-machine); ignored
  policy/                # committed: the repo's policy docs, by default (see part 2)
  state/                 # ignored: everything the fleet writes at run time (was .aos/)
```

Rules:

1. The `.gitignore` inside the directory makes it self-contained. The root `.gitignore` needs no pr-skills line.
2. **Gitignored files exist only in the primary checkout.** A worktree has `config/config.json` from git but no
   `config.local.json` and no `state/`. Tools read `config/*.local.*` and `state/` from the primary checkout, always.
   Tools read committed files from the caller's checkout first, then from the primary checkout. A worktree cut
   before an update then still works: the new scripts find the new config in the primary checkout.
3. `AOS_DIR` in `pr-skills.env` still moves the state directory. The default changes from `.aos` to
   `.aos-pr-skills/state`.
4. The env file stays shell-sourced. Scripts source it today. JSON would make every shell script need a parser.

## 2. Doc tokens

### The form

Upstream skill prose cites a repo doc with a token that is the exact env key:

```md
Which suite to run: {{AOS_DOC_TESTING}}, "Which command".
```

The repo maps the key in `pr-skills.env`:

```sh
AOS_DOC_TESTING="docs/agents/testing.md"
AOS_DOC_WORKTREES="docs/DEVELOPMENT.md#Worktrees"
```

The update tool renders the token when it installs or updates the skills:

```md
Which suite to run: `docs/agents/testing.md`, "Which command".
```

**The rule** (stated in pr-protocol `SKILL.md`, and in this repo's `README.md`, `CONTRIBUTING.md` and `AGENTS.md`):

> `{{AOS_DOC_X}}` means the path set for `AOS_DOC_X` in `.aos-pr-skills/config/pr-skills.env`. If it is not set, the
> path is `.aos-pr-skills/policy/<x>.md`, where `<x>` is the key's suffix in lower case with dashes
> (`AOS_DOC_ISSUE_TRACKER` → `issue-tracker.md`). The one exception: `AOS_DOC_AGENTS` defaults to `AGENTS.md`.

So a token that leaks through unrendered costs one lookup, and an agent that reads this repo directly can resolve
every token by hand.

### Why this form

- The token is the key. No mapping rule from a token name to a key.
- It cannot collide. No Markdown file in the skills has `{{` today. The `{{…}}` text in the skills is in scripts only
  (Python format strings, `gh` templates, GitHub Actions expressions), and scripts are not rendered. The renderer
  matches only `\{\{AOS_DOC_[A-Z0-9_]+\}\}`: upper case, no spaces, a fixed prefix.
- `${AOS_DOC_X}` was rejected: it looks like shell, and skills hold shell snippets with real variables.

### Writing rules (upstream)

1. A token stands alone. Never put it in backticks. The renderer writes the backticks, and for a `path#Section` value
   it writes `` `path`, "Section" ``.
2. Tokens appear only in Markdown: skills, references and templates. Never in scripts or in code blocks. A script
   reads the env file at run time.
3. A section name that follows a whole-file token stays literal (`{{AOS_DOC_TESTING}}, "Which command"`). The repo
   keeps that section name.

### The token list

From the citations in the skills today:

| Key | Default | Today's citations |
|---|---|---|
| `AOS_DOC_TESTING` | `policy/testing.md` | `docs/agents/testing.md` (19 bare, 21 with a section) |
| `AOS_DOC_ISSUE_TRACKER` | `policy/issue-tracker.md` | `docs/agents/issue-tracker.md` |
| `AOS_DOC_PR_IMPROVE` | `policy/pr-improve.md` | `docs/agents/pr-improve.md` |
| `AOS_DOC_PR_ISSUES` | `policy/pr-issues.md` | `docs/agents/pr-issues.md` |
| `AOS_DOC_PR_MERGE` | `policy/pr-merge.md` | `docs/agents/pr-merge.md` |
| `AOS_DOC_PR_REVIEW` | `policy/pr-review.md` | `docs/agents/pr-review.md` |
| `AOS_DOC_PR_SEATS` | `policy/pr-seats.md` | `docs/agents/pr-seats.md` |
| `AOS_DOC_PR_SECURITY` | `policy/pr-security.md` | `docs/agents/pr-security.md` |
| `AOS_DOC_DOMAIN` | `policy/domain.md` | `docs/agents/domain.md` |
| `AOS_DOC_AGENTS` | `AGENTS.md` | `AGENTS.md` |
| `AOS_DOC_WORKTREES` | `policy/worktrees.md` | `docs/DEVELOPMENT.md`, "Worktrees" |
| `AOS_DOC_TREES` | `policy/trees.md` | `docs/DEVELOPMENT.md`, "Trees" |
| `AOS_DOC_REVIEW_FOCUS` | `policy/review-focus.md` | `docs/DEVELOPMENT.md`, "Review focus" |
| `AOS_DOC_VERSIONS` | `policy/versions.md` | `docs/DEVELOPMENT.md`, "Versions" |
| `AOS_DOC_DOCS_ONLY_PRS` | `policy/docs-only-prs.md` | `docs/DEVELOPMENT.md`, "Docs-only PRs" |
| `AOS_DOC_DEVELOPMENT` | `policy/development.md` | bare `docs/DEVELOPMENT.md` |

The implementation confirms the list against every citation and adds a template for each default file.

### Render, then merge

The lock records the values used: `token AOS_DOC_TESTING docs/agents/testing.md`.

1. An update renders the locked tag and the new tag with the same values, then merges three ways against the working
   file. Token lines do not show as local edits.
2. `check` compares each working file with `render(locked blob, locked values)`.
3. `render` re-renders the tree after a mapping change: base = old values from the lock, new = current values.
4. `render --file <upstream file>` prints one upstream file with this repo's values and writes nothing. It is for a
   hand merge.
5. `unrender <file>` turns a rendered local edit back into token form, for an upstream PR.

### Fail closed

- An unknown `AOS_DOC_*` token fails the render.
- A mapped path that does not exist prints `REF|missing|<key>|<path>`, and `check` exits 1.
- An installed file with `{{AOS_DOC_` left in it fails `check`.

### The reference test (upstream)

A new test scans every `.md` file under `.agents/skills/` for repo paths that are written literally. A path that does
not exist in this repo, and is not a token, fails the test. Example: a literal `docs/agents/testing.md` fails, because
this repo has no such file. Paths that resolve from the skill's own directory still pass (`tests/test_skill_paths.py`
already checks those). The release gate runs it.

## 3. The update flow

### Commands

`aos-skills-update.py` stays the one entry point. Its old flags go away:

```
aos-skills-update.py plan [TAG]     # writes nothing; what an update to TAG means for this repo
aos-skills-update.py run [TAG]      # runs the repo's steps in order; stops at the first failure
aos-skills-update.py check          # local edits, pending migrations, tokens, missing refs, a newer tag
aos-skills-update.py render [--file F]
aos-skills-update.py unrender F
```

`plan` and `run` read `CHANGELOG.md` and `MIGRATION.md` from the **new** tag, through the upstream clone the tool
already keeps. The installed (old) tool can show what the new tag needs.

```
FROM|v0.1.22
TO|v0.2.0
CHANGELOG|<entries after FROM, up to TO>
MIGRATION|<actions after FROM, up to TO>
RUN|preview|<cmd>
RUN|update|<cmd>
RUN|migrate|aos-skills-migrate.py
RUN|verify|<cmd>
```

`run` prints `STEP|<name>|ok|…` per step, then `RESULT|ok` or `RESULT|stopped|<step>|<what to do>`. Exit codes keep
the repo contract: 0 goes on, 1 is a stop, 2 is a broken read.

### Repo overrides

A repo with its own wrapper sets its commands in `pr-skills.env`. Each one is optional:

```sh
AOS_SKILLS_PREVIEW_CMD="just pr-skills-update --dry-run {tag}"
AOS_SKILLS_UPDATE_CMD="just pr-skills-update {tag}"
AOS_SKILLS_VERIFY_CMD="just pr-skills-check && just test-skills"
```

The defaults are the built-in preview, the built-in merge and `aos-skills-update.py check`. Judgment rules (what goes
in the PR body, who reviews) go in the repo's improve policy doc (token `AOS_DOC_PR_IMPROVE`), section "Sync".
Today no skill owns an update. pr-protocol `references/install.md`, "Update the skills", becomes the one place an
agent reads: run `aos-skills-update.py run [TAG]`, put its `plan` lines in the PR body, then follow the repo's "Sync"
section. A repo with no wrapper needs no setting and no doc beyond that.

### Migrations

- `pr-protocol/migrations/NNNN-<name>.py`. Each module has `needed(repo) -> bool` (a check of the repo's state, not
  of version numbers) and `apply(repo)` (safe to run twice).
- `aos-skills-migrate.py` runs each module whose `needed()` is true, in id order. Output: `MIGRATE|applied|<id>|…`,
  `MIGRATE|none`, `MIGRATE|refused|<id>|<reason>`. It writes files and commits nothing.
- `check` exits 1 with `MIGRATE|pending|<id>|run aos-skills-migrate.py` while any `needed()` is true. A missed
  migration cannot merge.
- `run` runs migrations itself, after the merge, with the **new** tree's `aos-skills-migrate.py`.

State checks, not versions, because an older updater rewrites the lock and drops lines it does not know. A "migrated
through" marker would not survive.

**`0001-config-dir`:**

1. `git mv` the root `.aos-pr-skills.env` and `.aos-pr-skills.lock` to `.aos-pr-skills/config/pr-skills.env` and
   `pr-skills.lock`. A repo with an ignored env file gets a plain move.
2. Write `.aos-pr-skills/.gitignore`.
3. Remove the old pr-skills lines from the root `.gitignore`.
4. If `.aos/` exists and the env file has no `AOS_DIR` line, add `AOS_DIR=".aos"`. Running seats keep their state.
5. Never move `.aos/` itself. The repo moves it later by changing `AOS_DIR` while no watch runs.

**`0002-doc-tokens`:** pin the current layout. For each key in the token list whose old literal path exists in the
repo, write the `AOS_DOC_*` line with that path. A repo keeps its layout. A new repo gets the `policy/` defaults.

### `CHANGELOG.md` and `MIGRATION.md`

Both live in this repo's root and are written for agents. One section per tag:

```md
## v0.2.0 — <date>
### Breaking
- Config moved to `.aos-pr-skills/`. Migration `0001-config-dir` moves it.
### Interface
- New: `aos-models.py pick|explain|approve`, `aos-setup.py check`. New output prefixes: `PICK|`, `SETUP|`.
### Fixed
- … (#N)
```

```md
## v0.2.0
- auto: 0001-config-dir — moves env and lock, writes .aos-pr-skills/.gitignore, pins AOS_DIR when .aos/ exists.
- auto: 0002-doc-tokens — pins the current doc paths as AOS_DOC_* lines.
- manual: run /pr-setup, then /pr-setup-machine.
- bootstrap, from v0.1.x only: see "Rollout".
```

`AGENTS.md`, "Release", changes: a release adds its `CHANGELOG.md` and `MIGRATION.md` sections in the release PR. The
tag message stays a one-line summary.

## 4. The runtime layer

### Operations, not tools

Skill prose names operations. Only runbook files name tools, env vars or harness features:

`start-seat` · `start-read` · `message-seat` · `stop-seat` · `background` · `wait` · `watch-pr` · `compact` ·
`link-pr` · `settle` · `schedule`

The Roles table in pr-protocol `SKILL.md` gains an **ops** column: the operations each role uses.

### Runbook pieces

```
pr-protocol/runtime/
  claude.md        # base: Claude Code
  codex.md         # base: Codex
  grok.md          # base: Grok Build
  antigravity.md   # base: Antigravity
  t3.md            # overlay: T3 Code
```

Each file has one `## op: <name>` section per operation it supports. For each operation the role uses, the loader
takes the `t3.md` section when T3 is on and has one, else the base harness's section. If neither file has it, the
runbook says `UNSUPPORTED|<op>` and names the skill's fallback.

### Detection

One shared library, `aos_runtime.py`, used by the loader and by every script:

- T3 is on when `T3CODE_THREAD_ID` is set.
- The harness comes from its own markers (`CLAUDECODE` for Claude Code; the others are confirmed in the
  implementation).
- `AOS_RUNTIME=<harness>` and `AOS_T3=0|1` override detection, for tests.
- Scripts follow the same detection. For example, `T3|…` lines print only when T3 is on.

### The loader

`aos-read-protocol.py <role>` keeps printing paths, never file text. It writes the assembled runbook to a file and
lists it like any other file:

```
RUNTIME|harness=claude|t3=yes
SETUP|ok
READ|<abs path>/pr-protocol/SKILL.md|tokens=1899
READ|<abs path>/references/tags.md|tokens=959
READ|<abs path>/.aos-pr-skills/state/runtime/claude-t3-pr-implementer.md|tokens=…
READ|done|files=3
```

- **Why a file.** Claude Code passes at most 30,000 characters of Bash output to the model (`BASH_MAX_OUTPUT_LENGTH`,
  default). Above that the model gets a 2 KB preview and a file path. That is easy to miss. Other harnesses have
  their own limits. A Read that is too big fails loudly instead.
- **End marker.** The runbook's last line is `RUNBOOK|end|<role>|<hash>`. The skill says: if you did not see it, read
  the file again.
- **Order.** `RUNTIME|`, `SETUP|` and any `ROLE|unsupported` line come first, so they survive a cut.
- **Stable bytes.** The runbook has no timestamps, session ids or worktree paths in its text. It is re-read after
  each compaction, so it stays short and role-filtered.

### Roles a runtime cannot serve

- A director needs top-level threads. Without T3 the loader prints `ROLE|unsupported|pr-director|needs t3`, and the
  skill tells the user to run one coordinator in board mode instead.
- A coordinator without T3 starts implementers as native background subagents, at most two. It says at start that its
  seats end with the session.

## 5. Repo policy and machine capabilities

### `config.json` (committed): what the team wants

```jsonc
{
  "schema": 1,
  "policy": "official",
  "roles": {
    "implementer":   { "effort": "medium", "use": ["claude-opus-5-5"], "via": ["grok", "claude"] },
    "review-reader": { "effort": "high",   "use": ["gemini-4-neon", "claude-opus-5-5"] },
    "security-lead": { "effort": "high",   "all": ["claude-opus-5-5", "gemini-4-neon"] },
    "merger":        { "effort": "medium", "use": ["claude-sonnet-5-5"] }
  }
}
```

- `use`: an ordered list of models the team accepts. The first one this machine can run wins.
- `all`: every listed model must run (for example two independent security reviewers).
- `via`: a **preference** for harness kind (billing, quota). It never makes a gap: a machine without Grok runs Opus
  through Claude Code. The model is policy; the harness is a preference.
- `effort`: generic (`low`, `medium`, `high`). The machine file maps it to each model's own option key.
- `policy`: `official` drops proxy routes; `any` keeps them.
- No file: the built-in policy (top tier, the seat's own harness). It does not block.

### `config.local.json` (gitignored): what this machine can run

```jsonc
{
  "schema": 1,
  "discoveredAt": "<time>",
  "policyHash": "sha256:…",
  "instances": {
    "grok":        { "driver": "cursor",      "tag": "native", "models": ["claude-opus-5-5", "gemini-4-neon"] },
    "claudeAgent": { "driver": "claudeAgent", "tag": "native", "models": ["claude-opus-5-5", "claude-sonnet-5-5"] },
    "codex":       { "driver": "codex",       "tag": "proxy",  "models": ["gpt-6.2-sol", "gemini-4-argon"] }
  },
  "options": {
    "grok/claude-opus-5-5": { "effort": "{effort}", "fastMode": false, "contextWindow": "300k" },
    "grok/gemini-4-neon":   { "reasoning_effort": "{effort}" }
  },
  "native": { "claude": ["claude-opus-5-5", "claude-sonnet-5-5"], "codex": ["gpt-6.2-sol"] },
  "approvals": [
    { "role": "security-lead", "wanted": "gemini-4-neon", "use": "gpt-6.2-sol", "by": "owner", "at": "<time>" }
  ]
}
```

- **Instance id and driver.** In T3, `providerInstanceId` is the name the user gave a provider. `driverKind` is the
  code that runs it (Grok Build's driver is `cursor`). A machine can have two instances of one driver. The driver says
  what the harness is (home vendor, multi-vendor or not, runbook pieces). The instance id is what a dispatch targets.
  A config name matches an instance id first, then a driver alias (`claude`, `codex`, `grok`, `antigravity`, `pi`,
  `opencode`).
- **Tags: who pays.** A route is `native` when the harness bills the model on its own plan: the driver's home vendor
  sells the model, or the driver is in the built-in multi-vendor table (Grok Build serving Claude, Gemini and GPT
  models). A route is `proxy` when the instance is marked so (it reuses another vendor's subscription through a local
  proxy), or when an unlisted driver serves another vendor's model. T3 does not show base URLs, so `/pr-setup-machine`
  asks.
- **Options per model, not per provider.** Inside one instance, one model takes `effort`, another
  `reasoning_effort`. Cost defaults are set on purpose (`fastMode` off unless a role asks; a context window that
  fits the role's compaction point).
- **Approvals** are owner answers to gaps, tied to `policyHash`. A policy change drops the approvals for the changed
  roles.

### `aos-models.py pick <role>`

Prints one line per agent to start, and never fails:

```
PICK|delegate|instance=grok|model=claude-opus-5-5|options=effort=high,fastMode=false,contextWindow=300k
PICK|native|model=claude-opus-5-5|effort=high
PICK|self|effort=high
PICK|note|<text>
PICK|gap|security-lead|wanted=gemini-4-neon|candidates=gpt-6.2-sol,claude-fable-5-2|ask=owner
```

Rules, in code:

1. For each wanted model, in policy order: find a route. Under T3: an enabled instance with the model, `via` first,
   then the seat's own instance. Without T3: the current harness's `native` list.
2. A route is the seat's own instance and model → `PICK|native` (cheaper, keeps the cache).
3. No route, but an approval exists → the approved model, plus a `PICK|note`.
4. No route and no approval → `PICK|gap`. Never a silent skip.
5. No policy file, or no machine file in a child seat → `PICK|self`.
6. Proxy routes are dropped under `policy: official`. Routes to an `avoid`ed harness are dropped (see below).

What a seat does with each line comes from the runbook: `delegate` → `delegate_task` under T3; `native` → the
harness's own subagent tool; `self` → its own model. The skill prose says only: "Run `aos-models.py pick <role>`.
Start one agent per `PICK` line, with exactly its fields. Never choose a model or harness yourself."

**A gap:**

- A top-level seat with the owner present asks: "Policy wants Neon for security reviews. This machine cannot run it.
  Use GPT 6.2 Sol, Fable 5.2, or hold?" The answer is recorded with
  `aos-models.py approve <role> <model> --session|--machine`. `--session` (the default) writes the working table in
  `state/`; `--machine` writes `config.local.json`.
- A delegated seat holds that one dispatch, sends the `gap` line to its parent, and goes on with other work.

**Quota.** The owner says "Claude quota is low until 9am". The director writes one working-table line:
`{ "avoid": ["claude"], "until": "<time>", "why": "owner: quota" }`. Every role resolves again. A model with another
route (for example Opus through Grok Build) moves there. Changes apply at the next dispatch, never to a running seat:
a switch mid-session rewrites the whole prompt cache.

**`aos-models.py explain <role>`** shows the chain: wanted, found routes with tags, dropped routes and why, avoids,
approvals, chosen.

### `aos-setup.py check`

Runs inside the loader. No MCP. One line:

| State | Cause | Effect |
|---|---|---|
| `ok` | — | — |
| `missing-machine` | No `config.local.json` | A **new top-level session** stops: "Run `/pr-setup-machine`." Running seats and children go on (`PICK|self` where needed). |
| `broken` | A file does not parse, or its `schema` is newer than the tool | Same as `missing-machine`. |
| `policy-changed` | `policyHash` differs from `config.json` | Goes on. Unmet roles turn into gaps. One `NOTE`. |
| `stale` | Discovery older than 14 days, or pr-skills newer than the file | Goes on. One `NOTE`. |
| `degraded` | A used instance is disabled, or a dispatch failed (`aos-models.py mark-failed <instance>`) | Goes on. `pick` skips it. One `NOTE`. |
| `missing-policy` | No `config.json` | Built-in policy. One `NOTE` suggesting `/pr-setup`. |

Tools read the current schema and the one before it. An update that adds a field makes files `stale`, never `broken`.
Only `check`, in a fresh top-level session, can stop work. `pick` never stops a running seat.

## 6. The setup skills

**`/pr-setup`** (repo policy, shipped by PR):

1. Show the current `config.json`, or the built-in policy.
2. Offer presets (one vendor; mixed; two-vendor security), then edit per role: models in order, effort, `all`, `via`,
   and `policy`.
3. Check model names against the catalog the skills ship (model id → vendor, tier).
4. If a machine file exists, show which roles this machine cannot meet. Inform only.
5. Write `config.json` and open a docs-only PR.
6. If `config.local.json` is missing, stale, or has another `policyHash`, go on into `/pr-setup-machine`.

**`/pr-setup-machine`** (this machine, never committed):

1. No `config.json`: stop and say "Run `/pr-setup` first", unless the owner says to use the built-in policy.
2. Discover. Under T3: `orchestrator_capabilities` (the short list, then one `search` per model the policy names,
   because the short list leaves models out). Also the harness list commands it finds (for example `grok models`).
3. Ask which instances this repo may use, and which go through a proxy.
4. Walk each gap: approve a substitute, or leave it to ask every time.
5. Optional smoke test: one "reply OK" task per chosen route.
6. Write `config.local.json` with `policyHash`, then run `check`.

The director may suggest either skill after a `NOTE`. It never runs them: both ask the owner questions. Only this
skill calls MCP for config. Normal runs never do.

## 7. Reads through `pick`

Today the review owner, the security lead, the design council and the director's readers start reads with the Claude
Code `Agent` tool, which runs only Claude models. They change to `pick`:

- `PICK|native` → the harness's own subagent tool (as today in Claude Code).
- `PICK|delegate` → a read-only `delegate_task` child under T3; its answer arrives as a wake.
- `all` roles (security reviewers, council members) start one read per line.
- `review-reader` may set `"avoid": "implementer"` in policy: a review read prefers a provider other than the PR's
  implementer.

## Prompt caching

Measured in one consumer fleet over 24 hours:

- A new seat reuses only the prompt prefix before its first session-specific byte: about 17k tokens (tool
  definitions and the fixed system prompt). The environment block, instruction files, brief and skill reads follow
  and are written fresh. Seats cannot reorder the harness's prompt, so cross-session preloading is not a lever.
- Startup writes are under 1% of all cache writes. Cache reads of long contexts are about half of the weighted cost.
- The loader runs again after each compaction. Role-filtered runbooks keep that re-read small.
- Caches are per model and per account. Model and harness changes happen at seat boundaries only.

## Tests and release gates

1. **Tool-name guard.** No `SKILL.md` or role reference names `delegate_task`, `t3_`, the `Agent` tool, `TaskStop`,
   `Monitor` or `T3CODE`. Only `runtime/*.md` may.
2. **Matrix.** Every role × each harness × T3 on and off × config states (ok, missing-machine, stale, broken):
   loader stdout under 4 KB; the runbook within Read limits and ending in its marker; no `UNSUPPORTED` op without a
   fallback; no other vendor's model name in a no-T3 Claude Code runbook; `pick` always prints a usable line.
3. **Literal references.** The scan in part 2: a literal repo path in any `.md` that does not exist in this repo
   fails.
4. **Tokens.** Every token in the skills is in the token list. A render with fixture values leaves no `{{AOS_DOC_`.
   Render-then-merge keeps a local edit and does not flag token lines.
5. **Migrations.** Each `needed()`/`apply()` pair on a fixture repo of the old layout: applied once, a no-op the
   second time.
6. **Update flow.** `plan` and `run` against a fixture upstream with two tags, including a stop at each step.

## Rollout

One issue per part. One PR may carry several. No tag until all have landed.

| # | Part | Depends on |
|---|---|---|
| 1 | Config directory and migrations framework (`0001`) | — |
| 2 | Doc tokens, render-then-merge, the reference test, `0002`, the rule in README/CONTRIBUTING/AGENTS | 1 |
| 3 | Update flow: `plan`/`run`/`check`/`render`/`unrender`, repo commands, `CHANGELOG.md`, `MIGRATION.md` | 1, 2 |
| 4 | Runtime layer: operations, runbook pieces, loader file output, guards | — |
| 5 | Repo policy and machine capabilities: `config.json`, `config.local.json`, `pick`/`explain`/`approve`, `check`, `/pr-setup`, `/pr-setup-machine` | 1, 4 |
| 6 | Reads through `pick` | 4, 5 |

**Bootstrap from v0.1.x.** The installed v0.1.x updater has no `plan`, `run` or migrations. The first update is by
hand, and `MIGRATION.md` lists it:

1. Run the old updater to the new tag (`aos-skills-update.py --tag vX.Y.Z`).
2. Run the new `aos-skills-migrate.py`.
3. Run the new `aos-skills-update.py check`. It must exit 0.
4. Commit everything in one PR.
5. Run `/pr-setup`, then `/pr-setup-machine`.

Every later update is `aos-skills-update.py run`.

## Open decisions

1. `--session` as the default answer to a gap (recommended), or `--machine`.
2. The `stale` age: 14 days (recommended).
3. `AOS_DOC_AGENTS` as the one default exception (`AGENTS.md`), or a `policy/agents.md` stub.
4. The tier catalog: shipped by pr-skills (recommended), with per-repo additions in `config.json`.
5. A full-catalog option in T3's `orchestrator_capabilities`, and a CLI form of it, would let a script refresh
   capabilities. That is a T3 request, outside this repo.
6. Whether Grok Build's own subagents can run a chosen model. If yes, a Grok Build seat without T3 can run
   multi-vendor reads.
