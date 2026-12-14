# Token efficiency, batch 2 (rough draft)

**Status:** Superseded by [telemetry integration](2026-12-14-telemetry-integration.md) and
[skill benchmarks](2026-12-14-skill-benchmarks.md) for the measurement work.
[Roadmap #179](https://github.com/airstack/pr-skills/issues/179) tracks the remaining proposals.

**Issues:** #123 (umbrella), #104 (event log, amended by #123 B), #105 (watcher), #106 (director dead-man switch),
#116 (deferred: a seat holds auto compaction). Batch 1: #122 and its spec.

**Tag:** Unscheduled

## Summary

Batch 1 cuts the cost of each turn. Batch 2 cuts the number of wakes, and makes the efficiency work run the same in
every harness. It has five parts:

- **A. A telemetry reader:** one record API for what seats did, with a source per harness or runtime, and a compact
  cache.
- **B. Direct asks and rulings:** a seat asks the seat that rules on its question. The coordinator gets a copy in the
  log, with no wake. This amends #104.
- **C. Seat stats, nudges and a lane report:** a script finds waste and tells the seat, without a model call, and
  without waking an idle seat.
- **D. The watcher (#105):** delivery, stalls, escalation of old asks, one shared sweep.
- **E. The director dead-man switch (#106).**

Order: A, then B in shadow mode, then C and D, then E. #116 waits until a digest shows a need.

## Evidence

### Wakes and relays (one busy fleet, one week, before v0.2.0)

- 5 lane coordinators: 10,478 wakes, 38,051 turns, 20 % of fleet tokens. 98 % of their tokens were cache reads.
- Wake sources:

  | Wake source | Share of coordinator tokens |
  | :--- | ---: |
  | Message from a seat | 37 % |
  | Child run-end notice | 28 % |
  | Message from the director | 26 % |
  | Background task done (sweep re-arm, timers) | 7 % |

- 38 % of coordinator wakes only relayed or steered. 25 % only read.
- Coordinators sent 10,126 messages in the week, the director 2,815.

### The relay chain (12.5 hours after v0.2.0)

- One question takes four full-context hops: seat → coordinator → ruler → coordinator → seat.
- About 110 coordinator wakes were relays between seats and the ruler (about 85 M tokens). The ruler's own 302 asks
  used 312 M tokens.
- Timer and sweep wakes had fallen to about 2 % of coordinator wakes. #105's value is now mostly reliability, not
  tokens.

### What T3 records (survey of a T3 store with Claude, Codex, Grok and Antigravity threads)

- **One shape for all providers:**
  - item types: `command_execution` (command, output, exit code), `dynamic_tool` (tool name, input, output),
    `file_search`, `file_change`, `compaction`, `subagent`, `notification`;
  - per-turn tokens, context size, model and effort.
- **Wake source with no text guessing:**
  - `createdBy` and `creationSource` separate the user, another thread's message (with `senderThreadId`) and a
    provider subagent;
  - `notification` items carry `source.kind`: delegated task, background task or monitor.
- **Incremental reads:** a monotonic event `sequence`. A tail query took about 10 ms. Items are ordered per thread.
- **Gaps:**
  - Tool names are not normalized. Codex has only shell commands, and Claude's Bash is stored as a command.
  - Usage is per turn, not per request.
  - Cache write is reported for Claude only.
  - One provider reports no cache reads and no context size.
  - No cost.
  - The schema is internal to T3.
  - The store is large (tens of GB), so it needs indexed, cursor-based reads, never scans.
- **Sending:** a script can send to a thread (`t3 thread send`). A busy thread gets the message in its run (`auto`
  mode) or as its next turn.

## A. Telemetry reader

### Records

| Record | Fields |
| :--- | :--- |
| Session | id, harness, runtime thread id, kind (main, subagent, fork), parent, title, cwd, branch, models, start, end, launch prompt (truncated), agent type, description |
| Turn | time, sequence, model, effort, usage (`input`, `cacheRead`, `cacheWrite`, `output`, `reasoning`, `context`), synthetic flag, wake id |
| Wake | time, source (user, peer message, child notice, background task, timer, resume, other), sender, text (truncated, with length) |
| ToolCall | time, normalized kind (`shell`, `read`, `edit`, `write`, `search`, `subagent`, `skill`, `mcp:<server>.<tool>`), raw name, inputs (command, paths, ranges), result size, exit code, error flag, spilled flag, first error line |
| Compaction | time, trigger (auto, manual, hook), tokens before and after |
| SkillLoad | time, skill, how it loaded |

Each source declares its **capabilities** (for example `cacheWrite: false`). Reports show `n/a`, never a false zero.

These stay outside the sources: prices (the model catalog), the wake classifier for runtime message headers, the
shell command classifier (what is a read, a test run, a git write), and role attribution.

### Sources

1. **Claude Code transcripts** first: the current scripts move onto the API. This is also the source for per-request
   data (cache rebuilds, compaction payback).
2. **T3:** read-only, through the event cursor and the per-thread item index. It needs a provider table that maps
   each driver's tool names to normalized kinds (data, not code), and a schema check at start that turns the source
   off when the check fails. Ask T3 for a stable read command later, so this source does not depend on internal
   tables.
3. **Other harnesses:** one parser file (`discover`, `parse(file, offset, state)`, `capabilities`), a template, a
   conformance check (`check-parser <harness> <sample>`) and a golden fixture. A repo can add one under
   `.aos-pr-skills/` and name it in `config.json`.

### Cache and speed

- Compact aggregates only: sizes, counts, one truncated line. Never copies of transcripts or tool output. Target: a few
  MB per week of a busy fleet.
- A cursor per source: a byte offset, inode and parser version per file, or the T3 event sequence.
- A hot record per seat: context size, last compaction, role, status.
- One updater process with a lock. It runs from the watcher or on demand.
- A hook or other blocking path reads only the hot record, with a time cap, and fails open.
- Load test: a 1 GB transcript, and 50 readers at once while the updater writes. Hot-record reads stay under about
  100 ms at p99.

## B. Direct asks and rulings (amends #104)

1. A ruler table in the fleet state maps each ask kind to the seat that rules on it (for example `security` → the
   ruler, `scope` → director, `review` → the PR's review owner). The coordinator is the default.
2. `aos-events.py ask --kind <k> [--pr N] "<line>" --ref <ask file>` writes an `ask` event with an id and wakes the
   ruler. The ask file has a fixed form: state, options, the seat's pick, what it blocks. The coordinator gets a copy
   in the log, with no wake.
3. `aos-events.py rule <ask id> "<ruling>" --ref <url>` writes a `ruling` event and wakes only the seat that asked.
4. A ruler can send an ask on to the coordinator or the director.
5. An ask that is still open after T minutes becomes a `stall` event to the coordinator (D).
6. The coordinator keeps dispatch, GO and merge order, conflicts between seats, and asks that touch more than one
   seat.
7. Handoff lines come from the same `emit` call. A ruling binds to the head it names.

Risk: weaker asks from seats. The fixed ask form and the right to send an ask on reduce it.

## C. Seat stats, nudges and a lane report

- `aos-seat-stats` reports, per seat since a cursor:
  - tool calls per turn;
  - turns past `compactAt`;
  - repeated reads;
  - large or spilled results;
  - messages sent;
  - the same test or typecheck run again with no commit in between;
  - failed calls;
  - `sleep` loops.
- **Nudges** are script text, at most one per rule per seat per hour.
- **The delivery rule.** A message to an idle seat wakes it, and that wake is a full-context turn. So:
  1. A running seat gets the nudge in its current run (T3 `auto` mode): no extra wake.
  2. An idle seat is never woken for a nudge. The nudge waits for its next normal wake, or goes in the lane report.
  3. Only a stall, an urgent ask or a ruling wakes a seat.
  4. A Claude Code seat hook, where installed, may show the same nudge at turn end. No feature depends on a hook.
- **Lane report:** one `efficiency` event per lane per hour. The coordinator reads it at a wake it gets anyway. It
  lists only seats with flags, and the age of each open ask. The coordinator steers only where a script cannot judge.

## D. The watcher (#105) and E. the dead-man switch (#106)

As in those issues, with three changes:

- The watcher reads seat state from the telemetry reader (A), not from `t3 thread list --json`. That command took
  almost 2 minutes on a large project.
- It escalates old asks (B).
- It delivers nudges by the rule in C.

## Rollout

- Each part has a switch in `config.json`: `off`, `shadow` or `on`.
- The event log runs in shadow mode first: scripts write events while seats keep sending messages. After a day,
  compare the two to confirm the log captures the traffic.
- Direct asks go on for one lane first.
- Nudges are notices only. They never block a stop and never queue a command.
- After each step, a one-day digest is compared with the baseline before the next step.

## Expected effect

About −30–40 % of coordinator tokens, from the relay hops (B), status messages that need no decision (#104), and
steering by script instead of by coordinator turns (C). Plus reliability: stalls caught, no timer wakes, old asks
escalated. These are estimates. The batch 1 digest metrics (#120) measure them.

## Open decisions

1. Rulers: only seats with the `ruler` role, or any seat named in the ruler table?
2. The hourly lane report: also to the director as a fleet summary, or coordinators only?
3. Nudges sent by the script with no coordinator involved: yes or no?
4. #105 "events for a running seat": the seat reads at its own checkpoints, the watcher sends right after the run
   ends, or both.
5. The T3 source: start on the internal schema with a fail-closed check, or wait for a stable T3 read command.
