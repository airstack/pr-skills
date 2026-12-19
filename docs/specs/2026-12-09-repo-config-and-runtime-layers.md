# Repo config, doc tokens, update flow and runtime layers

**Status:** Superseded for consumer layout and configuration file formats by [Consumer configuration and installation layout](2026-12-18-config-layout.md). Other sections remain historical guidance.

**Issues:** #86 (part 1), #87 (part 2), #88 (part 3), #89 (part 4), #90 (part 5), #91 (reads), #93 (release-blocker cleanup).

**Tag:** v0.2.0

## Summary

The pr-* skills assume one repo layout (`docs/agents/`, `docs/DEVELOPMENT.md`, `AGENTS.md`), one harness (Claude
Code), one runtime (T3 Code) and one model family (Claude). Their config files sit in the target repo's root. This
spec removes those assumptions before a general release. It has five parts:

1. **One directory** for all pr-skills files in a target repo: `.aos-pr-skills/`.
2. **Doc tokens.** Skills cite repo docs as `{{AOS_DOC_<NAME>}}`. The update tool renders each token into the repo's
   own path. There is no runtime lookup.
3. **An update flow** that works in any repo: `aos-skills-update.py plan|run|check|render|unrender|bootstrap`,
   commands a repo can override, a migrations framework, `CHANGELOG.md` and `MIGRATION.md`.
4. **A runtime layer.** Skills name operations ("start a seat"), never tools. A loader writes one runbook file per
   role, harness and runtime.
5. **Repo policy and machine capabilities.** A committed `config.json` says which models fill which roles. A
   gitignored `config.local.json` says what this machine can run. `aos-models.py pick` merges them and prints the
   agents to start. Two interactive skills write the files: `/pr-setup` and `/pr-setup-machine`.

All parts land in one tag. The first update to that tag uses `bootstrap` (see "Rollout").

## Glossary

| Term | Meaning |
|---|---|
| harness | The agent program a session runs in: Claude Code, Codex, Grok Build, Antigravity, Pi, OpenCode. |
| runtime | The harness plus whether T3 Code runs it (T3 on or off). |
| T3 instance | One provider as configured in T3. Its `providerInstanceId` is the name the user gave it. |
| driver | The code that runs a T3 instance (`driverKind`). Two instances can share one driver. |
| route | A model plus the harness or T3 instance that would run it. |
| seat | A long-running agent with a role skill (implementer, review owner, merger, …). |
| read | A one-answer agent that posts nothing (a review read, a reader, a council member). |
| primary checkout | The checkout that owns the repo's `.git`. Worktrees share it. |

## Goals

- Any repo layout. A repo keeps its docs where they are.
- Any harness that can run the skills. A multi-model harness keeps all its models.
- With T3 Code or without it. T3 is the main path and gets the most care: cross-vendor routes, and seats in their own
  threads. Without T3, a session uses its harness's own subagent tool, and the skills still work in any harness.
- Team-shared model choices per repo, with no silent fallback away from them.
- Terms-of-service control: a repo can refuse routes that reuse one vendor's subscription in another vendor's harness.
- Weak models make no model or harness choice at run time. They copy fields from one line.
- Normal skill runs stay as cheap as today: no MCP calls and no big tool output at load or dispatch.
- A pr-skills update never stops work in flight.

## Non-goals

- Automatic quota detection. The owner says "this harness is low on quota". The top-level seat the owner talks to
  records it (see "Quota").
- A machine-wide (per user) config layer. Skills install per repo. A newer pr-skills in one repo could break a shared
  file. All config is per repo.
- Legacy reads of old paths in runtime code. Only the migrations and `bootstrap` know the old paths.

## 1. The `.aos-pr-skills/` directory

```
.aos-pr-skills/
  .gitignore             # committed: state/ and config/*.local.*
  config/                # committed, except *.local.*
    pr-skills.env        # fleet settings that scripts source (was the root .aos-pr-skills.env)
    pr-skills.lock       # installed tag, file blobs, token values, patch lines (was .aos-pr-skills.lock)
    config.json          # repo policy: models and effort per role (/pr-setup)
    config.local.json    # this machine: routes, options, approvals (/pr-setup-machine); ignored
  policy/                # committed: the repo's policy docs, by default (see part 2)
  state/                 # ignored: what the fleet writes at run time (was .aos/)
```

### Where tools read each file

- **Gitignored files are read from the primary checkout only.** A worktree has no `config.local.json` and no
  `state/`.
- **`config.json` is read from the primary checkout only.** A branch that edits it (for example a `/pr-setup` PR) is
  not live until it merges.
- **`pr-skills.env` and `pr-skills.lock`** are read from the caller's checkout first, then from the primary checkout.
  This is today's lookup (`aos_env.py`, `lib/aos-env.sh`), with the new path. `AOS_PR_SKILLS_ENV` and
  `AOS_SKILLS_LOCK` still override.

### Other rules

1. The `.gitignore` inside the directory makes it self-contained. A fresh install needs no pr-skills line in the root
   `.gitignore`. A repo that moved from v0.1.x keeps its old root lines while `AOS_DIR` points outside
   `.aos-pr-skills/` (see `0001`).
2. `AOS_DIR` still moves the state directory. Its default changes from `.aos` to `.aos-pr-skills/state`. Every path
   into state is built from `aos_dir()`, never written literally.
3. The env file stays shell-sourced. Scripts source it today. JSON would make every shell script need a parser.
4. Env keys match `AOS_[A-Z_]+` everywhere (env readers, the token renderer, tests). No digits.
5. New settings in `pr-skills.env`, each optional: `AOS_APPROVAL_UNTIL` (default `24h`: how long an `approve --until`
   lasts when no time is given), `AOS_MACHINE_STALE_DAYS` (default `14`: when `check` calls `config.local.json`
   stale) and `AOS_QUOTA_RETRY` (default `24h`: when `pick` offers a route that failed on quota again).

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

The update tool renders each token when it installs or updates the skills:

```md
Which suite to run: `docs/agents/testing.md`, "Which command".
```

### The rule

This text goes in pr-protocol `SKILL.md`, and in this repo's `README.md`, `CONTRIBUTING.md` and `AGENTS.md`. Many
people point their agent at `AGENTS.md` only. This repo has no `CONTRIBUTING.md` yet: part 2 creates it.

> `{{AOS_DOC_X}}` means the path set for `AOS_DOC_X` in `.aos-pr-skills/config/pr-skills.env`. If the key is not set,
> the path is `.aos-pr-skills/policy/<x>.md`. `<x>` is the key's suffix in lower case with dashes
> (`AOS_DOC_ISSUE_TRACKER` → `issue-tracker.md`). One exception: `AOS_DOC_AGENTS` defaults to `AGENTS.md`.

So a token that leaks through unrendered costs one lookup. An agent that reads this repo directly can resolve every
token by hand, for example to hand-merge an upstream change.

### Why this form

- The token is the key. No rule maps a token name to a key.
- It cannot collide. No Markdown file in the skills has `{{` today. The `{{…}}` text in the skills is in scripts only
  (Python format strings, `gh` templates, GitHub Actions expressions), and scripts are not rendered. The renderer
  matches only `\{\{AOS_DOC_[A-Z_]+\}\}`.
