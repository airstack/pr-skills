# Token efficiency, batch 1

**Status:** Accepted

**Issues:** #122 (tracking), #115, #113, #114, #117, #118, #119, #120, #121, #125. Deferred: #116. Batch 2: #123.

**Tag:** v0.3.0

## Summary

A fleet spends most of its tokens on cache reads: each turn reads the whole context again. So the cost of a seat is
about **turns × context size**, plus output (thinking) on each turn. This batch cuts both factors with small changes
that need no new transcript reader and are safe to ship in one tag:

1. **Compaction per role** (#115): compact points and auto compaction move from skill frontmatter into a `compaction`
   section of `config.json`, per role.
2. **Effort** (#114, #113): medium is the default for the council and security slices, and a `security-reader` role
   key lets a repo set a higher effort for security reads.
3. **Turn economy** (#117): a rule to batch reads, a `tools` list that the repo controls, a TOOLS section in the
   runbook, and a `read-files` tool.
4. **Message hygiene** (#118): standing rules go in the brief once; handoff lines go with their action; the leftover
   identity `export` goes.
5. **A `ruler` role** (#119): a seat that rules on asks gets its own role key, a small `pr-ruler` skill, and its own
   settings.
6. **Digest metrics** (#120): the digest shows the waste this batch targets, so each change can be checked.
7. **Role attribution fix** (#121): a parent's signature in a launch brief no longer gives a seat the parent's role.
8. **`pick` gives a default** (#125): an owner's request or a stated reason can change a seat's model, effort or
   harness. `pick --use` records the deviation, and the reports show it.

Batch 2 (#123, its own spec) adds the larger parts: a telemetry reader for every harness, the event log with direct
asks and rulings, seat stats, nudges and a watcher.

## Evidence

One busy fleet, one machine, all seats Claude Code under T3, 12.5 hours (23:00–11:30 local) after the v0.2.0 update.
About 4.1 B tokens. A same-hours window the night before is the comparison. These are measures from one fleet and one
work mix: use them to rank the changes, not as promises.

### Where the tokens go

| Role | Tokens | Turns | Median context | Turns per wake |
| :--- | ---: | ---: | ---: | ---: |
| Implementers | 2,078 M | 12,487 | 159 K | 13.2 |
| Coordinators | 781 M | 5,159 | 152 K | 4.6 |
| Review subagents | 412 M | 1,923 | 217 K | 24.3 |
| Director | 55 M | 431 | 125 K | 2.4 |

Cost split per role: cache reads 50–61 %, cache writes 20–24 %, output 16–26 %. Fresh input is under 1 %.

### Seats run past their compact point

The hook gives a notice at `aos-compact-at` (200 K). With `AOS_AUTO_COMPACT` off, many seats do not act on it. With
it on, the hook acts only at the max, 1.5 × the compact point (300 K).

| Role | Turns above 220 K | Their share of the role's tokens | Turns above 300 K | Median context |
| :--- | ---: | ---: | ---: | ---: |
| Implementers | 21 % | 35 % | 6 % | 159 K |
| Review subagents with their own thread | 49 % | 67 % | 22 % | 217 K |
| Coordinators | 5 % | 8 % | 0 % | 152 K |
| Review owners | 0 % | 0 % | 0 % | 80 K |

`pr-review-subagent` has no compact point at all. Only the harness backstop applies to it.

The review-subagent rows are 4 long-lived review seats, each with its own T3 thread, started by a ruling seat (412 M
tokens). Review reads started with the harness `Agent` tool used only 20 M. The seat hook skips subagents, and a
subagent has no thread to send `/compact` to, so a compact point can only cover reads with their own thread (§1).

### Compactions pay

`compact_payback.py` over the window: 258 compactions, net saving about 200–260 M, median break-even 17 turns,
median 97 turns after. A new seat starts at about 38–40 K of context and is at about 50 K after a compaction. Context
grows about 1.5 K per turn.

A cost model (cache reads at the floor plus growth, plus each compaction's cost: one read at the peak, the summary
output, and the new base written to cache) gives the lowest cost per turn near a compact point of 120–150 K. That is
about 15 % cheaper than 200 K, before the gain from seats that now overrun.

### One call per turn and repeated reads

- 96 % of implementer turns made exactly one tool call. The median tool result was under 1 KB.
- 62 % of implementer calls were small reads (`grep`, `git show`, `sed -n`). Each re-read about 160 K of context.
- Path reads by shell (`cat`, `sed -n`, `head`, `tail`, `grep`, `git show`; writes and appends not counted) that were
  the third or later read of the same path by the same seat: 22 % for implementers, 37 % for coordinators.
  - Implementers mostly re-read source files they were editing. Some of those reads are needed after an edit.
  - Coordinators mostly re-read shared docs: one plan checklist 49 times by one seat, and the pr-protocol references
    (`tags.md`, `lifecycle.md`, `active-board.md`) about 25 times each.
  - Handoff files are not a main cause. Of about 220 real handoff reads, about half came within 5 tool calls after a
    compaction, where the handoff rules require them.

These counts come from a regex over shell commands, so treat them as a rough size. #120 counts them properly.

### Coordinator overhead

- Two lanes caused 98 % of coordinator tokens. 40 % of all coordinator tokens went to one seat that rules on asks
  from other seats (security passes): 302 asks, 312 M tokens, about 783 K per wake, at about 150 K of context.
- 35 % of coordinator messages repeated the same standing rule paragraph.
- Coordinators appended to their handoff file in a separate call: 0.63 calls per wake, about 13 % of their turns.
- Seats still put `export AOS_AGENT=… AOS_SKILL=…` in front of fleet commands as often as before #103.
- The #103 quick wins show: `ToolSearch` calls 117 → 74, separate `date` calls 35 → 13, coordinator turns per wake
  5.2 → 4.7, director tokens −44 %.

### Measurement error found

Three implementer sessions (about 275 M tokens) counted as coordinators. Their launch brief named the parent
coordinator's signature (#121).

## Goals

- Cut fleet tokens by about 20–25 % at the same work, with no new failure mode.
- Every new setting is per role, in `config.json`. Auto compaction is off by default. The built-in compact points do
  change (§1, "Defaults and what changes"), and `CHANGELOG.md` lists that under `### Breaking`.
- An older checkout that reads the new `config.json` keeps working (§1, "Schema").
- The digest can show whether each change worked.

## Non-goals

- A transcript reader for harnesses other than Claude Code (batch 2).
- The event log, direct asks, nudges and the watcher (batch 2).
- Picking values for a given repo. The spec gives defaults and measured ranges. Each repo sets its own.

## 1. Compaction per role (#115)

### Where the keys live

Compaction gets its own top-level section in `config.json`, keyed by role key, with `"*"` as the fallback. It is
**not** part of the role entries:

- A role entry is taken whole today (`role_entry()`: `roles.get(role, roles.get("*"))`). It does not inherit keys
  from `"*"`. `lint_policy()` requires `models` in every role entry and refuses keys not in `ROLE_KEYS`. So
  `"coordinator": { "autoCompact": true }` inside `roles` would fail `lint`, or drop the coordinator's models.
- Compaction does not change a route. Kept apart, it stays out of `role_hash()`, so a change gives no
  `SETUP|policy-changed`.

```json
"compaction": {
  "*":            { "compactAt": "150k", "autoCompact": false },
  "coordinator":  { "autoCompact": true },
  "implementer":  { "autoCompact": true },
  "ruler":        { "compactAt": "100k", "autoCompact": true }
}
```

This example shows the form, not a recommendation for any repo.

| Key | Meaning | Built-in `"*"` |
| :--- | :--- | :--- |
| `compactAt` | The hook gives a compaction notice at the end of a turn past this size. | `150k` |
| `compactMax` | Past this size, the notice comes at every stop, and `autoCompact` acts. | 1.2 × `compactAt` |
| `autoCompact` | `true`: the hook queues `/compact` past `compactMax`. `false`: notice only. | `false` |

**Merge:** key by key. Built-in `"*"`, then built-in role, then the repo's `"*"`, then the repo's role. There is no
per-machine override in this batch: `config.local.json` has no `compaction` key (`MACHINE_KEYS` stays as it is).

### Schema

`SCHEMA` stays 1. Every tool reads `config.json` from the primary checkout (`primary_file`), so a worktree with older
scripts can read a newer file. A new top-level key is safe there: `shape_errors()` and `lint_policy()` check only
`allowProxy` and `roles`, and ignore other top-level keys. The same holds for `tools` (§3). No new keys go inside
role entries.

Two new role keys do go in `roles`: `ruler` (§5) and `security-reader` (§2). An older `lint_policy()` refuses an
unknown role key, and an older `pick` prints a note for it. So `lint` in a worktree with older scripts fails on a
`config.json` that names either role, until that worktree updates. This is expected during an update.

### Which seats it covers

- A seat with its own thread that loaded a role skill. The hook maps skill → role key through the `ROLES` table.
- A review read with its own thread (`PICK|t3`, or a read started as a thread) gets the `review-reader` values, but
  only when it loads `pr-review-subagent` with the Skill tool: the hook sets the role on a skill load. So the brief
  for a threaded review read or a long-lived review seat must load the skill. The 412 M case in the evidence was
  started with a brief that said "Use the pr-review-subagent skill"; the build checks that such seats load it.
- **Not covered:** a read started with the harness `Agent` tool. The hook returns at once for a subagent
  (`agent_id`), and a subagent has no thread to send `/compact` to. For those reads, the levers are the brief and the
  read scope, not compaction.

### Defaults and what changes

Built-in values in `aos_models.py`:

| Role | `compactAt` | Today (frontmatter) | Change |
| :--- | ---: | ---: | :--- |
| `"*"` (coordinator, implementer, director, designer, merger, work-on-issue) | 150k | 200k | Notice moves earlier |
| `review-owner` | 250k | 250k | None |
| `review-reader` | 150k | none (harness backstop only) | New notice |
| `ruler` | 100k | — | New role |

These change behavior for a repo that sets nothing:

1. The notice moves from 200 K to 150 K for most roles. Seats act on the notice, so they compact earlier.
2. `compactMax` moves from 1.5 × to 1.2 ×: from 300 K to 180 K at the new default.
3. A repo with `AOS_AUTO_COMPACT="on"` gets `"*": autoCompact true`. With item 2, the hook queues `/compact` much
   earlier than before.

The measured gain needs the lower point, so the lower default stays. `CHANGELOG.md` lists all three under
`### Breaking`. `MIGRATION.md` says how to keep the old values (`"*": { "compactAt": "200k", "compactMax": "300k" }`).

### Rules

- The role skills lose `aos-compact-at` and `aos-compact-max` from their frontmatter.
- The seat hook finds a seat's role from the `ROLES` table (skill → role key), not from the presence of
  `aos-compact-at`. `pr-director`, `pr-work-on-issue` and `pr-ruler` (§5) get role keys.
- The guards stay: the hook never compacts an implementer whose last stop line carries `compacted` or
  `over-compact-at`, and it queues one `/compact` per crossing of the max. The renudge step is
  `min(RENUDGE_TOKENS, max − at)`, so notices stay sensible at 1.2 ×.
- A catalog model may carry `contextWindow`. A compact point at or above the window of a role's model is a config
  error that `pr-setup` and `check` report.
- `AOS_AUTO_COMPACT` in `pr-skills.env` stays for one release as the value for `"*"`, then goes.
- Migration: when a repo's skill frontmatter differs from the shipped value, the migration writes that value into the
  `compaction` section once.
- Readers to update: the digest's "Compaction points" table (`analyze_fleet.py`), `references/install.md` and
  `runtime/t3.md`.

Why a role setting: reviewers sometimes do better with a large context, so a repo needs to leave auto compaction off
for them and turn it on for coordinators and implementers. A short hold for one seat is #116 (deferred).

## 2. Effort (#114, #113)

- Output (mostly thinking) is 16–26 % of each role's cost. Effort is a real cost lever.
- #114: the built-in effort for `council` and `security-slice` becomes `medium` (`BUILTIN_ROLES`). `security-lead`
  is already `medium`. A repo raises a role to `high` in `config.json`. The tests and
  `pr-director/references/seats.md` ("the built-in council effort is `high`") change to match.
- #113: a new role key, `security-reader`, for security review reads (per-PR security reads and the arc security
  round). It fits the current whole-entry role model, `differFrom`, `filled.json`, `lint` and `role_hash`, and needs
  no new `pick` flag. The dispatcher already knows that a read is a security read, so it names the role. A per-class
  effort map (`pick --class`) is not built: it would add a second way to choose and a new merge rule.
- Coordinator effort stays as it is. Lowering it needs a trial first: bad routing costs more than the thinking it saves.

## 3. Turn economy (#117)

### The rule

Every role skill gets one generic rule. It names no tool and no path:

> Batch independent reads in one turn: parallel tool calls, or one call that reads several files or ranges. Do not
> read a file again when it has not changed since your last compaction: keep what you need, or grep the one line.
> When a task repeats, use a tool from your runbook's TOOLS list.

"Since your last compaction" uses the same words as the hook's read notice. A compaction drops file text, so a read
after it is not waste. The rule does not change the handoff rules: a seat still reads its handoff after a compaction.

### The `tools` key

A top-level key, like `compaction` (§1, "Schema"): older checkouts ignore it.

```json
"tools": {
  "read-files": { "run": ".agents/skills/pr-protocol/tools/read-files.py",
                  "use": "Read several files or line ranges in one call, with line numbers" }
}
```

- Built-in entries are defaults and merge like the role keys. A repo can point a shipped tool at its own command, turn
  one off (`null`), or add its own tools in any directory. Repos are expected to add tools for their own repeated
  multi-turn tasks.
- `check` reports a tool whose `run` path does not exist.
- There is no repo-root CLI. The runbook gives agents the exact command, so a wrapper adds a layer and nothing else.

### The runbook lines

`aos-read-protocol.py` prints a TOOLS section from the merged config. The first line tells the agent how to learn a
tool. Each tool is one line:

```
TOOLS|Run `<command> --help` once before the first use of a tool.
TOOL|read-files|Read several files or line ranges in one call, with line numbers|.agents/skills/pr-protocol/tools/read-files.py
```

### `pr-protocol/tools/` and `read-files`

`pr-protocol/tools/` holds general-purpose helpers, kept apart from the `aos-*` fleet scripts. `read-files` is the
first one: standard-library Python, an optimized Read or `sed -n`.

```
read-files [-C N] [--max-chars N] [--] SPEC...
  SPEC  path             the whole file
        path:10-80       lines 10 to 80
        path:120-        line 120 to the end
        path:/regex/     each match, with -C N lines of context (default 3)
```

Parsing a SPEC, in this order:

1. **Regex:** the SPEC ends with `/` and contains `:/`. The path is the text before the **first** `:/`. The regex
   runs from there to the final `/`. So `a.md:/foo:bar/` is path `a.md` and regex `foo:bar`, and `a.md:/x:/y/` is
   regex `x:/y`. A `:` or `/` inside a regex needs no escape. A path that itself contains `:/` cannot use this form.
2. **Range:** the SPEC ends with `:N-M` or `:N-`.
3. **Path:** anything else, so a path that contains `:` works.

`--help` states these rules with examples.

- Output: one header per file or range, then lines numbered in the same form as the harness Read tool.
- A total cap per call (`--max-chars`, default 25 K characters). The cap must stay under the smallest harness limit
  on tool output: Claude Code's Bash tool cuts at about 30 K characters by default (`BASH_MAX_OUTPUT_LENGTH`) and
  writes the rest to a file. A repo can change the default in the tool's `run` command. When it cuts, the last line
  names the next range, so output never spills to a file:
  ```
  ==> b.md:200-240 (of 612)
  ...
  TRUNCATED|b.md|next=b.md:241-
  ```
- A binary file is refused. A range past the end of a file gets a message, not an error. A missing file is an error
  line, and the other specs still print. Exit code: 0 when every spec printed, 1 when any spec failed.
- `--help` gives the full usage, with examples. The top of the file has a short comment that says what the tool is for
  and how its output is shaped.
- A later version may port the faster reader used for reference and Markdown files in another plugin. Not in this
  batch.

## 4. Message hygiene (#118)

- **Standing rules once.** pr-coordinator and pr-director: put a standing rule in the launch brief. Do not repeat it in
  each message. Repeat it only when it changes.
- **Handoff lines with their action.** Write the handoff line in the same tool call as the action it records (one
  shell command that runs the action and appends the line), or as a parallel call in the same turn. Never in its own
  turn.
- **Identity export.** Find why seats still export `AOS_AGENT` and `AOS_SKILL` after #103: check the brief templates
  and the skill text for an `export` line left in. Remove it where the seat record gives the identity (under T3). Keep
  it where it is still needed (no T3).

## 5. The `ruler` role (#119)

- A new role key `ruler` in `ROLES` (role key → skill `pr-ruler`) and in `config.json`. It has its own models and
  effort (in `roles`) and its own `compactAt` and `autoCompact` (in `compaction`).
- **A small `pr-ruler` skill,** not only a pr-protocol reference. The seat hook finds a seat's role only when a role
  skill loads (the `Skill` tool or a typed `/pr-x`). Without a skill, a ruling seat would load `pr-coordinator` (or no
  skill) and get the coordinator's settings. A second identity path (the role from the T3 seat record) would be a
  larger change, so it is not part of this batch.
- The skill says:
  - one ask in, one ruling out;
  - state lives in pass files and comments, so read the pass history file, not a long context;
  - after each ruling, the context may be compacted.
- pr-director and pr-coordinator name the `ruler` role when they start a ruling seat.
- Suggested `compactAt`: about 100 K. The repo picks its own.
- Expected: about 783 K → about 400 K tokens per ruling at the measured ask rate. Batch 2 also removes the coordinator
  relay hops around each ask.

## 6. Digest metrics (#120)

`pr-session-analyze` (`analyze_fleet.py`) adds, per role and per seat:

| Metric | What it shows |
| :--- | :--- |
| Tool calls per turn (1, 2, 3+) | Whether reads are batched (§3) |
| Turns and tokens past `compactAt` and `compactMax` | Whether compaction works (§1) |
| Repeated reads (3rd and later read of a path by a seat), top paths | §3 |
| Messages sent per seat-hour; share with a standing-rule paragraph (a configurable pattern) | §4 |
| Share of shell commands that start with `export AOS_` | §4 (identity export) |
| Wakes per seat-hour and turns per wake, by wake source (message, child notice, background task, other) | §4, batch 2 baseline |
| Cost split: cache read, cache write, output | §2 |

- **The compact point for a past window:** the `compactAt` and `compactMax` in the seat record at that time, when the
  record has them. Otherwise the current config, and the table says so.
- **Check:** for one window, each new value matches a hand count within a few percent. The build records the hand
  count in the PR.

It reads Claude Code transcripts through `aos_transcripts.py`, as today. Batch 2 moves it onto the telemetry reader.

## 7. Role attribution (#121)

- In a launch prompt's head, a signature counts only when it is the seat's own. A signature is the seat's own when it
  is on a "You are", "I am" or "Sign as" line, or when it equals the first `AOS_AGENT=` value in the seat's own tool
  calls. `prompt_role()` reads only the transcript, so both come from the transcript. A signature that names another
  seat does not count.
- Fixed phrases such as "Act as the implementation sub-agent" rank above signatures.
- A first role skill still wins over everything.

## 8. `pick` gives a default (#125)

Owners often tell the director or a coordinator to use another model or effort. Today every skill says to start an
agent "with exactly its fields". So a seat that follows the owner breaks the rule, and nothing records it.

### The rule

One rule, in `models.md`: `pick` gives the default. Start the agent with its fields, unless the owner asked for
another model, effort or harness, or you have a reason you can state in one line (within the limits below). Every
other copy of the old rule points to this section. On `main` that is 18 lines; the "done when" test finds them with
`grep`, so no list is kept by hand. "Do not raise the effort" goes. "Fix a weak brief first" stays as advice.

### The command

```
pick <role> [--pr N] --use model=<id>,effort=<e>,harness=<h> --why "<words>"
     --source owner|owner-relayed|seat [--from <signature>] [--for dispatch|sitting|until=<time>] [--scope lane|fleet]
```

- **Fields:** give one or more. A field not given keeps the default from the line `pick` would print. An unknown field
  is a usage error (exit 2).
- **Route:** `pick` resolves the requested model as usual (instance, options, slug). A model this machine cannot run
  still gives a `GAP|`.
- **Output:** the `PICK|` line with the override, plus
  `NOTE|deviation|role=…|default=<model>:<effort>|used=<model>:<effort>|source=…`.
- **`filled.json`:** `pick --pr N --use …` records the **used** route, so a later `differFrom` check compares with the
  model that really ran.
- **`--for`:** `dispatch` (default) is this one pick. `sitting` and `until=<time>` keep the override for later picks.
  A kept override is bound to `role_hash()`, as `approve` is: a policy change for the role ends it.
- **`--scope`:** a kept override applies to the role in the asking seat's lane (`lane`, the default). `fleet` applies
  it to the role in every lane. An owner who tells one coordinator "Sonnet for the implementers today" changes that
  lane only, unless the owner says the whole fleet.

### Who is asking

`pick` finds the asking seat the same way it finds its own model today: under T3, from the seat record for this
session; without T3, from `AOS_AGENT`. The signature comes from there. The lane comes from the seat record's lane
(the build adds the field where the record lacks it), or from `AOS_LANE` when set.

- No lane: a kept override (`--for sitting` or `until=`) with `--scope lane` is refused (exit 1). A `dispatch`
  override still works. The log writes `lane=-`.
- No signature: the log writes `seat=-`, and `--source seat` is refused (exit 1), because the digest could not tie
  the raise to a seat.

### Source and limits

| `--source` | Meaning | Allowed |
| :--- | :--- | :--- |
| `owner` | The owner asked this seat in its own chat. | Any change, any `--for` and `--scope`. |
| `owner-relayed` | Another seat passed on the owner's words. `--from <signature>` names that seat (required). | Same as `owner`. The digest shows it apart from `owner`. |
| `seat` | The seat's own reason. | Lower anything, for one dispatch. Raise effort by one step, for one dispatch. A model or harness change, a raise of more than one step, `sitting`, `until=` or `fleet` is refused (exit 1). |

A seat-sourced raise is the temporary higher effort a coordinator sometimes wants. It is limited because this batch is
about cost. The digest shows how often it happens and what it costs.

### Roles with `need: all` and `differFrom`

- **`need: all`** (`council`, `security-slice`): an effort-only `--use` applies to every line. A model change must name
  the line it replaces (`replace=<model>` in `--use`), and changes only that line. A `--use` that would leave fewer
  distinct models than the policy lines is refused for `source=seat`, and gives a `NOTE|` for `owner`, because the
  independent reads are what `need: all` is for (#91).
- **`differFrom`:** a `--use` that breaks the role's own `differFrom` (for example, a review read on the implementer's
  model) is refused for `seat`. For `owner` and `owner-relayed` it is allowed, with a `NOTE|differ-broken|…` line and
  the record.

### The record and the reports

- **One log of picks,** gitignored, under the pr-skills directory. Every `pick` appends what it printed: role, PR, lane,
  the asking seat's signature, each `PICK|` line, and why (`policy`, `fallback`, `approval`, `deviation`). A deviation
  adds `default`, `used`, `source`, `from` and `why`. A `GAP|` approval stays its own kind.
- **The default for a dispatch** is the line `pick` printed then, not the first model in `config.json`. A `need: first`
  fallback (an `avoid`, a failed mark, a route that does not resolve) is not a deviation.
- **Digest:** a "Deviations" table.
  - Recorded: role, PR, default → used, source (`owner`, `owner-relayed` with `from`, `seat`), why, the seat's tokens.
  - Unrecorded: a seat whose signature, or whose model and effort in the transcript, differ from the line `pick`
    printed for it, with no deviation record.
- **pr-report:** per role, the count of deviated seats and their tokens.
- `approve` stays for `GAP|`. The build decides whether `approve --until` and `--use --for until=` share code. If they
  do, the log still tells the two kinds apart.

## Rollout

1. All items ship in one tag. `autoCompact` is `false` by default. A repo that sets nothing still gets these
   changes, and `CHANGELOG.md` lists each under `### Breaking`:
   - the compact-point defaults and the 1.2 × max (§1, "Defaults and what changes");
   - for a repo with `AOS_AUTO_COMPACT="on"`, an earlier `/compact`;
   - the effort default for `council` and `security-slice` (#114);
   - the `pick` rule (#125): seats may now start an agent with another model or effort, within §8's limits.
   `### Interface` lists `pick --use`, `--why`, `--source`, `--from`, `--for`, `--scope`, the `NOTE|deviation` and
   `NOTE|differ-broken` lines, the pick log, and the `compaction` and `tools` keys.
2. `MIGRATION.md`: `auto:` the compact-point migration; `manual:` keep the old compact points if wanted, pick
   `autoCompact` per role, start ruling seats under `pr-ruler`, add repo tools under `tools`.
3. After a repo adopts the tag, a one-day digest (§6) is compared with the repo's own baseline.

## Expected effect

| Change | Where | Estimate |
| :--- | :--- | :--- |
| Compaction per role, auto on for coordinators and implementers | Implementers, coordinators, review reads with their own thread | −15–25 % of those roles |
| Turn economy | Implementers mainly | −15–25 % of implementer turns |
| Ruler role | The ruling seat | about −50 % per ruling |
| Message hygiene | Coordinators | about −10 % of coordinator turns |
| Effort defaults | Council and security reads | about −10 % of their cost |
| `pick` deviations (§8) | Any role | Can **raise** cost. Seat-sourced raises are limited to one effort step for one dispatch. The digest shows the count and the tokens |

Together: about −20–25 % of fleet tokens at the measured work mix. These overlap and are estimates. §6 measures them.

## Open points

- `read-files` default cap: 25 K characters is set by the harness limit. Tune it down from the digest if needed.
- Effort for a security read when a repo has no `security-reader` entry: the `"*"` entry, as for any role key.

## Review decisions

Settled in the spec review:

- Compaction is its own top-level `compaction` section, not keys in the role entries. No per-machine override. Not in
  `role_hash()`. `SCHEMA` stays 1.
- The review-reader compact point covers only reads with their own thread. `Agent` subagent reads are out of scope.
- The ruler is a `pr-ruler` skill.
- The compact-point defaults change and are listed as breaking.
- #113 is a `security-reader` role key.
- The batching rule says "since your last compaction".
- After review: `pick` gives a default, not an absolute rule (#125, §8). Added at the owner's request, then reviewed:
  - `filled.json` records the used route; breaking `differFrom` is allowed only for an owner source, with a `NOTE|`;
  - `need: all` roles: effort applies to every line, a model change names the line it replaces;
  - a kept override is scoped to the lane by default and bound to `role_hash()`;
  - the default for a dispatch is what `pick` printed, so fallbacks are not deviations;
  - a seat's own reason may lower anything, or raise effort one step for one dispatch; the rest needs the owner;
  - `owner-relayed` needs `--from`, and the digest shows it apart from `owner`.
