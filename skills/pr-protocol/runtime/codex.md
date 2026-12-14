# Runtime: Codex

Codex reads skills from `.agents/skills`. The seat and read operations use their generic sections.
Your session id and thread id: `.agents/skills/pr-protocol/scripts/aos_runtime.py session` and `… thread` print
them, or `none`.

## OP|compact

This session cannot compact itself: it cannot run `/compact` on itself. Write your handoff, end the turn, and go on: Codex compacts on its own
near the context limit. After it, read your handoff first.
Run `aos-read-protocol.py <skill> --seat <id> --recover`. Check the returned execution against the handoff.
On a mismatch stop and alert the owner privately. Never rearm a stale execution.
