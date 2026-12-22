# Known issues

## Two sessions can share one harness thread

**Detection is best effort.** The main reported trigger was a scheduled T3
“director switch” prompt starting a new session on the same thread. An old
session can still have a live wait. A restart may resume both sessions and
deliver the next turn to the stale one. Shared harness processes and missing
process evidence can hide the duplicate.

Resume the existing session when possible. If the supervisor receives a
duplicate notice, check which session is receiving turns. Stop the stale
background wait. In the intended session, run `aos seat takeover @alias`
with the affected seat's alias. If the wrong session took over, use the same
command from the intended one. Read the inbox again. Check `aos report` and
the destination for uncertain attempts before another write. After mail expires,
recover context from GitHub issues, PRs and repo files.

The notice alone leaves the current execution in place. [Takeover](architecture/seats.md)
fences old AOS coordination writes. It cannot stop a harness process,
cancel an in-flight request or prevent a native command.

Incident and platform references include
[#140](https://github.com/airstack/pr-skills/issues/140),
[#166](https://github.com/airstack/pr-skills/issues/166),
[#167](https://github.com/airstack/pr-skills/issues/167) and
[#153](https://github.com/airstack/pr-skills/issues/153).

## Detached polls report a refused local proxy connection

Some uv wrappers start a proxy that exits with the command. Older launchers
ran each command through uv. A detached worker could inherit the proxy
address and later report `gh exit 1` with `proxyconnect tcp` on `127.0.0.1`.

If the installed `.aos/aos` contains `uv run`, [upgrade](../README.md#upgrade)
to a release that records the interpreter at install time. Start the fleet
from a shell with proxy settings that remain valid for the worker's lifetime.
The launcher preserves proxy settings supplied by the caller.

## GitHub can omit patches

`aos pr diff <n>` reports its coverage. GitHub lists at most 3,000 files
and can omit individual patches. If the output is incomplete, run the Git
commands at the end of the diff.

## Fleet cost and transcript analytics are deferred

Local AOS history cannot measure full session costs. It misses work outside AOS,
including some whole-suite runs, sessions without seats and compaction timing.
A missing event does not imply zero usage.

The planned offline analyzer will join `events.sqlite` records by execution ID
with local harness usage and command records. It will keep the session's assigned
role across utility skill calls, use repository suite recipes and report unmatched
sessions, missing turns and coverage gaps alongside totals. Keep raw transcripts local.

## Companion telemetry feed is deferred

Local event payloads include the execution ID when a command has one.
The dedicated telemetry feed, independent companion cursors and harness
session mapping remain deferred. History is best effort. Check for gaps
before attributing work to an execution.

## Context size and cache lifetime

AOS records the last seat activity time. It does not yet measure context
size or the provider's prompt cache TTL. Future steering could use those
signals to estimate the cost of resuming a session.

## Linux only

0.10 runs on Linux. macOS and Windows are not supported yet. Shared locks
and process checks rely on Linux behavior, and AOS stops on an unknown
filesystem. Platform work is tracked in
[#153](https://github.com/airstack/pr-skills/issues/153).

## GitHub credentials come only from gh

Each role can select a GitHub `account`, and AOS reads its token from `gh`.
Other credential sources, such as a password manager or the system keyring,
are deferred. See [#387](https://github.com/airstack/pr-skills/issues/387).

## Nothing watches the root director

Seats with a supervisor get deaf, `STRANDED` and progress alerts through it.
The root director has no supervisor. Only urgent mail wakes it, and nothing
alerts if it stays quiet. Check a long-running director yourself. See
[#105](https://github.com/airstack/pr-skills/issues/105).

## The t3 CLI lists one page of threads

Without the optional [T3 MCP transport](architecture/t3-mcp-transport.md),
AOS reads thread state through `t3 thread list`, which returns only the
newest page. In one large project it listed 45 threads where MCP listed 251.
AOS never marks a thread missing because a page was cut. It checks threads
outside the page one at a time, three per refresh, so their state can lag in
large projects. Enable MCP with `aos t3 mcp enable` for full listings.
