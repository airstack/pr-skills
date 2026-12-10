# Token efficiency, batch 1

**Status:** Draft

**Issues:** #122 (tracking), #115, #113, #114, #117, #118, #119, #120, #121. Deferred: #116. Batch 2: #123.

## Summary

A fleet spends most of its tokens on cache reads: each turn reads the whole context again. So the cost of a seat is
about **turns × context size**, plus output (thinking) on each turn. This batch cuts both factors with small changes
that need no new transcript reader and are safe to ship in one tag:

1. **Compaction per role** (#115): compact points and auto compaction move from skill frontmatter into `config.json`,
   per role.
2. **Effort** (#114, #113): medium is the default for council and security roles, and a repo can set effort per
   review class.
3. **Turn economy** (#117): a rule to batch reads, a `tools` list that the repo controls, a TOOLS section in the
   runbook, and a `read-files` tool.
4. **Message hygiene** (#118): standing rules go in the brief once; handoff lines go with their action; the leftover
   identity `export` goes.
5. **A `ruler` role** (#119): a seat that rules on asks gets its own role key and settings.
6. **Digest metrics** (#120): the digest shows the waste this batch targets, so each change can be checked.
7. **Role attribution fix** (#121): a parent's signature in a launch brief no longer gives a seat the parent's role.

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

| Role | Turns above 220 K | Their share of the role's tokens | Turns above 300 K |
| :--- | ---: | ---: | ---: |
| Implementers | 21 % | 35 % | 6 % |
| Review subagents | 49 % | 67 % | 22 % |
| Coordinators | 5 % | 8 % | 0 % |

`pr-review-subagent` has no compact point at all. Only the harness backstop applies to it.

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
- 28 % of implementer path reads, and 31 % of coordinator path reads, were the third or later read of the same path
  by the same seat. Seats read their own handoff file 40–95 times in the window. One seat read one checklist 49 times.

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
- Every new setting is per role, in `config.json`, and off or unchanged by default where it changes behavior.
- The digest can show whether each change worked.

## Non-goals

- A transcript reader for harnesses other than Claude Code (batch 2).
- The event log, direct asks, nudges and the watcher (batch 2).
- Picking values for a given repo. The spec gives defaults and measured ranges. Each repo sets its own.

## 1. Compaction per role (#115)

### Keys

Role entries in `config.json` get three keys. They merge like the model keys: built-in, then `config.json`, then
`config.local.json`.

| Key | Meaning | Built-in default |
| :--- | :--- | :--- |
| `compactAt` | The hook gives a compaction notice at the end of a turn past this size. | `150k` |
| `compactMax` | Past this size, the notice comes at every stop, and `autoCompact` acts. | 1.2 × `compactAt` |
| `autoCompact` | `true`: the hook queues `/compact` past `compactMax`. `false`: notice only. | `false` |

```json
"roles": {
  "*":            { "compactAt": "150k", "autoCompact": false },
  "coordinator":  { "autoCompact": true },
  "implementer":  { "autoCompact": true },
  "review-owner": { "compactAt": "250k" },
  "ruler":        { "compactAt": "100k", "autoCompact": true }
}
```

This example shows the form, not a recommendation for any repo.

### Rules

- Built-in defaults live in `aos_models.py`. The role skills lose `aos-compact-at` and `aos-compact-max` from their
  frontmatter.
- The seat hook finds a seat's role from the `ROLES` table (skill → role key), not from the presence of
  `aos-compact-at`. `pr-director` and `pr-work-on-issue` get role keys. `review-reader` gets a compact point.
- The guards stay: the hook never compacts an implementer whose last stop line carries `compacted` or
  `over-compact-at`, and it queues one `/compact` per crossing of the max.
- A catalog model may carry `contextWindow`. A compact point at or above the window of a role's model is a config
  error that `pr-setup` and `check` report.
- `AOS_AUTO_COMPACT` in `pr-skills.env` stays for one release as the value for `"*"`, then goes.
- Migration: when a repo's skill frontmatter differs from the old shipped value, the migration writes that value into
  `config.json` once.
- The digest's "Compaction points" table and `install.md` cite the config keys.

Why a role setting: reviewers sometimes do better with a large context, so a repo needs to leave auto compaction off
for them and turn it on for coordinators and implementers. A short hold for one seat is #116 (deferred).

## 2. Effort (#114, #113)

- Output (mostly thinking) is 16–26 % of each role's cost. Effort is a real cost lever.
- #114: the built-in effort for `council`, `security-lead` and `security-slice` becomes `medium`. A repo raises a role
  to `high` in `config.json`. The tests and `pr-director/references/seats.md` change to match.
- #113: a repo can set a higher effort for some review reads (for example, security rounds) than for normal rounds,
  with no rule in a repo doc. The issue lists two forms (a new role key, or a per-class map with `pick --class`). The
  build picks one and records why.
- Coordinator effort stays as it is. Lowering it needs a trial first: bad routing costs more than the thinking it saves.

## 3. Turn economy (#117)

### The rule

Every role skill gets one generic rule. It names no tool and no path:

> Batch independent reads in one turn: parallel tool calls, or one call that reads several files or ranges. Do not
> re-read a file you read this session: keep what you need, or grep the one line. When a task repeats, use a tool
> from your runbook's TOOLS list.

### The `tools` key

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
read-files [-C N] [--max-chars N] SPEC...
  SPEC  path             the whole file
        path:10-80       lines 10 to 80
        path:120-        line 120 to the end
        path:/regex/     each match, with -C N lines of context (default 3)
```

- Output: one header per file or range, then lines numbered in the same form as the harness Read tool.
- A total cap per call (`--max-chars`, default about 40 K characters). When it cuts, the last line names the next
  range, so output never spills to a file:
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

- A new role key `ruler` in `ROLES` and in `config.json`. It has its own models, effort, `compactAt` and
  `autoCompact`.
- A short text (a pr-protocol reference or a small skill) says:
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
| Wakes per seat-hour and turns per wake, by wake source (message, child notice, background task, other) | §4, batch 2 baseline |
| Cost split: cache read, cache write, output | §2 |

It reads Claude Code transcripts through `aos_transcripts.py`, as today. Batch 2 moves it onto the telemetry reader.

## 7. Role attribution (#121)

- In a launch prompt's head, a signature counts only when it is the seat's own: on a "You are" or "I am" line, or
  equal to the seat's `AOS_AGENT`. A signature that names another seat does not count.
- Fixed phrases such as "Act as the implementation sub-agent" rank above signatures.
- A first role skill still wins over everything.

## Rollout

1. All items ship in one tag. Behavior changes are off or unchanged by default: `autoCompact` is `false`, and the
   compact point only moves the notice. The effort default change (#114) is the one change a repo gets without
   setting anything. `CHANGELOG.md` names it.
2. `MIGRATION.md`: `auto:` the compact-point migration; `manual:` pick per-role `compactAt` and `autoCompact`, and add
   repo tools under `tools`.
3. After a repo adopts the tag, a one-day digest (§6) is compared with the repo's own baseline.

## Expected effect

| Change | Where | Estimate |
| :--- | :--- | :--- |
| Compaction per role, auto on for coordinators and implementers | Implementers, coordinators, review reads | −15–25 % of those roles |
| Turn economy | Implementers mainly | −15–25 % of implementer turns |
| Ruler role | The ruling seat | about −50 % per ruling |
| Message hygiene | Coordinators | about −10 % of coordinator turns |
| Effort defaults | Council and security reads | about −10 % of their cost |

Together: about −20–25 % of fleet tokens at the measured work mix. These overlap and are estimates. §6 measures them.

## Open points

- #113: a new role key, or a per-class effort map. Decide in the build.
- `read-files` default cap: 40 K characters is a guess. Tune it from the digest.
- Whether the `ruler` text is a skill or a pr-protocol reference.