- `${AOS_DOC_X}` was rejected. It looks like shell, and the skills hold shell snippets with real variables.

### Writing rules (upstream)

1. A token stands alone. Never put it in backticks. The renderer writes the backticks. For a `path#Section` value it
   writes `` `path`, "Section" ``.
2. Tokens appear only in Markdown: skills, references and templates. Never in scripts. In Markdown: never in a code
   block with a language (shell, Python, JSON…); a plain fence that holds a prose template may hold tokens. Scripts
   read the env file at run time.
3. A section name after a whole-file token stays literal: `{{AOS_DOC_TESTING}}, "Which command"`. The repo keeps that
   section name.
4. A key that the skills follow with a literal section name is a **file key**. Its value must be a file, with no
   `#Section`. A key that the skills never follow with a section is a **section key**, and its value may name a
   section. The token list marks each key. `check` refuses a section value on a file key.

### The token list

From the citations in the skills today (the implementation confirms the list against every citation):

| Key | Kind | Default | Today's citation |
|---|---|---|---|
| `AOS_DOC_TESTING` | file | `policy/testing.md` | `docs/agents/testing.md` (38 citations) |
| `AOS_DOC_ISSUE_TRACKER` | file | `policy/issue-tracker.md` | `docs/agents/issue-tracker.md` |
| `AOS_DOC_PR_IMPROVE` | file | `policy/pr-improve.md` | `docs/agents/pr-improve.md` |
| `AOS_DOC_PR_ISSUES` | file | `policy/pr-issues.md` | `docs/agents/pr-issues.md` |
| `AOS_DOC_PR_MERGE` | file | `policy/pr-merge.md` | `docs/agents/pr-merge.md` |
| `AOS_DOC_PR_REVIEW` | file | `policy/pr-review.md` | `docs/agents/pr-review.md` |
| `AOS_DOC_PR_SEATS` | file | `policy/pr-seats.md` | `docs/agents/pr-seats.md` |
| `AOS_DOC_PR_SECURITY` | file | `policy/pr-security.md` | `docs/agents/pr-security.md` |
| `AOS_DOC_DOMAIN` | file | `policy/domain.md` | `docs/agents/domain.md` |
| `AOS_DOC_AGENTS` | file | `AGENTS.md` | `AGENTS.md` |
| `AOS_DOC_DEVELOPMENT` | file | `policy/development.md` | bare `docs/DEVELOPMENT.md` |
| `AOS_DOC_WORKTREES` | section | `policy/worktrees.md` | `docs/DEVELOPMENT.md`, "Worktrees" |
| `AOS_DOC_TREES` | section | `policy/trees.md` | `docs/DEVELOPMENT.md`, "Trees" |
| `AOS_DOC_REVIEW_FOCUS` | section | `policy/review-focus.md` | `docs/DEVELOPMENT.md`, "Review focus" |
| `AOS_DOC_VERSIONS` | section | `policy/versions.md` | `docs/DEVELOPMENT.md`, "Versions" |
| `AOS_DOC_DOCS_ONLY_PRS` | section | `policy/docs-only-prs.md` | `docs/DEVELOPMENT.md`, "Docs-only PRs" |

Each default file gets a template under `references/templates/`. A citation of a directory (`docs/agents/`) becomes
prose ("the repo's policy docs") or a list of tokens.

### Render, then merge

The lock records each value used, and the rendered blob of each rendered file:

```
token AOS_DOC_TESTING docs/agents/testing.md
rendered <blob> .agents/skills/pr-protocol/SKILL.md
```

1. An update renders the locked tag and the new tag with the same values, then merges three ways against the working
   file. Token lines do not show as local edits.
2. `check` compares each working file with its `rendered` blob. It needs no upstream fetch, so it works in a worktree
   and in CI.
3. `render` re-renders the tree after a mapping change. Base: the old values from the lock. New: the current values.
4. `render --file <upstream file>` prints one upstream file with this repo's values and writes nothing. It is for a
   hand merge.
5. `unrender <file>` puts a rendered local edit back in token form, for an upstream PR. It works from the token text in
   the locked upstream blob, line by line, not from the values. Two keys that map to one file therefore stay apart.
   When the upstream line itself changed (so no line maps one to one), it refuses that line and prints
   `UNRENDER|refused|<file>:<line>|upstream line changed`. The person edits that line by hand.

### Fail closed, but never on a new key

- A key that matches the pattern but is not set renders by the default rule. A key added upstream never stops an
  update.
- A mapped file that does not exist prints `REF|missing|<key>|<path>`. A mapped `#Section` with no such heading prints
  `REF|missing|<key>|<path>#<section>`. Both make `check` exit 1.
- An installed file with `{{AOS_DOC_` left in it makes `check` exit 1.

### Tests that change (upstream)

- **New: literal references.** It scans every `.md` file under `.agents/skills/` for repo paths written literally. A
  path that does not exist in this repo, and is not a token, fails. Example: a literal `docs/agents/testing.md` fails,
  because this repo has no such file. Two exclusions: paths that resolve from the skill's own directory
  (`tests/test_skill_paths.py` checks those), and a short allow-list of paths outside any repo, kept in the test with a
  reason each: harness files (`settings.json`, `CLAUDE.local.md`), the `.aos-pr-skills/` layout itself, and example
  paths in code blocks. The release gate runs it.
- **Changed:** `test_every_doc_cite_in_the_skills_has_an_install_row` (`tests/test_pr_protocol_core.py`) matches
  literal citations. It changes to tokens: every token in the skills has a row, and every row has a token.
- **Changed:** the file and section table in `install.md`, "Write the docs the skills cite", is keyed by token.

## 3. The update flow

### Commands

`aos-skills-update.py` stays the one entry point. Its old flags (`--tag`, `--base`, `--check`, `--render`, `--unrender`) go away. `MIGRATION.md`
lists the change, because repo wrappers call them.

```
aos-skills-update.py plan [TAG]       # writes nothing: what an update to TAG means for this repo
aos-skills-update.py run [TAG]        # runs the repo's steps in order; stops at the first failure
aos-skills-update.py check            # local edits, pending migrations, tokens, missing refs, a newer tag
aos-skills-update.py render [--file F]
aos-skills-update.py unrender F
aos-skills-update.py bootstrap        # the first update from v0.1.x (see "Rollout")
```

`plan` and `run` read `CHANGELOG.md` and `MIGRATION.md` from the **new** tag, through the upstream clone the tool
keeps:

```
FROM|v0.1.22
TO|v0.2.0
CHANGELOG|<entries after FROM, up to TO>
MIGRATION|<actions after FROM, up to TO>
RUN|preview|<cmd>
RUN|update|<cmd>
RUN|migrate|<new tree>/aos-skills-migrate.py
RUN|verify|<cmd>
```

`run` prints `STEP|<name>|ok|…` per step, then `RESULT|ok` or `RESULT|stopped|<step>|<what to do>`. Exit codes keep
the repo contract: 0 goes on, 1 is a stop, 2 is a broken read.

