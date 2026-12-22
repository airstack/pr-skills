---
name: pr-session-analyze
description: Run a daily or scheduled fleet digest. Investigate token use by role, skill, tool and subagent, cache and compaction, idle seats, failing commands, doc reads and whole-suite runs.
---

# Analyze a session window

## Scope

Work without a seat. Read only, except for one private digest pair per run.
Leave skills, docs and issues to pr-skills-improve. Keep identifiers and tool output private.

## Requirements

Use `.aos/aos` for `aos` in the primary checkout. Confirm that the repo has
`telemetry.enabled`, a tag and `log.level` set to `debug`.
Use the registered repo name for NAME. Run `pr-telemetry status NAME`.
Use the JSON field `runs` as RUNS. If the tool is missing or returns
`not_registered`, tell the owner, point to the pr-telemetry README and stop.
For a new registration with no cache, collect once and retry status.

## Transcript retention

Run daily. Claude Code normally deletes transcripts after 30 days.
The cache keeps 30 days. Preserve any retention gap in the digest.

## Daily run

1. Run `pr-telemetry collect NAME`. Repeat while the registration is `behind`.
2. Run `pr-telemetry report digest NAME --since last --write "$RUNS/analyze"`.
   This includes the previous digest's end and excludes the snapshot time.
   The first run covers 24 hours. A retention gap moves the start to the retention floor.
   If the previous end is in the future, stop and report the clock error.
   Keep both files even for zero sessions.
3. Read coverage first. Name each `unknown` or `partial` reason that affects a Finding.
   Never count missing data as zero. Only usage sums count real tokens.
   Label weighted costs and estimates.
4. For each candidate, run its read-only Check or look up the session, trace or time split
   before naming a cause. Drop claims you cannot verify.
5. Edit only the Markdown Findings section (`### 2 Findings` or `## Findings`).
   Keep, rewrite or delete each candidate. Add one only with a digest or command figure.
   Keep at most ten bullets, highest cost first. Leave the JSON intact.

## Findings format

`- [<target>] <observation>. Evidence: <section and figure>. Check: <lookup command>. Change: <candidate edit>.`

Target a skill, doc (`pr:…`, `docs:…` or `@alias`), repo path, config key or pr-telemetry rule.

| Rule | Digest section | Check |
|---|---|---|
| whole_doc_read | Doc reads | Whole reads of long files across sessions |
| cited_unread | Doc reads | Cited sections skipped despite debug coverage |
| repeated_read | Doc reads | Unchanged overlapping lines read again |
| batch_opportunity | Doc reads | Separate selectors in one turn |
| failing_command | Failing tool calls | Same failure across sessions |
| whole_suite | Whole-suite runs | Repeated full runs by implementers or reviewers |
| cache_rebuilds | Cache and context | Rebuilds by role |
| ttl_drift | Cache and context | Observed lifetime against expected lifetime |
| past_compaction | Turn waste | Turns above the role's compaction point |
| single_call_turns | Turn waste | Share of turns with just one call |
| turns_per_wake | Waits and wakes | Extra turns after each wake |
| unexplained_model | Requested vs observed | Model changes without an explanation |
| unexplained_effort | Requested vs observed | Effort changes without an explanation |
| expected_unread | Doc reads | Role starts missing expected targets |
| growth | By role or By skill | Weighted tokens per session against the previous digest |

## Other questions and command reference

| Question | Command | Output |
|---|---|---|
| Where are runs? | `pr-telemetry status NAME` | Cache health and runs path |
| Is collection current? | `pr-telemetry collect NAME` | Registration progress and coverage |
| What changed today? | `pr-telemetry report digest NAME --since 24h --until END` | Totals, Findings and breakdowns |
| Where did time go? | `pr-telemetry report time NAME --session UUID` | Session time split. Omit the filter for all sessions. |
| Would another model help? | `pr-telemetry report cost NAME --swap ROLE=MODEL:EFFORT` | Estimated difference. Repeat swaps for more roles. |
| What did a PR cost? | `pr-telemetry report prs NAME --pr N --html FILE` | Standalone PR report |
| Which tag improved? | `pr-telemetry report compare NAME --from OLD --to NEW` | Tag deltas |
| Which arm improved? | `pr-telemetry report compare --series FILE --from control --to candidate` | Paired medians and verdict |
| Which trials explain it? | `pr-telemetry report digest --series FILE --arm candidate` | Arm digest. Omit the arm for the union. |
| What ran? | `pr-telemetry session NAME UUID --tools --pattern RE` | Local tool matches. Omit both flags for the session summary. |
| How did a session load its context and use its tools? | `aos seat trace --session UUID` | Repeated reads, oversized output, failed calls and one line per tool call |
| What happened to a call? | `pr-telemetry trace NAME CALL` | Correlated records |
| What failed? | `pr-telemetry problems NAME` | Problem groups |
| Who is idle? | `pr-telemetry live NAME` | Current activity |
| Is history complete? | `aos events status` | Retention and gaps |
| Where is a call logged? | `aos events log --call ID` | Log entries for one call |
| Which events belong to it? | `aos events read --call ID` | Retained page and continuation |
| Which roles account for activity? | `aos events summary --since 24h --by role` | Counts by role |
| Where does a target resolve? | `aos read --dirs` and `aos read --aliases` | Directory roots and repo mappings |
| How do I schedule in T3? | `aos read aos:runtime/t3.md` | T3 notes, Scheduled tasks |

For repo reports, use `--since` and `--until` with zoned timestamps or relative ages.
Filter with `--role`, `--harness`, `--tag`, `--version` or `--skills-version`.
Reports default to Markdown. Use `--format json` for data.
Digest `--write DIR` prints WROTE paths for UTC `YYYY-MM-DDTHHMMZ.md` and matching JSON.
Do not overwrite a digest. Keep series runs under `runs/series-<series>/analyze` in telemetry state.

Reports exit 0 for complete, 1 for partial or unavailable (read coverage),
2 for invalid input and 3 for missing registration or cache.
Series compare uses 0 for improved or neutral, 1 for incomplete, 4 for regression and 5 for invalid.
Other telemetry commands return JSON and exit 0 on success, 1 for partial or unavailable, 2 for usage.
AOS exits 0 on success, 1 for read errors, 2 for usage or config, 74 for storage and 75 for busy.
On errors follow the printed recovery before continuing.

## Scheduling

Ask the owner to schedule `Use the pr-session-analyze skill.` at a fixed daily time,
at least one hour before pr-skills-improve. In T3 use Scheduled tasks above.
Without a scheduler, run by hand.

## Then stop

Print the Markdown digest path and stop.
