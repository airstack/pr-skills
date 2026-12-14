# v0.6.0 · Measure a fleet without changing delivery

**Status:** Accepted

**Issues:** #179 (tracking), #104, #164, #165, #174.

**Tag:** v0.6.0

Release waits for the skill benchmark. See the
[companion contract](https://github.com/airstack/pr-telemetry/blob/main/docs/companion.md) and
[installation guide](../../skills/pr-protocol/references/install.md#shadow-telemetry-104-164-165).

## Ownership and failure boundaries (#104, #165)

The local fleet snapshot owns execution identity. GitHub owns published acts and the merge result.
The companion owns a disposable private index. Neither an observation nor a query result can wake a
seat, grant authority, advance a board cursor or substitute for a required check. No remote writes,
new hooks, provider changes or state migration. Unset the launcher exports to revert.

One append helper serves all checkouts. In shadow mode it observes execution transitions after the
authority save, comments after exact readback and merges after a successful head-pinned merge and
forge confirmation. An uncertain merge gets no automatic credit. Confirm it separately. The outbox
is append-only SQLite beside the snapshot. SQLite gives concurrent writers a common sequence and
deduplication without scanning logs. The database is private, local and outside Git. Never put it on
SSHFS. A future remote authority must run the append there.

Each row in events(seq INTEGER PRIMARY KEY, id TEXT UNIQUE, body TEXT) contains one event. The ID is
the SHA-256 hex digest of the body without at, serialized as sorted compact ASCII JSON. Retry keeps
the first timestamp. Envelope fields are schema 1, producer pr-skills, fleet, epoch, seat, execution,
kind, payload and at (Unix seconds). Sequence orders appends. Event time orders work. Never infer
causality across parallel writers from sequence alone.

| Kind | Payload |
| --- | --- |
| started, ended | ISO time from the execution record |
| tag | number, action, verified comment ID, head when known |
| commit | PR, SHA, parents, opaque worktree hash, first-parent changed paths |
| landing | PR, exact source head, target ref, resulting SHA and method |

No comment or commit text, host paths or native session IDs enter the stream. Paths and refs still
need private storage. The 64 KiB bound, 150 ms SQLite busy limit, disk errors and a crash between
the action and append can lose evidence. The outbox cannot detect an append that never happened.
Reconcile against the snapshot and forge. Preserve this file with fleet backups. No automatic
truncation in shadow mode. A future delivery switch needs atomic publication, retention with durable
consumer checkpoints and proof of gap recovery. The collector can replay now without affecting seats.

## Git evidence (#164)

Opt in separately to the staged commit command. Git hooks and failures retain their normal meaning.
A successful commit stays successful if recording fails. Retry the record with the full SHA and the
same bound execution. Only the opaque execution ID is public. Verify the trailer before indexing.
A landing seat records the result, never sole authorship. An external merge path must supply its
method on confirmation. GitHub readback verifies the merged state and object IDs. Query same-PR
parents in either direction after source cleanup. Missing edges and current file presence are unknown.

## Read contract and rollout (#165, #174)

The report client accepts only explicit read commands, absolute operator paths, API 1, a three-second
deadline and at most 256 KiB. Probe capabilities and health before reporting. Preserve partial coverage
and source age. Missing or stale metrics never block work. A compiled companion reader remains optional.

1. Replay the mixed-provider window with the current skills. Keep incomplete and shared work separate.
2. Exercise the candidate with the external skill benchmark before the release decision.
3. After release, opt in one lane. Reconcile observed starts, verified acts, commits and landings.
   Collect a full day under one configuration before comparing an intervention. Expand only after
   checking latency, missed gates, retries, duplicate delivery and review quality.

## Airship replay · initial baseline (#174)

Window [2026-12-13 19:00, 2026-12-14 19:00) UTC. Companion 08a8c0a, API 1, AgentsView 0.51.0,
Codex cumulative counters and registered Claude streaming above 64 MiB. The v0.5.1 execution records
start at 04:20 UTC on the second day. Only about 14h39m of this day covers the new fleet. Earlier
history includes imported seats. This is a coverage test, unsuitable for a before/after claim.

Run the read client with `coverage --since-time 1797188400 --until-time 1797274800`. Repeat with
`usage` and `--group-by` set in turn to confidence, role, lane and pr. Follow cursors. Include archived
sessions and children only with their own identities. Use the last block per Claude message/request
before filtering the window. For Codex difference the last cumulative values before each boundary.
Join PR buckets to the forge merged_at interval. Count a PR once per provider. Keep null PR separate.

| Model and exact observations | Uncached input | Cache read | Cache write | Output | Reasoning subset |
| --- | ---: | ---: | ---: | ---: | ---: |
| Opus 5.5 · 4,292 requests | 11,796 | 434,313,837 | 5,036,796 | 1,750,309 | unknown |
| Astra 6.3 · 4,904 counter changes | 7,056,287 | 360,398,336 | 0 | 882,698 | 53,022 |

- Of 6,967 Claude observations, 800 have only historical identity and 1,875 remain unknown.
  Of 5,246 Codex observations, 342 remain unknown. Three distinct named lanes have exact usage.
  Do not invent a fourth lane or distribute director and coordinator costs across PRs.
- Native replay reconciled all 146 contributing Codex sessions (380,864,315 total tokens).
  Across 17 contributing Claude sessions, filtering before deduplication overcounted by 105,296.
  One request spanned the end boundary. Its final block was at 19:00:03 UTC. Counting that request
  in the next window reconciles to 713,542,849 tokens. Five forked Codex files and two Claude
  checkout mismatches are gaps outside the measured sample.
- The forge reported 26 merges, 22 after the restart. Creation to merge median was 67.6 minutes,
  p95 1,194.8 minutes, including time paused. Among 21 merged PRs with exact Astra usage the median
  was 5,097,247 tokens and nearest-rank p95 was 22,778,346. Nine other PRs accounted for 154,288,992
  tokens. Five merged PRs included Opus review work (median 626,544, p95 804,272). These cohorts
  overlap. Counts include cache reads. They measure window usage, not cost or whole-PR lifetimes.
- Coordinator and director work dominates exact Opus volume. Implementers account for 2,836 Astra
  counter changes. Neither counter changes nor requests measure turns. The old fleet lacks shadow
  evidence for phase, review rounds, handoff quality, read chains, result size, startup, compaction,
  wakes, missed gates, reopens and regressions. Keep these unknown until measured. Do not close
  #174 on this replay. Repeat after a full mixed day with the benchmark and event evidence.
