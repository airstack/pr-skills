# Runtime: Codex

Codex reads skills from `.agents/skills`. Its subagent tool names are not confirmed here, so the seat and read
operations use their generic sections: where a section says "your harness's tool", use the one your tool list shows.
Your session id and thread id: `.agents/skills/pr-protocol/scripts/aos_runtime.py session` and `… thread` print
them, or `none`.

## OP|compact

This session cannot compact itself: it cannot run `/compact` on itself. Write your handoff, end the turn, and go on: Codex compacts on its own
near the context limit. After it, read your handoff first.