The built-in preview and merge are two more commands, `aos-skills-update.py preview [TAG]` and `merge [TAG]` (#88).
`RUN|preview` and `RUN|update` name them, and a repo wrapper calls them. A wrapper must not call `run`: `run` would
call the wrapper again. `check` prints the newer tag as `BEHIND|tag=<locked> newest=<tag>`. It does not change the exit
code.

### Who runs an update

pr-protocol `references/install.md`, "Update the skills", is the one place an agent reads:

1. Run `aos-skills-update.py run [TAG]`.
2. Put its `plan` lines in the PR body.
3. Follow the repo's "Sync" section in its improve policy doc (token `AOS_DOC_PR_IMPROVE`).

A repo with no wrapper needs no setting and no doc beyond that. Today no skill owns an update. This makes
`install.md` that owner.

### Repo overrides

A repo with its own wrapper sets its commands in `pr-skills.env`. Each one is optional:

```sh
AOS_SKILLS_PREVIEW_CMD="./scripts/update-skills.sh --dry-run {tag}"
AOS_SKILLS_UPDATE_CMD="./scripts/update-skills.sh {tag}"
AOS_SKILLS_VERIFY_CMD="./scripts/check-skills.sh"
```

The defaults: the built-in preview, the built-in merge, and `aos-skills-update.py check`. A wrapper that calls the old
flags must change in the same PR as the update.

### Migrations

- `pr-protocol/migrations/NNNN-<name>.py`. A module has one or two parts, each a pair of a state check and an
  action that is safe to run twice:
  - **repo part** (`repo_needed`, `repo_apply`): committed files. It runs once, in the update worktree, and its
    changes reach every machine in the update PR.
  - **machine part** (`machine_needed`, `machine_apply`): gitignored files in the primary checkout. It must run on
    **every** machine, because the update PR cannot carry gitignored files. It may only create or copy. It never
    deletes, moves or overwrites a file.
- `aos-skills-migrate.py [--repo|--machine]` runs each part whose check is true, in id order (default: both).
  Output: `MIGRATE|applied|<id>|repo|…` or `…|machine|…`, `MIGRATE|none`, `MIGRATE|refused|<id>|<part>|<reason>`. It
  writes files and commits nothing.
- `check` exits 1 with `MIGRATE|pending|<id>|repo|run aos-skills-migrate.py` while a repo part is needed. A missed
  repo migration cannot merge. `check` does not judge machine parts: CI has no primary checkout of a teammate.
- `run` and `bootstrap` run the **new** tree's `aos-skills-migrate.py` (both parts) after the merge, so the machine
  that did the update is done.
- **Other machines.** The loader runs `aos-skills-migrate.py --machine` before it prints anything, in every session.
  When a teammate pulls the update, their first seat on the new code applies the machine parts. The loader prints
  `MIGRATE|applied|<id>|machine|…` lines after `RUNTIME|`. A refused machine part makes `SETUP|broken` (see
  "`aos-setup.py check`"). The machine part is safe to run unasked because it only creates or copies.

State checks are used, not version numbers, because they give the same answer whatever path a repo took to get there.
The old updater refuses a lock line it does not know (`bad-lock`, exit 2). So after the update the old tool cannot
run against the new lock by mistake. That refusal is safe.

**`0001-config-dir`**

Repo part. `repo_needed()`: a committed root env or lock file exists, or `.aos-pr-skills/.gitignore` does not.

1. Resolve the env and lock paths as `settings()` does today, with `AOS_PR_SKILLS_ENV` and `AOS_SKILLS_LOCK`.
2. A committed env or lock file: `git mv` it to `.aos-pr-skills/config/pr-skills.env` or `pr-skills.lock`.
3. Write `.aos-pr-skills/.gitignore`. When the root `.gitignore` ignores the old env or lock file, the new file
   ignores it at its new path too. So the machine part's copy is not an untracked file in the primary checkout.
4. Pin the state directory: if the repo has the old layout (a root env or lock file in the index or in `HEAD`) and
   the env file has no `AOS_DIR` line, add `AOS_DIR=".aos"`. Not the root `.gitignore`: a v0.1.x install often has
   no `.aos/` line, because the scripts write `*` to `.aos/.gitignore`. The check reads committed files only, so the
   result is the same on every machine. Running seats keep their state. A fresh install has no old file, so it gets
   no pin.
5. Leave the root `.gitignore` as it is. Its old lines keep `.aos/` (and any gitignored root env file) ignored on
   every machine. `MIGRATION.md` lists their removal as a manual step for when `AOS_DIR` points inside
   `.aos-pr-skills/` and no old file is left.

Machine part. `machine_needed()`: the primary checkout has a gitignored root env or lock file, and no file at its
new path.

1. **Copy** each such file to its new path. Leave the old file. Seats on old branches still read it.
2. If the env copy has no `AOS_DIR` line, add `AOS_DIR=".aos"`. An old root file means the old layout (repo step 4).
   The repo part cannot pin a gitignored env file: the update worktree has none.

Never move `.aos/` itself. The repo moves it later, by changing `AOS_DIR` while no watch runs.

**`0002-doc-tokens`**

Repo part only. `repo_needed()`: the env file has no `AOS_DOC_*` line at all, and at least one old literal path from
the token list exists. A repo that later deletes a pin to use a default does not trigger it again.

`repo_apply()`: for each key whose old literal path exists, write the `AOS_DOC_*` line with that path. A repo keeps its
layout. A new repo gets the `policy/` defaults.

### `CHANGELOG.md` and `MIGRATION.md`

Both live in this repo's root and are written for agents. One section per tag:

```md
## v0.2.0 — <date>
### Breaking
- Config moved to `.aos-pr-skills/`. Migration `0001-config-dir` moves it.
### Interface
- New: `aos-models.py pick|explain|approve`, `aos-setup.py check`. New output prefixes: `PICK|`, `GAP|`, `SETUP|`.
### Fixed
- … (#N)
```

```md
## v0.2.0
- auto: 0001-config-dir — moves env and lock, writes .aos-pr-skills/.gitignore, pins AOS_DIR=".aos" (old layout).
  Each machine copies a gitignored root env file at its first seat on the new code (machine part).
- manual, later: remove the old root .gitignore lines once AOS_DIR points inside .aos-pr-skills/.
- auto: 0002-doc-tokens — pins the current doc paths as AOS_DOC_* lines.
- manual: a repo wrapper that calls --tag, --base or --check changes to plan, run or check.
- manual: run /pr-setup, then /pr-setup-machine.
- bootstrap, from v0.1.x only: see "Rollout".
```

`AGENTS.md`, "Release", changes: a release PR adds the tag's `CHANGELOG.md` and `MIGRATION.md` sections. The tag
message stays a one-line summary. `.github/workflows/release.yml` and `.github/scripts/release-notes.sh` take the
release page text from the tag's `CHANGELOG.md` section, not the tag message. They fail when the section is missing.

## 4. The runtime layer

### Operations, not tools

Skill prose names operations. Only runbook files name tools, env vars or harness features. The operations:

`start-seat` · `start-read` · `message-seat` · `stop-seat` · `background` · `wait` · `watch-pr` · `compact` ·
`link-pr` · `settle` · `schedule` · `discover` · `smoke-test`

**The form.** Skill text always writes an operation as `OP|<name>`, in backticks: "Mark the PR ready, then do
`OP|watch-pr` on it." Never a bare name. Reasons:

- It cannot collide. No skill, plugin skill (`plugin:skill`), slash command or tool name can hold `|`. A bare
  `watch-pr` could match a skill a user or repo installs, and a model could call that skill instead.
- Agents already read `PREFIX|` text as protocol to look up, not a thing to call: the scripts print `READ|`, `PICK|`,
  `SETUP|`.
- The runbook heading is the same text (`## OP|watch-pr`), so a search for what the model saw finds the section.

Forms not chosen: `op:x` and `aos:x` (the plugin-skill shape), `/x` (a slash command), `@x` (a mention or file),
`op.x` (a dotted tool name), `{{OP_X}}` (looks like a doc token that an install replaces).

**The rule**, near the top of pr-protocol `SKILL.md`:

> `OP|<name>` is an operation. Do it exactly as the runbook section `## OP|<name>` says. It is never a skill, command
> or tool with a similar name. In a Markdown table it is written `OP\|<name>`; it is the same operation. If the
> section says `UNSUPPORTED`, do the fallback the skill names next to the operation. If your runbook has no such
> section, read the runbook again (check for `RUNBOOK|end`). If the section is still missing, stop and say so.

The runbook section names the real tool, so the model gets the mapping from the runbook and never guesses it from
the name. For example, in `t3.md`:

```md
## OP|watch-pr
Call the T3 tool `watch_pull_request` with the PR URL. Then end your turn. T3 wakes you on reviews, checks and merge.
```

`discover` and `smoke-test` serve only `/pr-setup-machine`. They are operations because they need runtime tools
(T3's capability list, a T3 child, a harness subagent tool). So the setup skill stays free of tool names, like every
other skill.

The Roles table in pr-protocol `SKILL.md` gains an **ops** column: the operations each role uses. In a table, GitHub
Markdown ends a cell at a raw `|`, even inside backticks, so table cells write `OP\|<name>` (as
`pr-director/references/wake.md` already writes `MERGE-TURN\|held`).

`OP|start-seat` in every runbook puts the loader command with `--launched-by <launcher role>` in the seat's brief (see
"`aos-setup.py check`").

### Runbook pieces

```
pr-protocol/runtime/
  generic.md       # base for a harness with no file: each operation in plain words
  claude.md        # base: Claude Code
  codex.md         # base: Codex
  grok.md          # base: Grok Build
  antigravity.md   # base: Antigravity
  t3.md            # overlay: T3 Code
```

Each file has one `## OP|<name>` section per operation it supports. For each operation the role uses, the loader
takes:

1. the `t3.md` section, when T3 is on and the file has one; else
2. the harness's own section; else
3. the `generic.md` section.

`generic.md` covers every operation, so an unknown harness still gets a full runbook. A section may say
`UNSUPPORTED`; the skill then names its fallback.

`references/harness.md` goes away. Every rule in it moves to the matching operation section in the runtime files, or
to pr-protocol `SKILL.md` when it is not about tools. `EVERY_ROLE` in `aos_protocol.py`, `test_read_protocol.py` and
`pr-session-analyze/scripts/doc_reads.py` change with it.

### Detection

One shared library, `aos_runtime.py`, used by the loader and by every script:

- T3 is on when `T3CODE_THREAD_ID` is set.
- The harness comes from its own markers: `CLAUDECODE` for Claude Code. The implementation confirms the others. No
  marker: `harness=unknown`, and the runbook uses `generic.md`.
- `AOS_RUNTIME=<harness>` and `AOS_T3=0|1` override detection, for tests.
- Scripts follow the same detection. For example, `T3|…` lines print only when T3 is on.
- Runtime-specific defaults move behind it. Example: the T3 worktree root (`~/.t3/worktrees`, today a literal default
  in `worktree-size.sh` and `aos_transcripts.py`) comes from `aos_runtime.py`, and only when T3 is on.

### The loader

`aos-read-protocol.py <role>` keeps printing paths, never file text. It writes the assembled runbook to a file and
lists it like any other file:

```
RUNTIME|harness=claude|t3=yes
SETUP|ok
READ|<abs>/.agents/skills/pr-protocol/SKILL.md|tokens=1899
READ|<abs>/.agents/skills/pr-protocol/references/tags.md|tokens=959
READ|<abs aos_dir>/runtime/claude-t3-pr-implementer-<hash8>.md|tokens=…
READ|done|files=3
```

- **Why a file.** Claude Code passes at most 30,000 characters of Bash output to the model (`BASH_MAX_OUTPUT_LENGTH`,
  default). Above that, the model gets a 2 KB preview and a file path, which is easy to miss. Other harnesses have
  their own limits. A Read that is too big fails loudly instead.
- **Where.** Under `aos_dir()`, so it follows the `AOS_DIR` pin. The file name ends in a hash of its content.
- **Script paths.** The runbook names scripts by path from the checkout root (`.agents/skills/pr-protocol/scripts/…`),
  never by absolute path. A seat runs them from its own checkout root, so each seat uses its own branch's scripts.
- **Different branches.** The loader builds the runbook from the runtime pieces in the seat's own checkout. Two
  checkouts with different pieces (for example an update PR's worktree and `main`) make different content, so
  different file names. They never write one file with different bytes. Equal content gives one file.
- **Writes.** Atomic: write a temp file, then rename. The loader deletes runbook files not written for 7 days.
- **End marker.** The runbook's last line is `RUNBOOK|end|<role>|<hash>`. The skill says: if you did not see it, read
  the file again.
- **Order.** `RUNTIME|`, `SETUP|` and any `ROLE|unsupported` line come first, so they survive a cut.
- **Stable bytes.** No timestamps, session ids or worktree paths in the runbook text. It is re-read after each
  compaction, so it stays short and filtered to the role's operations.

### Roles a runtime cannot serve

- A director needs top-level threads. Without T3 the loader prints `ROLE|unsupported|pr-director|needs t3`. The skill
  tells the user to run one coordinator in board mode instead.
- A coordinator without T3 starts implementers as background subagents, at most two. It says at start that its seats
  end with the session.

### Install per harness

`install.md` is Claude Code only today. Part 4 scope:

| Piece | In this release |
|---|---|
| Skills directory | In scope. `install.md` gets one row per harness: the path where it finds skills (Claude Code: the `.claude/skills` link). The implementation confirms the path for Codex, Grok Build and Antigravity. A harness with no row: `install.md` says to point it at `.agents/skills` by hand. |
| Hooks (`.claude/settings.json`) | Claude Code only. Hooks stay optional. Other harnesses run without them. |
| Auto-compact (`aos-seat-hook.py`, `/compact`) | Claude Code only. In other harnesses the `OP\|compact` section says how to compact, or `UNSUPPORTED`. |
| Session analysis (pr-session-analyze) | Claude Code transcripts only, out of scope. The skill says so, and prints `ANALYZE\|unsupported\|<harness>` for another harness. |

## 5. Repo policy and machine capabilities

### Role keys

| Role key | Kind | Skill | Where it calls `pick` |
|---|---|---|---|
| `coordinator` | seat | pr-coordinator | the director's launch |
| `designer` | seat | pr-designer | the director's launch |
| `implementer` | seat | pr-implementer | the coordinator's dispatch |
| `review-owner` | seat | pr-review-owner | the coordinator's dispatch |
| `review-reader` | read | pr-review-subagent | the review owner's round |
| `security-lead` | seat | pr-security-review | the director's launch of the reviewers |
| `security-slice` | read | (read) | the security lead's fan-out |
| `council` | read | (read) | the director's design council |
| `reader` | read | (read) | the director's readers |
| `merger` | seat | pr-merger | the coordinator's dispatch |

The kind is fixed in code, not in config. A seat needs its own thread (to get messages and watch PRs) and outlives
the session that started it. A read answers once.

### `config.json` (committed): what the team wants

```jsonc
{
  "schema": 1,
  "allowProxy": false,
  "roles": {
    "implementer":   { "models": ["claude-opus-5-5"], "need": "first", "effort": "medium", "via": ["grok", "claude"] },
    "review-reader": { "models": ["gemini-4-neon", "claude-opus-5-5"], "need": "first", "effort": "high",
                       "differFrom": "implementer" },
    "security-lead":  { "models": ["claude-opus-5-5"], "need": "first", "effort": "high" },
    "security-slice": { "models": ["claude-opus-5-5", "gemini-4-neon"], "need": "all", "effort": "high" },
    "merger":        { "models": ["claude-sonnet-5-5"], "need": "first", "effort": "medium" }
  }
}
```

- `models`: models the team accepts, in order.
- `need`: `first` = the first model this machine can run. `all` = every listed model must run (for example two
  independent security reviewers). `all` is for **read** roles only: the seat that fans out the reads joins their
  answers and posts once. On a seat role, `/pr-setup` refuses `all`, and `pick` treats it as `first` with a
  `NOTE|<role>: need all is for reads; used first` line.
- `effort`: generic (`low`, `medium`, `high`). The machine file maps it to each model's own option key.
- `via`: a **preference** for harness kind (billing, quota). It never makes a gap: a machine without Grok runs Opus
  through Claude Code. The model is policy; the harness is a preference.
- `differFrom`: prefer a vendor other than the one that filled the named role on the same PR. It needs the PR:
  `pick <role> --pr N`. `pick --pr N` records the route of its first `PICK|` line in `state/models/filled.json`
  (key: PR and role; a later pick overwrites). When the named role has no record for that PR, or `pick` got no
  `--pr`, there is no preference and no note.
- `allowProxy`: `false` drops proxy routes (see "Route tags").
- A role with no entry, or a repo with no `config.json`, uses the built-in policy:

```jsonc
{ "schema": 1, "allowProxy": false,
  "roles": { "*": { "models": ["@top"], "need": "first", "effort": "medium" },
             "council":        { "models": ["@top"], "need": "all", "effort": "high" },
             "security-slice": { "models": ["@top"], "need": "all", "effort": "high" } } }
```

  The council and the security slices read on every top-tier model the harness can run, so their independent reads
  are not one model by default (#91). A `"*"` entry in `config.json` sets them too. The design gate, not the policy,
  sets the council's size (pr-director `references/seats.md`, "Designs").

`@top` means the top-tier models in the catalog (see "The model catalog") that the seat's own harness can run.

### `config.local.json` (gitignored): what this machine can run

```jsonc
{
  "schema": 1,
  "discoveredAt": "<time>",
  "roleHashes": { "implementer": "sha256:…", "security-lead": "sha256:…" },
  "instances": {
    "grok":        { "driver": "cursor",      "tag": "native", "models": ["grok-4.7", "claude-opus-5-5", "gemini-4-neon"],
                     "unusable": { "claude-opus-5-5": { "class": "quota", "reason": "<summary>", "at": "<time>",
                                                        "until": "<time>" } } },
    "claudeAgent": { "driver": "claudeAgent", "tag": "native", "models": ["claude-opus-5-5", "claude-sonnet-5-5"] },
    "codex":       { "driver": "codex",       "tag": "proxy",  "models": ["gpt-6.2-sol", "gemini-4-argon"] }
  },
  "options": {
    "grok/claude-opus-5-5": { "effort": "{effort}", "fastMode": false, "contextWindow": "300k" },
    "grok/gemini-4-neon":   { "reasoning_effort": "{effort}" }
  },
  "harnessModels": {
    "grok":   [{ "model": "grok-4.7", "slug": "grok-4.7-{effort}", "efforts": ["low", "medium", "high", "xhigh"] },
               { "model": "gemini-4-neon", "slug": "gemini-4-neon-{effort}", "efforts": ["low", "medium", "high"],
                 "unusable": { "class": "quota", "reason": "<summary>", "at": "<time>", "until": "<time>" } }],
    "claude": [{ "model": "claude-opus-5-5", "slug": "claude-opus-5-5" }]
  },
  "catalog": { "gemini-4.1-neon": { "vendor": "google", "tier": "top" } },
  "approvals": [
    { "role": "security-lead", "wanted": "gemini-4-neon", "use": "gpt-6.2-sol",
      "roleHash": "sha256:…", "quote": "<owner's words>", "at": "<time>" }
  ]
}
```

- **Instance id and driver.** For example, an instance named `grok` may use the driver `cursor`. The driver says what
  the harness is: its home vendor, whether it serves many vendors, and which runbook pieces apply. The instance id is
  what a dispatch targets. A name in config matches an instance id first, then a driver alias (`claude`, `codex`,
  `grok`, `antigravity`, `pi`, `opencode`).
- **`harnessModels`**: the models each harness's own subagent tool can run, for sessions without T3. A harness's
  subagent tool may name models in its own way. Grok Build's `Task` tool takes a `model` slug with the effort in it
  (`grok-4.7-low`, `gemini-4-neon-high`), and it offers fewer models than `grok models` lists. T3 does not use these
  slugs: a `delegate_task` child takes the bare model id, with the effort as an option. So each entry records
  the slug form and the efforts the tool accepts:

  ```jsonc
  "harnessModels": {
    "grok":   [{ "model": "grok-4.7", "slug": "grok-4.7-{effort}", "efforts": ["low", "medium", "high", "xhigh"] }],
    "claude": [{ "model": "claude-opus-5-5", "slug": "claude-opus-5-5" }]
  }
  ```

- **Listed is not usable.** A harness or T3 can list a model that the account's plan does not cover. On one Grok Build
  plan, Claude and Gemini models were listed, but a call failed with "not included in your weekly usage". The same
  happened through T3: a `delegate_task` child on that instance with `claude-opus-5-5` or `gemini-4-neon` ended
  `failed` with that summary, and one with `grok-4.7` completed. Only the smoke test (see `/pr-setup-machine`) shows
  what runs.
- **`unusable`**: a route that failed the smoke test. For a T3 route it sits in `instances.<id>.unusable.<model>`;
  for a harness route, on the `harnessModels` entry. It holds a **class**, the failure text and times:

  | Class | When | Expiry |
  |---|---|---|
  | `quota` | A usage or plan-limit message ("not included in your weekly usage", "buy credits"). The text cannot tell a used-up weekly quota from a model the plan never covers, so both count as `quota`. | `until` = now + `AOS_QUOTA_RETRY` (default `24h`) |
  | `not-in-plan` | The owner says the plan never covers the model. | none |
  | `bad-id` | The instance or tool refused the model id or slug. | none |
  | `disabled` | The instance is disabled or missing. | none |

  `pick` skips an unusable route until its `until`. After that it offers the route again. If the dispatch fails
  again, `mark-failed` records it with a new expiry. `/pr-setup-machine` tests every unusable route again when it
  runs. `mark-failed` uses the same classes, so the `degraded` row and this field agree.
- **`roleHashes`**: a hash of each role's entry in `config.json` when this file was written. A change to one role drops
  only that role's approvals.
- **Options per model, not per instance.** Inside one instance, one model takes `effort` and another
  `reasoning_effort`. Cost defaults are set on purpose: `fastMode` off unless a role asks, and a context window that
  fits the role's compaction point.

### Route tags

| Tag | When |
|---|---|
| `native` | The harness bills the model on its own plan. Either the driver's home vendor sells the model, or the driver is in the built-in table of multi-vendor harnesses (for example Grok Build, which serves Claude, Gemini and GPT models). |
| `proxy` | `/pr-setup-machine` marked the instance as a proxy (it reuses another vendor's subscription), or an unlisted driver serves another vendor's model. |

T3 does not show base URLs, so `/pr-setup-machine` asks which instances go through a proxy.

### Writers

| File | Written by | How |
|---|---|---|
| `config.json` | `/pr-setup`, by PR | — |
| `config.local.json` | `/pr-setup-machine`, `aos-models.py approve --machine` | temp file, rename, under a lock file |
| `state/models/working.json` | `aos-models.py approve --until`, `avoid`, `mark-failed` | same; each entry has an expiry |

### `aos-models.py pick <role>`

Prints the routes to start. `pick` chooses the route. The runbook's `OP|start-seat` or `OP|start-read` section says how to
start it.

```
PICK|t3|kind=seat|instance=grok|model=claude-opus-5-5|opt.effort=high|opt.fastMode=false|opt.contextWindow=300k
PICK|harness|kind=read|model=grok-4.7|effort=high|slug=grok-4.7-high
PICK|self|kind=read|effort=high
NOTE|security-slice: gemini-4-neon → gpt-6.2-sol (approved <time>)
GAP|security-slice|wanted=gemini-4-neon|candidates=gpt-6.2-sol,claude-fable-5-2|ask=owner
```

- `PICK|t3`: a T3 route on that instance, with those fields. A seat starts in its own T3 thread or child; a read
  starts as a read-only T3 child.
- `PICK|harness`: the harness's own subagent tool. Pass `slug` as the tool's model name. `pick` fills in the
  `harnessModels` template, so no agent builds a slug. When the role's effort is not in the entry's `efforts`,
  `pick` uses the nearest one the entry accepts and prints `NOTE|<role>: effort <wanted> → <used> on <model>`. An
  entry with no template prints `slug=<model id>`.
- `PICK|self`: the caller's own model and harness.
- `NOTE|`: tell the user; start nothing.
- `GAP|`: start nothing for that model; follow "Gaps".

**Exit codes.** `pick` exits 0 in every config state. A file that does not parse, or no config at all, gives the
built-in policy, or `PICK|self` with one `NOTE|` that names the problem. An unknown role key uses the built-in policy,
with a `NOTE|`. Exit 2 is only for a usage error (no role argument). Exit 1 is never used: `pick` never stops a seat.

**One rule for the skill prose:** "Run `aos-models.py pick <role>`. Start one agent per `PICK|` line, with exactly its
fields. Act on `NOTE|` and `GAP|` lines as the runbook says. Never choose a model or harness yourself."

**How `pick` chooses** (in code):

1. For each model in `models`, in order:
   1. Under T3: list the enabled instances that have the model. Drop proxy routes when `allowProxy` is false. Drop
      routes to an avoided harness.
   2. Order them: `via` first, then the seat's own instance, then the rest.
   3. A **seat** always gets `PICK|t3`, even on the caller's own instance and model: a subagent ends with its parent
      and has no thread for `OP|message-seat` or `OP|watch-pr`.
   4. A **read** whose first route is the caller's own instance and model gets `PICK|harness` (cheaper, keeps the
      cache). Else `PICK|t3`.
   5. Without T3: look in `harnessModels` for the current harness. Found: `PICK|harness`, for a seat too. The
      runbook's `OP|start-seat` then says "a background subagent; it ends with this session" (see "Roles a runtime
      cannot serve").
2. A model with no route but an approval: the approved model, plus a `NOTE|`.
3. A model with no route and no approval: `GAP|`.
4. `need: first` stops at the first model with a route. `need: all` (read roles only) handles every model. With
   `need: all`, the calling seat starts the reads it has and holds the gap ones. The work counts as done only when all have run, or the owner
   approves a change.
5. No `config.local.json` (a delegated child, or a machine before `/pr-setup-machine`): `pick` cannot tell the two
   apart, so one rule holds for both. A `need: all` **read** whose models are only `@top` uses the shipped and repo
   catalogs' top-tier models of the detected harness's home vendor: the own model (from `AOS_AGENT`) is
   `PICK|self`, each other one `PICK|harness` with its plain id as the slug and the role's effort. Every other case
   gives one `PICK|self`: a seat (so a seat under T3 never gets `PICK|harness`), a `need: first` read (it keeps the
   session's own model, its cost and its prompt cache), an entry that names its models, an unknown harness, or a
   harness whose vendor has no top-tier model in the catalog (#91).
6. `differFrom` (with `--pr`): the vendor is a property of the model, so all routes of one model share it. The
   preference works across models: with `need: first`, the first listed model that has a route and a vendor other
   than the recorded one wins. When none differs, the list order stands.
7. A value of the wrong type in a role entry (`via` not a list, an unknown `effort` or `need`, a `differFrom` that
   names no role key) or in a harness entry (`efforts`, `slug`) gives a `NOTE|` that names the field. `pick` then
   ignores the field, or uses `first` and `medium`. A machine file whose shape `pick` cannot read (for example an
   instance whose `models` is not a list) is `broken` in `check`, and `pick` gives `PICK|self` with a note.

**`aos-models.py explain <role>`** shows the chain: wanted, found routes with tags, dropped routes and why, avoids,
approvals, the choice.

**Other commands of `aos-models.py`.** The setup skills write and check files through them, so each write takes the
lock and the temp file:

| Command | What it does | Exit |
|---|---|---|
| `catalog` | One `CATALOG\|<id>\|vendor=…\|tier=…\|aliases=…\|layer=shipped\|repo\|machine\|here=yes\|no` line per merged catalog entry | 0 |
| `lint <config.json draft>` | `LINT\|error\|<role>\|<what>` (for example `need: all` on a seat), `LINT\|unknown-model\|<role>\|<model>`, `LINT\|unmet\|<role>\|<GAP line>` (this machine; inform only), then `LINT\|ok` | 1 on an error, else 0 |
| `save-machine <draft>` | Writes `config.local.json`: stamps `schema`, `discoveredAt`, the pr-skills tag (`skills`) and `roleHashes`. Fills `until` = now + `AOS_QUOTA_RETRY` on a `quota` entry with none. Prints `SAVE\|<path>`, or `SAVE\|refused\|<why>` (a shape error, or an `unusable` class not in the list) | 1 on a refusal, else 0 |

`approve`, `avoid` and `mark-failed` print `APPROVE|…`, `AVOID|…` or `FAILED|…` with the expiry and the file, or
`<CMD>|refused|<why>` with exit 1. They refuse a `--until` that is not in the future.

### Gaps

- **Owner in this chat** (a top-level seat whose last message came from the owner): ask. "Policy wants Neon for
  security reviews. This machine cannot run it. Use GPT 6.2 Sol, Fable 5.2, or hold?"
- **Owner not in this chat** (a delegated seat, or no owner message this sitting): hold that dispatch. Write the
  `GAP|` line to the board or the handoff as `needs-owner`. Go on with other work. A director that is up asks the
  owner when the owner returns.
- **Record the answer:** `aos-models.py approve <role> <model> --quote "<owner's words>"` with `--until <time>`
  (default: `AOS_APPROVAL_UNTIL`, which defaults to `24h`; written to `state/`) or `--machine` (written to
  `config.local.json`).
- **Never** run `approve` without an owner answer in this chat. The `--quote` is the proof.
- `approve` refuses a model that is not reachable on this machine. A model that discovery found on an instance here
  is reachable, even when no catalog lists it yet. It also refuses a reachable model with no usable route here
  (dropped as a proxy, avoided or unusable; the line says why), and a role whose `pick` has no gap: an approval
  answers a gap, and `pick` would never use one with none.

### Quota

The owner says "Claude quota is low until 9am". The top-level seat the owner talks to runs
`aos-models.py avoid claude --until <time> --quote "<owner's words>"`. Every role resolves again. A model with another
route (for example Opus through Grok Build) moves there. The change applies at the next dispatch, never to a running
seat: a switch mid-session rewrites the whole prompt cache.

### The model catalog

pr-skills ships a catalog: model id → vendor, tier (`top`, `mid`, `fast`) and aliases. Aliases cover a renamed id or
an id with a date suffix. Models change faster than tags, so two layers add to it, with the same entry form:

1. `config.json` `catalog`: team-wide entries (for example a new top model the team uses), committed.
2. `config.local.json` `catalog`: entries for this machine. `/pr-setup-machine` offers one for each model that
   discovery found with no catalog entry, and asks for its tier.

The merged catalog serves `@top` and `unknown-model`. A new model never waits for a pr-skills release.
`/pr-setup-machine` reports "name not found on any instance" apart from "no route". A model in no catalog layer and on
no instance can be named in `config.json`, but `check` reports it as `unknown-model`.

### `aos-setup.py check`

Runs inside the loader. No MCP. It prints one `SETUP|` line per true state, in the order of the table below (a stop
state comes first). The line format:

```
SETUP|ok                                  no other line
SETUP|<stop state>|stop|<what to do>      a session the owner started: exit 1
SETUP|<stop state>|go|launched by <role>  a launched seat (or `<role> goes on` for a setup skill or a review read)
SETUP|<state>|note|<what>                 every other state
```

`aos-setup.py check [--role <role skill>] [--launched-by <role>]` prints the same lines. The loader prints them after
`RUNTIME|` and any `MIGRATE|applied|` lines. Any error in the check itself gives `SETUP|broken`, never a traceback.
The setup skills and `pr-review-subagent` (a read a seat always starts) never stop at a setup state.

| State | Cause | Effect |
|---|---|---|
| `ok` | — | — |
| `missing-machine` | `config.json` exists, `config.local.json` does not | A **session the owner started** stops: "Run `/pr-setup-machine`." Launched seats and children go on (`PICK\|self`). |
| `broken` | A file does not parse, its `schema` is newer than the tool, or a machine migration refused | Same as `missing-machine`. |
| `missing-policy` | No `config.json` (with or without a machine file) | Goes on with the built-in policy. One note: "Run `/pr-setup` to set models for this repo." |
| `policy-changed` | A role's hash differs from `roleHashes` | Goes on. Unmet roles turn into gaps. One note. |
| `stale` | Discovery older than `AOS_MACHINE_STALE_DAYS` (default 14), the schema before the current one, a top-level field this tool does not know, or pr-skills newer than the file | Goes on. One note. |
| `degraded` | An instance in use is disabled, or a dispatch on it failed (`mark-failed <instance> <model> --class <class> --reason "<summary>"`, with an expiry; classes as in `unusable`). A plan-limit failure marks only that model on that instance. | Goes on. `pick` skips it until the expiry. One note. |
| `unknown-model` | `config.json` names a model in no catalog and on no instance | Goes on. One note. |

- An update never stops work. Right after an update, a repo has no `config.json`, so the state is `missing-policy`,
  which does not block.
- Tools read the current schema and the one before it. A new optional field makes a file `stale`, never `broken`.
- Only `check`, in a session the owner started, can stop work. `pick` never stops a running seat.
- **"A session the owner started"** is one whose loader command has no `--launched-by <role>`. Every `OP|start-seat`
  section puts that flag in the brief's loader command. So the coordinators a director launches after a `/pr-setup`
  PR merges do not stop: the director already passed this check, or stopped at it. The flag only skips a setup
  prompt. It grants nothing.

## 6. The setup skills

**`/pr-setup`** (repo policy, shipped by PR):

1. Show the current `config.json`, or the built-in policy.
2. Offer presets (one vendor; mixed; two vendors for security), then edit per role: models in order, `need`, effort,
   `via`, `differFrom`, and `allowProxy`.
3. Check model names against the catalog.
4. If a machine file exists, show which roles this machine cannot meet. Inform only.
5. Write `config.json` and open a docs-only PR.
6. Once the PR merges, if `config.local.json` is missing, stale, or its role hashes differ, go on into
   `/pr-setup-machine`. Not before: it would stamp the role hashes from the old `config.json`, and the next check
   would drop its approvals.

**`/pr-setup-machine`** (this machine, never committed):

1. No `config.json`: stop and say "Run `/pr-setup` first". The owner may answer "use the built-in policy" instead.
2. Do `OP|discover` (from its runbook). The T3 section: the capability list (the short list, then one
   search per model the policy names, because the short list leaves models out). Each harness section: its list
   command, if it has one (for example `grok models`).
3. Ask which instances this repo may use, and which go through a proxy.
4. Write a draft of the machine file in `state/`.
5. Smoke test, required: do `OP|smoke-test` once per chosen route, at the lowest effort, with a
   "reply OK" task. Also once per route in `unusable`. The runbook sections say:
   - **T3** (the main path): a T3 child that the caller waits for, with the route's instance, model id and options.
     A pass is status `completed` with the reply. A failure is status `failed`, and its summary holds the reason (for
     example "Claude Opus 5.5 is not included in your weekly usage…"). T3 reports no executed model for some drivers,
     so it cannot prove which model ran. The pass rests on the instance accepting the model id.
   - **A harness without T3:** its own subagent tool with the slug. Where the harness reports usage per model (for
     example `grok -p … --output-format json`), a pass also needs that record to name the expected model.
   - A failure is stored in `unusable`, with its class (see "config.local.json"). A pass removes the entry.
6. Write `config.local.json` with `aos-models.py save-machine <draft>`.
7. Walk each gap (`explain` per role): approve a substitute (`approve --machine`), or leave it to ask every time.
   This comes after the save: `approve` needs the machine file, and only routes that passed the smoke test count.
8. Run `check`.

The director may suggest either skill after a note. It never runs them, because both ask the owner questions. Only
this skill calls MCP for config, through its runbook. Normal runs never do. Both setup skills load the protocol like any
role (`aos-read-protocol.py pr-setup-machine`), so the tool-name guard covers them with no exemption.

## 7. Reads through `pick`

Today the review owner, the security lead, the design council and the director's readers start reads with Claude
Code's `Agent` tool, which runs only Claude models. They change to `pick`:

- `PICK|harness` → the harness's own subagent tool (as today in Claude Code).
- `PICK|t3` → a read-only T3 child. Its answer arrives as a wake.
- `need: all` roles (security slices, council members) start one read per `PICK|` line.

## Prompt caching

Indicative numbers from one consumer fleet over 24 hours:

- A new seat reuses only the prompt prefix before its first session-specific byte. That is about 17k tokens: the tool
  definitions and the fixed system prompt.
- Seats cannot reorder the harness's prompt. So preloading the next seat's cache is not a useful lever.
- Startup writes are under 1% of all cache writes. Cache reads of long contexts are about half of the weighted cost.
- The loader runs again after each compaction. Short, role-filtered runbooks keep that re-read small.
- Caches are per model and per account. Model and harness changes happen at seat boundaries only.

## Tests and release gates

1. **Tool-name guard.** No `SKILL.md` or role reference names `delegate_task`, `t3_`, `TaskStop`, `Monitor`,
   `T3CODE` or `CLAUDE_CODE_SESSION_ID` (pr-director uses it today). For the Claude Code subagent tool it matches only
   `` `Agent` `` and `Agent tool`, because a bare "Agent" is normal prose. Only `runtime/*.md` may name them.
2. **Operation form.** The guards read `OP\|<name>` in a table cell as the same as `OP|<name>`. They fail on a raw
   `|` inside a table cell. Every `OP|<name>` in skill text names a known operation and has a section in `generic.md`. No
   runtime file has a section for an unknown operation. No skill text writes an operation name bare in a code span
   (`` `watch-pr` `` without `OP|`).
3. **Repo-command guard.** No skill text tells a seat to **run** a command that only one consumer repo has (a
   `just` recipe, `pnpm …`, `vitest …`, a repo script). Scripts must not **call** one either; the `AOS_*_CMD` keys
   carry such commands. The guard looks at commands to run: code spans and code blocks in skill text that start a
   command line, and `subprocess`/shell calls in scripts. It does not match tool names in prose. Allow-list, each with
   its reason in the test: output parsers that read a test runner's **output** (`known-red.py`, the test-run patterns
   in pr-session-analyze, the output format in `pr-merger/SKILL.md`), and the `AOS_*_CMD` defaults. The
   literal-reference test (part 2) catches paths only. This guard keeps the release-blocker cleanup (see "Rollout")
   from coming back.
4. **Matrix.** Every role × each harness (and `unknown`) × T3 on and off × each `check` state:
   - loader stdout under 4 KB;
   - the runbook within Read limits and ending in its marker;
   - no operation without a section or a named fallback;
   - the role's **ops** column, the `OP|` uses in that role's skill text, and the sections in its runbook all match;
   - no other vendor's model name in a no-T3 Claude Code runbook;
   - `pick` always prints at least one `PICK|` or `GAP|` line, and always exits 0;
   - a seat role under T3 never gets `PICK|harness`.
5. **Literal references** (part 2).
6. **Tokens.** Every token in the skills is in the token list. A render with fixture values leaves no `{{AOS_DOC_`.
   Render-then-merge keeps a local edit and does not flag token lines. `unrender` restores two keys that share one
   file. `unrender` refuses a line whose upstream text changed.
7. **Migrations.** Each part on a fixture repo with the old layout, run from a worktree: applied once, a no-op the
   second time, and no gitignored file deleted in the primary checkout. A second fixture "teammate" clone that pulls
   the update PR: its loader applies the machine part, and `.aos/` stays ignored.
8. **Update flow.** `plan`, `run` and `bootstrap` against a fixture upstream with two tags, with a stop at each step.

## Rollout

One issue per part. One PR may carry several. No tag until all have landed.

| # | Part | Depends on |
|---|---|---|
| 1 (#86) | Config directory and migrations framework (`0001`) | — |
| 2 (#87) | Doc tokens, render-then-merge, the reference test, `0002`, the rule in README, CONTRIBUTING and AGENTS | 1 |
| 3 (#88) | Update flow: `plan`, `run`, `check`, `render`, `unrender`, `bootstrap`, repo commands, `CHANGELOG.md`, `MIGRATION.md` | 1, 2 |
| 4 (#89) | Runtime layer: operations in the `OP\|<name>` form, runbook pieces, `harness.md` split, loader file output, guards | — |
| 5 (#90) | Repo policy and machine capabilities: `config.json`, `config.local.json`, `pick`, `explain`, `approve`, `avoid`, `check`, `/pr-setup`, `/pr-setup-machine` | 1, 4 |
| 6 (#91) | Reads through `pick` | 4, 5 |
| 7 (#93) | Release blocker: remove consumer-repo commands and names from the skills (`prune-worktrees` becomes an `AOS_*_CMD` key with a fixed output line; heavy-run patterns come from `AOS_HEAVY_RECIPES`), plus the repo-command guard | 4 |

**Bootstrap from v0.1.x.** The installed v0.1.x updater copies raw files: it cannot render tokens or run migrations.
So the first update uses the **new** tag's tool from a temporary clone, as a fresh install does today:

```sh
git clone -q --depth 1 --branch <tag> https://github.com/airstack/pr-skills.git /tmp/pr-skills
uv run --script /tmp/pr-skills/.agents/skills/pr-protocol/scripts/aos-skills-update.py bootstrap
```

`bootstrap`, run in an update worktree of the target repo:

1. Runs the migrations from the clone: `0001` moves the config and pins `AOS_DIR`; `0002` pins the doc paths.
2. Renders the v0.1.x base and the new tag with the pinned values, then merges three ways. A local edit near a
   citation then merges instead of conflicting.
3. Writes the new lock, with `token` and `rendered` lines.
4. Runs `check`. It must exit 0.

Then commit everything in one PR (with any wrapper change), merge, and run `/pr-setup` and `/pr-setup-machine`. Every
later update is `aos-skills-update.py run`.

## Decisions

Earlier decisions by the owner, kept against review suggestions: the names `config.json` and `/pr-setup`, one tag
for all parts, and the implementation in the same PR as this spec once it is approved.

1. An approval with no time lasts `AOS_APPROVAL_UNTIL` (default `24h`).
2. `config.local.json` is stale after `AOS_MACHINE_STALE_DAYS` (default `14`).
3. `AOS_DOC_AGENTS` defaults to `AGENTS.md`. It is the one exception to the default rule.
4. Grok Build's own subagents can run a chosen model (without T3). Its `Task` tool has a `model` parameter. A test with a
   `composer-2.5` parent and a `grok-4.7-low` subagent recorded usage for both models. So a Grok Build seat without T3
   can run reads on other models its plan covers. The slug form and the plan limits are in "config.local.json".

## Open decisions

1. A full-catalog option in T3's `orchestrator_capabilities`, and a CLI form of it, would let a script refresh
   capabilities. That is a request to T3, outside this repo.
