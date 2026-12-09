# Runtime: Codex

Codex reads skills from `.agents/skills`. Its multi-agent tools (`spawn_agent`, `send_input`, `wait_agent`,
`close_agent`) are in your tool list only when the owner turned them on. Where a section names one that you do not
have, follow the section's "without it" line.

## OP|start-seat

With `spawn_agent`: start the seat with the brief as its message. It ends with this session: say so when you start it.

1. The brief's first line: `Use the <role> skill.` (pr-protocol SKILL.md, "Seat briefs").
2. Its second line: `Your first action: .agents/skills/pr-protocol/scripts/aos-read-protocol.py <role> --launched-by <your role>`.
3. Record the agent id it returns in your handoff.

Without it, this session cannot start a seat. Stop, and tell the owner which seat you need.

## OP|start-read

With `spawn_agent`: start the read with the brief, then `wait_agent` for its answer. Start parallel reads before the
first wait. Without it: do the read yourself, in one pass. Read only what the brief names, and answer in the brief's
shape.

## OP|message-seat

With `send_input`: send the message to the agent id you recorded. Without it: start a fresh seat with the same brief
and its handoff file.

## OP|stop-seat

With `close_agent`: close the agent id you recorded. Without it: the seat ends with this session.

## OP|compact

A session cannot run `/compact` on itself. Write your handoff, end the turn, and go on: Codex compacts on its own
near the context limit. After it, read your handoff first.
