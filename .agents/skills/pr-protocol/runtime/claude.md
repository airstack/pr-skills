# Runtime: Claude Code

Your session id is `$CLAUDE_CODE_SESSION_ID` (`.agents/skills/pr-protocol/scripts/aos_runtime.py session`). A
compaction keeps it; a fresh session gets a new one. A role skill loads with the Skill tool (your skill loader).

## OP|start-seat

Without T3, a seat is a background subagent: the `Agent` tool with `run_in_background: true`, `subagent_type:
"general-purpose"`, `model`, `effort` and a `description`. It ends with this session: say so when you start it.

**From a pick.** One seat per `PICK|` line of `aos-models.py pick <role>`. `PICK|harness`: `model` = its `slug`,
`effort` = its `effort`. `PICK|self`: omit `model` (it inherits yours), `effort` = its `effort`.
Without T3, a `PICK|t3` line cannot start: start nothing, and tell the user, as for a `NOTE|`.
Act on `NOTE|` and `GAP|` lines as pr-protocol `references/models.md`, "Notes" and "Gaps", says.

1. The prompt's first line: `Use the <role> skill.` (pr-protocol SKILL.md, "Seat briefs").
2. Its second line: `Your first action: run .agents/skills/pr-protocol/scripts/aos-read-protocol.py <role> --launched-by <your role>, and read its output.`
3. Record the `agentId` it returns in your handoff. You message the seat with `SendMessage` to that id, and stop it
   with `TaskStop`.

A background subagent cannot start seats of its own that outlive it, and cannot watch PRs with T3.

## OP|start-read

The `Agent` tool in the foreground (`run_in_background: false`), with `model` and `effort`.
Start parallel reads in one message.

**From a pick.** One read per `PICK|` line of `aos-models.py pick <role>`. `PICK|harness`: `model` = its `slug`,
`effort` = its `effort`. `PICK|self`: omit `model` (it inherits yours), `effort` = its `effort`.
Without T3, a `PICK|t3` line cannot start: start nothing, and tell the user, as for a `NOTE|`.
Act on `NOTE|` and `GAP|` lines as pr-protocol `references/models.md`, "Notes" and "Gaps", says.

- A reader or a review subagent: `subagent_type: "general-purpose"`.
- A council member, or a research read: `subagent_type: "Plan"` (read-only). A quick code search: `"Explore"`.
- Never `fork`: a fork inherits your whole context and brief.
- **Resume a read** (the next review round): `SendMessage` to its `agentId`. Its answer arrives as a new turn. A read
  that belonged to another session cannot be resumed: start a fresh one.
- **Keep a reader** between wakes only when `subagentPromptCacheTtl` is `"1h"` in `~/.claude/settings.json`, or
  `CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL=1h` is set. On the 5-minute default a kept reader costs more than a fresh
  one.
- An `Agent` subagent cannot be compacted.

## OP|message-seat

This section covers two acts: send a message to a seat, and read a seat.

- **Send:** `SendMessage` to the seat's `agentId` from your handoff. A seat that finished resumes with the message.
  Its answer arrives as a new turn.
- **A run end** (#103). When a subagent ends, its result reaches its parent. The result already carries its last
  message. A subagent does not also send it with `SendMessage`: that wakes the parent twice for one event. It sends
  during a run only for a question or a blocker that cannot wait.
- **Read a seat** (is it alive, what did it last say): read the background agent's task notices and the result it
  returned. A seat with no done notice still runs. Never `SendMessage` to read a seat: a send wakes or resumes it.

## OP|stop-seat

`TaskStop` with the seat's id. Then check that it stopped.

## OP|background

The Bash tool with `run_in_background: true` and `timeout: 7200000` (2 h, the longest). Never `nohup` or a trailing
`&`. Read its output file on every wake. To stop it: `TaskStop` with its id.

- **Long watches.** Run a watch script (`pr-sweep.sh`, `pr-thread-watch.sh`) this way. With `--poll`, it ends on its
  own first, at `--lifetime-m` minutes (default 115). Its last line is then `WATCH-END|rearm|state=<file>`.
  1. On that line, run the same command again in the background.
  2. Claude Code stopped it at 2 h with no such line: arm it again the same way.
- `board.py watch` ends on its own heartbeat (pr-director `references/seats.md`, "The watch").

## OP|wait

Each failed wait costs a turn at full context (#72).

- Never start a command with `sleep` (`sleep 60; gh pr checks`): Claude Code blocks it. To wait for a condition,
  loop on the check: `until <check>; do sleep 5; done`, in the foreground or as a Monitor.
- To wait for a background command: check that it still runs. When its done notice has come, or its output file
  shows it ended, read the output. Do not wait on it.

## OP|compact

This session cannot compact itself: a Claude Code session cannot send `/compact` to itself without T3. Write your handoff, end the turn, and go on:
Claude Code compacts on its own near the context limit. After it, read your handoff first.

Tools stay loaded after a compaction. Do not search for or load them again: no `ToolSearch` for a tool you loaded
before it (#103).

## OP|discover

The `Agent` tool takes `model`: `opus`, `sonnet`, `haiku`, or a full Claude model id. Claude Code has no list
command: report those, and each full id the owner names.

## OP|smoke-test

The `Agent` tool in the foreground, with the route's `model`, the lowest `effort`, and the prompt "Reply OK". A pass is
the reply `OK`. An error is a failure: keep its text.
