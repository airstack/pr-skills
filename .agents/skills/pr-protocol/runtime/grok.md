# Runtime: Grok Build

A Grok Build subagent's model slug has the effort in it (for example `grok-4.7-low`). Subagents run fewer models
than `grok models` lists.
Your session id and thread id: `.agents/skills/pr-protocol/scripts/aos_runtime.py session` and `… thread` print
them, or `none`.

## OP|start-seat

A seat ends with this session: say so when you start it.

**From a pick.** One seat per `PICK|` line of `aos-models.py pick <role>`. `PICK|harness`: `model` = its `slug`.
`PICK|self`: your own model.
Without T3, a `PICK|t3` line cannot start: start nothing, and tell the user, as for a `NOTE|`.
Act on `NOTE|` and `GAP|` lines as pr-protocol `references/models.md`, "Notes" and "Gaps", says.

1. The brief's first line: `Use the <role> skill.` (pr-protocol SKILL.md, "Seat briefs").
2. Its second line: `Your first action: run .agents/skills/pr-protocol/scripts/aos-read-protocol.py <role> --launched-by <your role> --seat <assigned-id>, and read its output.`
3. Record the id it returns in your handoff.

## OP|start-read

Start parallel reads at once.

**From a pick.** One read per `PICK|` line of `aos-models.py pick <role>`. `PICK|harness`: `model` = its `slug`.
`PICK|self`: your own model.
Without T3, a `PICK|t3` line cannot start: start nothing, and tell the user, as for a `NOTE|`.
Act on `NOTE|` and `GAP|` lines as pr-protocol `references/models.md`, "Notes" and "Gaps", says.

## OP|discover

Run `grok models`. The `Task` tool may refuse a listed model, and the plan may not cover one: only the smoke test
shows what runs.

## OP|smoke-test

The `Task` tool with the route's `model` slug at its lowest effort, and the task "Reply OK". A pass is the reply
`OK`. For a usage record per model, also run `grok -p "Reply OK" --model <slug> --output-format json`: a pass needs
that record to name the expected model. A message such as "not included in your weekly usage" is a failure: keep
its text.
