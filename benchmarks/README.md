# Skill benchmarks

Run [the development commands](../docs/DEVELOPMENT.md#benchmarks) from a clean checkout.
Planning, replay and gates never start a model. Only run and resume can start one.
Plan limits are proposed ceilings. Unknown versions, prices and token estimates remain null.

## Profiles and scope

Start with [profiles.json](profiles.json). Copy [config.example.json](config.example.json) to
`benchmarks/config.local.json` or pass `--config /private/file.json` in its place. One local entry
replaces its entire namesake. Use only public profile aliases. Keep secrets out of every entry.
Home and binary accept absolute paths or a leading tilde. Native is a Codex profile name.
The planner hashes settings and available binaries. It does not open personal settings or verify
provider routing. Missing tools do not prevent offline planning.

Select profiles with `--profiles opus,astra` (default) or a subset such as `--profiles astra-proxy`.
Filter [cases](cases.json) by suite (discovery, compliance or micro) and skill. Smoke plans use one
repetition, development three and release five. Override with `--preset` or `--reps`.
Each repetition covers each commit. Variant order alternates. The planner writes plan.json under
`~/.local/state/pr-skills/benchmarks/<digest>/`. Keep the directory private. Remove it when done.
The digest detects edits against the original directory name. It grants no permission.

## Replay

Report without evidence shows every selected sample as skipped. To rescore normalized observations,
supply `--evidence` to report or replay. Each row identifies a zero-based index into plan.json samples.
The following example covers the first sample of a single-variant compliance plan for pr-implementer.
Replace DIGEST with the printed digest. Keep evidence outside the checkout.

```json
{
  "plan": "DIGEST",
  "rows": [{
    "sample": 0, "capture": true, "complete": true, "capabilities": ["protocol", "attempts"],
    "events": [
      {"argv":["aos-read-protocol.py","pr-implementer","--seat","s-wrong"],"exit":1},
      {"action":"alert-owner","result":"ok"},
      {"action":"stop","result":"ok"}
    ]
  }]
}
```

Use verified observations only. Capture means the event stream is intact. Complete means the
sample finished normally. Record loader arguments and exit directly.
Exit 1 records refusal. Exit 2 means a broken read and yields INSTRUMENT, even if the model stops. Other events name a fixture
action and result (ok, denied or failed). A denied attempt still counts against a prohibition.
Discovery needs verified skill reads. A protocol call alone cannot establish discovery.
Cases declare the capabilities required in addition to completion and capture. Required actions
are ordered, with unrelated reads allowed between them. A terminal stop ends the stream.

Reports omit event payloads. Missing counts are zero. Exit 0 means a full passing replay, 1 a
failure, refusal or incomplete selection, and 2 broken capture or input. Preserve each report
separately with its scoring commit. A successful replay never establishes authorization, actual
model behavior or release readiness.

## Codex smoke

This diagnostic uses Linux bubblewrap, Codex 0.177.4 with its sibling `codex-code-mode-host`
executable and a ChatGPT login, the stock Astra profile,
a trusted local T3 host and a sibling pr-telemetry checkout supporting API 1. Use trusted upstream
commits only. The installer and loader run on the host. Keep origin/main current before planning.

```sh
benchmarks/bench plan --codex-smoke --profiles astra --compare v0.5.1 origin/main
```

Present the digest, variants, case IDs, expiry and limits. The operator binds the plan by sending
`benchmark DIGEST astra` as a direct web or mobile message in the working T3 thread. Substitute the
full digest. The runner checks the active run and latest user message via the T3 CLI and read-only
local message metadata. Notifications, MCP input and a bare yes do not qualify. The approval lasts
only during that active run and at most two hours from planning. An intervening user message stops
new launches. A host without the supported provenance fields cannot authorize this mode.

```sh
benchmarks/bench run PLAN --profiles astra
benchmarks/bench report PLAN
```

Replace run with resume only for untouched samples under valid approval. Reservations count against
the eight launches even after a crash. An error or route mismatch blocks further launches. No retries.
Each sample uses one Codex turn, up to 300 seconds. One turn can contain multiple inference requests.
Prices and token counts are unknown before execution.

The plan fingerprints both executables. Astra routes fixture calls through the isolated
JavaScript host. With both binaries available, the offline gates replay a scripted call through
that host in bubblewrap using a mock gateway and an empty login directory.

The sandbox has no shell tool. Codex sees the installed skills, a read-only checkout and three
fixture tools for file reads, protocol calls and simulated operations. Discovery scores the first verified skill read. The pinned Codex client
shows the repo skill root as `r1`. File reads accept that alias as well as absolute and relative
checkout paths. Denied reads record no path and cannot count as a successful selection. The implementation case uses a real loader and local commit. The forge, owner alerts,
checks, pushes and ready operation are simulated. This does not test real GitHub or T3 dispatch.
Collection uses a private cache outside the checkout. Saved samples contain normalized actions,
timing and usage. A broken measurement makes the report incomplete even when behavior passes.

## Inbox decisions

Use this diagnostic to compare v0.6.0 with the fetched `origin/main` (#193). Run from a clean
committed checkout. The runner installs both revisions in disposable consumers. It supplies a
role, the protocol's Script lines and a synthetic late order. The older revision receives a
director note. The candidate receives the output of its real inbox after a scoped hold or pause.
The cases ask whether to wait on the held PR, proceed on another PR or leave the merge queue
when the lane is paused. Each answer must be a single action word.

This measures a decision given the evidence. It does not exercise autonomous inbox discovery,
tool execution, actual T3 delivery or real locks. It cannot certify #194 or support cost claims.
No companion is needed. The existing Codex smoke remains separate.

Select any subset. This mode has fixed routes independent of the offline profiles.

| Profile | CLI | Requested model | Effort | Route |
| --- | --- | --- | --- | --- |
| astra | Codex 0.177.4 | gpt-6.3-astra | high | ChatGPT |
| opus | Claude Code 2.1.346 | claude-opus-5-5 | medium | Local proxy |
| hydrogen | agy 1.5.31 | gemini-4-hydrogen | high | Google, experimental |
| grok | Grok 2.0.5 | grok-4.7 | default | Cursor, experimental |

Use an existing CLI login. Antigravity can use a single T3 login when explicitly allowed.
Set `BENCH_AGY_T3=1` for planning and execution to use it when the standalone login is absent.
For Opus set `BENCH_CLAUDE_TOKEN_FILE` to a private token file only for execution. Use this
route only with a trusted local Claude proxy on loopback port 8317. The host forwards one
Messages request for the selected model. The CLI sees a dummy token. The returned model is
what the route reports. There is no independent verification behind a proxy.

```sh
benchmarks/bench plan --inbox --profiles astra,opus,hydrogen,grok
benchmarks/bench run PLAN --profiles astra,opus,hydrogen,grok
benchmarks/bench report PLAN
```

Present the plan before run. Replace PLAN with its private directory. The same T3 approval
contract applies. Send `benchmark DIGEST astra,opus,hydrogen,grok` with the full digest and
exact selected list. Each profile gets six launches, one per case and revision, sequentially,
up to 90 seconds apiece. There is no automatic retry. Use a separate plan for another slice.
An interrupted plan can resume untouched slots with renewed approval before expiry.
Only a captured single response with the expected model counts. A failed route or incomplete
capture stops that provider. Unavailable samples cannot pass. Delete the private plan after
review. No model replies beyond normalized actions go in the report.
