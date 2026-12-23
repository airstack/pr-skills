# Collector contract

Run `scripts/test.sh tests.test_correlation` to compare the scripted export
and CLI output to these files. The test uses synthetic identities, a fixed
clock, a short protocol, fixed phase durations and portable file identities.

Decode stdout and stderr from base64. Match the last stderr line
`[aos:call:ID]` or JSON field `call` to the same 32 lowercase hex digits in
commands and history. JSON errors go to stderr. The command path is the
registered path or the early noun. The commands page distinguishes two kinds.

- A `command` row reports Unix seconds at finish. Subtract elapsed
  milliseconds divided by 1000 to get the command start.
- A `command.start` row reports Unix seconds when the wait starts. It has
  no `exit`, `code` or `phases_ms`. It can be the only row for a killed
  or running wait. The final row uses the same call ID and can arrive in
  another checkpoint. Count the completed command only once.

The protocol remains `aos/0.10`. The collector must accept starts before
start export is enabled.

For a fallback match, use the canonical session UUID and harness family
(`claude` or `codex`), then the command and time. A child may also have an
agent ID. Worktree names are git names or `primary`. The header identifies
the checkout separately. Version, tag and skills labels use up to 80
letters, digits or characters from `_.:+@-`.

Each row of the `seats` page has the alias of its `parent`, or null.

The scripted ready action records a typed PR topic and a workflow event.
A workflow event for a PR has `action` and the full `head`. The action
`tests-publish` also has `state` when the event records one.
The read uses a disposable guide with a fixed display path under the
synthetic primary checkout. The fixture contains no local checkout paths.

The read-only T3 CLI and MCP probes both returned `model` and
`providerInstanceId`. Neither returned `options`, `effort` or
`reasoningEffort`. A request therefore has null effort. A command can
combine requested model with configured effort. Check `model_from` and
`effort_from`. The first observation stays fixed. A later change updates
only `requested.latest`. Native subagents never inherit model labels.

The first owner starts with m-b, then T3 changes to m-c. The repeated
start exposes the original selection and its latest change. A native
implementer shares that seat without its labels. The second owner runs
outside T3 with m-x. Two T3 children use ordered alternatives and an
outside model. The latter resumes without a configured snapshot, then
receives a fresh observation. The last three owners have list-only,
effort-only and updated m-c settings. No declared request is supported.
An observed effort comparison needs a transport that exposes effort.
