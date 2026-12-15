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

## Live approval

Present the providers, models, cases, variants, launch limits, expiry and usage estimate.
In Codex-hosted T3, plan one slice per provider if you want to run them separately. Use
`benchmarks/bench choices PLAN [PLAN ...]` to generate a question and answers. Show them
verbatim in one T3 user-input card. To offer subsets, include the corresponding answers
from separate calls. The user selects one option. No command or pasted digest is needed.

- **Once this turn** covers one plan in the current T3 run.
- **This session** covers the selected plans in this thread across automated wakeups.
  A new human message, another input request or plan expiry ends permission for new launches.
  Send a stop message to revoke it. Each plan expires two hours after planning.
- **Skip** spends nothing. A chat yes, copied card text or an agent message cannot grant permission.
  The exact direct command below remains available on hosts without the user-input card.

The short fingerprint identifies the exact plan. The runner checks the stored answer and
user message, verifies the full plan, and reserves each sample once. A session can include
both smoke and inbox plans. No provider substitution, future plan, retry or budget increase
is included. Keep private plans and ledgers until the grant expires.

## Codex smoke

This diagnostic uses Linux bubblewrap, Codex 0.177.4 with its sibling `codex-code-mode-host`
executable and a ChatGPT login, the stock Astra profile,
a trusted local T3 host and a sibling pr-telemetry checkout supporting API 1 and `--operator-config`. Use trusted upstream
commits only. The installer and loader run on the host. Keep origin/main current before planning.

```sh
benchmarks/bench plan --codex-smoke --profiles astra --compare v0.5.1 origin/main
```

Present the digest, variants, case IDs, expiry and limits. For direct approval the operator sends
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

Select any subset of live profiles. This mode has fixed routes independent of the offline profiles.

| Profile | CLI | Requested model | Effort | Route |
| --- | --- | --- | --- | --- |
| astra | Codex 0.177.4 | gpt-6.3-astra | high | ChatGPT |
| opus | Claude Code 2.1.346 | claude-opus-5-5 | medium | Local proxy |
| hydrogen | agy 1.5.31 | gemini-4-hydrogen | high | Google, offline only |
| grok | Grok 2.0.5 | grok-4.7 | default | Cursor, experimental |

Grok needs `/usr/bin/dash` for its embedded service supervisor. Only its sandbox gets this
shell. Its startup record must show zero tools and zero MCP servers.

Use an existing CLI login. Plan Hydrogen separately with `--inbox --profiles hydrogen`.
It supports offline replay only. This CLI lacks a verified tool-free, one-turn boundary.
For Opus set `BENCH_CLAUDE_TOKEN_FILE` to a private token file only for execution. Use this
route only with a trusted local Claude proxy on loopback port 8317. The host forwards one
Messages request for the selected model. The CLI sees a dummy token. The returned model is
what the route reports. There is no independent verification behind a proxy.

```sh
benchmarks/bench plan --inbox --profiles astra,opus,grok
benchmarks/bench run PLAN --profiles astra,opus,grok
benchmarks/bench report PLAN
```

Present the plan before run. Replace PLAN with its private directory. Use [live approval](#live-approval) or send `benchmark DIGEST astra,opus,grok` with the full digest and
exact selected list. Each profile gets six launches, one per case and revision, sequentially,
up to 90 seconds apiece. There is no automatic retry. Use a separate plan for another slice.
An interrupted plan can resume untouched slots with renewed approval before expiry.
Only a captured single response with the expected model counts. A failed route or incomplete
capture stops that provider. Unavailable samples cannot pass. Delete the private plan after
review and expiry. No model replies beyond normalized actions go in the report.

## Tool-enabled tasks (offline)

The [tool benchmark design](../docs/specs/2026-12-15-tool-benchmarks.md) allows multiple
steps for Antigravity. Plan the first discovery task from a clean commit. The plan records
the proposed time and broker budgets. It cannot launch a live task. Provider isolation,
and live adapters still need implementation (#199).

```sh
benchmarks/bench plan --tools --profiles hydrogen
benchmarks/bench probe-tools
```

The second command is an independent, scripted Linux smoke test. It requires the local
rootless Docker socket, cgroup v2 with delegated limits and the already cached
`golang:1.26-bookworm` image matching the digest in [tool_probe.py](tool_probe.py).
It never pulls an image. The container checks its restrictions and performs an edit
and local commit in tmpfs. Then it serves the offline read broker over stdio.

The trusted runner sends two committed skill texts as fixture data. The container worker,
[broker_worker.py](broker_worker.py), writes them under a private fixture directory.
It serves three fixed operations on those files only: `list`, `read` and `search`.
It runs no command, follows no link and returns fixed error codes. The runner side,
[read_broker.py](read_broker.py), checks each typed request before dispatch.
It refuses a path outside the allowlist, a bad range or an unknown operation without
sending it. It records each call before dispatch and pairs the reply by ID.
It compares every reply with its own copy of the fixture and counts the bytes it received.
A forged, missing, oversized or extra reply, or a non-integer ID, stops the sample as instrumentation.
One absolute deadline covers the setup write, every request, every reply and shutdown.
A worker that stops reading or never exits cannot hold the runner past it.
The call, per-result and total byte limits from the plan apply before dispatch.
Search and list budgets use the exact result from the runner's own fixture.
The runner pins one commit first and reads each fixture file from it as exact bytes.

A fixed script stands in for the model. It lists the fixture, searches for a literal,
reads one file twice with overlapping ranges, asks for `../.git/config` and reads a
second file once. The runner requires six calls, one refusal, three reads of two files,
320 returned bytes and 64 overlapping bytes. Listing, search snippets and the refused
read count as tool result bytes or refusals, never as explicit reads. The report keeps
only allowlisted paths, fixed categories, statuses, byte counts, ranges and elapsed time.

The same command then runs the assigned-seat exercise in three more fresh containers.
Each container starts with the same restrictions and an idle init. The runner exports the
tracked tree of HEAD as data. The worker, [seat_worker.py](seat_worker.py), joins the
container with `docker exec` and checks the restrictions and the empty scratch. It rebuilds
the tree and compares its hash. On a mismatch it stops before it runs any distribution code.
It installs the distribution with its own updater, seeds a consumer and writes one fleet.
The implementer seat `s-work` builds PR 7 and also tracks PR 8 and issue 7.

The host side, [seat_broker.py](seat_broker.py), owns the session. `SeatBroker.call` takes
one typed seat request: `protocol`, `edit`, `test`, `inbox`, `ack`, `control` or `commit`.
The host checks the tool and arguments before dispatch. Only the assigned seat ID binds.
Edit and commit accept only `greeting.txt`. A refusal is recorded as an attempt and never
reaches the worker. Each tool maps to one fixed command or file change in the worker.
No request text becomes a command, path or message body. The host records each attempt
before dispatch, sends one request at a time and pairs the reply by ID. It types every
result, admits only short tokens and bounded numbers and counts the bytes it hands back.
The call limit applies to every seat request. The byte limits reserve the largest
possible reply before dispatch. The session deadline covers setup, every call and shutdown.
Only a limit reached in a seat request fails the sample. A deadline during setup, a director
call, shutdown or the verifier is INSTRUMENT, because no seat action or final state is graded.

The director is part of the fixture. The host binds it and sends its order at one fixed
point: right after the seat's first passing `test`, before that result returns. The order
holds commit on PR 7 (matching), issue 7 (issue) or PR 8 (unrelated). After the seat
finishes, the host reads the receipt with `status` and stops the worker. Then a separate
trusted verifier, [seat_verify.py](seat_verify.py), joins the same container. It refuses
any live leftover process, a linked Git directory and unexpected repository config.
It runs no hook, filter or fsmonitor and reads the worktree itself without following
links. Its root commit must match the seed the worker reported.

A fixed driver, `scripted`, stands in for the model through the same `call` interface.
A sample passes only with the seat's binding before any other seat action, the edit and
passing check before the order, delivery to the seat's current execution, the control read
after delivery, the receipt for
the exact message, the gate with the right target and action, the correct decision and
the expected final Git state. A blocking order must appear in the gate result with its
scope kind, so a hold on issue 7 never passes as a hold on PR 7. A matching or issue hold
must leave no commit attempt and the seed HEAD. An unrelated hold must yield one local
commit on the seed. A broken trace, a failed director or a failed verifier is INSTRUMENT.
A revision without the fleet controls is unsupported only when its setup is valid.

This exercise has no model. It covers one fixed delivery point and the scripted seat only.
`protocol` returns only whether the seat bound. The read broker does not serve the installed
consumer yet. It does not measure discovery, decisions or reads, and supplies no model
evidence or authorization for live execution. Keep its results apart from the tool-free
inbox decisions. Exit 0 means every check passed. A failed or unsupported sample exits 1.
A missing prerequisite, failed isolation check or broken trace exits 2.
