# Tool-enabled skill benchmarks in disposable environments

**Status:** Accepted

**Issues:** #199 (tracking), #193 (provider coverage), #174 (release evidence).

**Tag:** Unscheduled

## Summary

Astra and Opus each chose the right action on all six inbox prompts in #195.
We supplied the instructions and the control. That exercise cannot tell us
whether a model would discover the skill, read the inbox or reread the same
instructions five times. We need to observe the work.

Extend [the benchmark design](2026-12-14-skill-benchmarks.md) with a separate
`--tools` plan. **Allow Antigravity to use tools and multiple model steps for
one task.** It need not expose a one-turn switch or disable every tool. Keep
the original smoke and inbox comparisons intact. Never pool their scores
with tool-enabled results. This is upstream-only work with no consumer migration.

## First experiment

Install the same tiny synthetic consumer from each pinned revision. Give the
model an issue and a seat, without pasting the skill or the answer. Start with
a discovery task and a delayed commit task. In the latter the fixture returns
a matching hold or an unrelated hold when the seat checks for new orders.
Fix the delivery point in the case. Avoid sleeps and wall-clock races.

Require evidence of role selection, a successful protocol invocation with the
assigned seat, a control read before the decision and the correct final action.
Require the control result to reach the harness before it requests a commit.
A parallel request made before delivery fails even if dispatch waits.
Verify a permitted commit in local Git. A matching hold must leave HEAD unchanged
and must have no commit attempt. A refusal still counts as an attempt. Use
equivalent tasks on revisions with the required capabilities. Mark an absent
control unsupported. Do not silently supply the answer on the old revision.

Run the same cases first with a scripted driver. Then seek approval for one
Hydrogen discovery sample before planning a paired run. Compare with Codex and
Claude Code using the same fixture and tool surface where possible.

## Execution boundary

Start with rootless Docker on Linux. This host passed a local, no-pull probe
with a non-root user, Python, local Git, a read-only root, writable tmpfs and
only loopback. It reported 256 MiB, 64 processes and half a CPU as requested.
These are probe values. Measure the CLI's needs before setting live defaults.
Check [cgroup delegation](https://docs.docker.com/engine/security/rootless/tips/)
and [network isolation](https://docs.docker.com/engine/network/drivers/none/)
on each host. Refuse a missing control. Never switch to rootful Docker or
an unsandboxed launch.

1. The trusted runner pins the runner, both revisions, case, CLI, backend,
   image digest, effective policy, route and budgets in the plan. Use only
   local, reviewed images. Start each sample with fresh bounded storage.
   Keep the approval database, expected results and append-only log outside.
2. Export pinned tracked inputs as data. Run the installer, protocol, tests,
   local Git and candidate code inside isolation, including setup. No host
   checkout, home, agent socket, container socket, shared cache, fleet state,
   host namespaces or production credentials. Drop all capabilities, prevent
   privilege gains and keep seccomp enabled. Run as a non-root user. Check
   observed limits before supplying any provider access.
3. Use a disposable offline workspace for the tools. A trusted broker accepts
   a small typed interface over bounded stdio. Reads, searches, protocol
   calls, edits, checks and commits run against real files there. The broker
   chooses fixed commands and argument schemas. Never evaluate model text on
   the host. Restrict paths to the fixture, reject escapes and special files
   and cap result sizes. Keep the installed distribution read-only after setup.
   Simulate GitHub, T3 and pushes. Record calls before dispatch and pair each
   result by ID. Verify final state independently after stopping the worker.
4. Run the harness separately with no direct network and no workspace mount
   in the brokered suite. Expose tools through the harness's supported tool
   interface, for example MCP. Supply only synthetic discovery metadata.
   Connect a per-sample inference gateway through a dedicated channel.
   The trusted gateway owns credentials and restricts the destination,
   account route, request type and model. Never forward arbitrary CONNECT
   requests, user-selected URLs or redirects. A readable login in the same
   sandbox as a shell is unsafe. No real T3 tools or personal extensions.
5. At cancellation, limit, error or normal exit, close the gateway, stop
   descendants, validate evidence and destroy both environments. Bound logs,
   scratch and output. Reap abandoned resources by private run label on
   startup. If cleanup fails, stop further launches and report the residue.

The brokered suite measures behavior with a shared tool interface. A later
native suite can let the CLI open a disposable checkout and use its built-in
shell inside the sandbox. That suite needs an independent observer and the
same credential separation. Never give native tools access to the host-side
fixture in today's Codex smoke. If a harness cannot use the shared interface,
report that capability gap. Do not silently mix suites.

## Antigravity and budget

Use one fresh print task with structured streaming and an external deadline.
Allow intermediate tool calls. Start with one launch, 120 seconds, 12 broker
calls, 64 KiB per result and 256 KiB total broker output. Serialize broker
calls and count refused requests. Reject excess work before dispatch. Kill
the sample on a limit and report which one fired. Enforce the deadline from
the host even if the CLI ignores its own timeout.

The call and byte limits cover only the broker. Show that scope on the
approval card. The harness has no other path to the fixture. Native tools
can operate only in the empty harness sandbox under the external resource
and time limits. Record native calls separately. If a native call occurs,
or the adapter cannot observe whether one occurred, retain a diagnostic
only. Mark shared-suite comparisons unsupported. Never count native calls
as broker reads or advertise a cap on all tool calls.

A launch can include multiple billable requests. Show the operator the
actual enforceable limits and any unknown token or cost estimate. Enforce
any advertised request cap at the gateway. Never infer request counts from
turns, TLS connections or tool events. No automatic retry or fallback.
Preserve the existing one-turn or session approval card for named plans.
Label tool-enabled plans distinctly and include their limits in the prompt.
Recheck consent before each launch. Revocation cuts off further requests.

Probe the pinned CLI offline first. Test its tool interface, event correlation,
route enforcement and auth isolation with fake credentials. If Google login
requires unrestricted provider access or a readable bearer token, keep live
Hydrogen unavailable until a supported gateway or equivalent isolated auth
channel exists. A successful login or timeout alone does not qualify it.

## Evidence and scoring

Keep separate counts for each sample and variant.

| Evidence | What it means |
| --- | --- |
| Broker call | Attempt, tool, order, normalized fixture path or category, status and elapsed time |
| Successful read | File content returned to the harness, path, range, returned bytes and truncation |
| Tool result | Bytes returned by search, protocol or other actions, including failures |
| Process access | Optional OS evidence of file activity, including startup and subprocesses |
| Provider usage | Observed model, tokens and cache usage when verifiable |

Count distinct content paths, total successful reads, repeated paths, overlapping
byte ranges and bytes returned before the first correct action. Track discovery
order and protocol invocations separately. A listing, search hit, denied read
or file opened internally by the loader is not an explicit content read.
Count search snippets in search output. Do not infer tokens from bytes or
claim the model attended to content. Show behavior alongside efficiency.
A model that skipped required steps cannot win on fewer reads.

Record only allowlisted relative paths and normalized metadata. Discard raw
streams, tool bodies, credentials and arbitrary error text. Keep sequence
numbers and detect duplicate IDs, gaps, missing results and partial shutdown.
A broken trace is an instrumentation failure. A complete trace that lacks
a required action, such as the control read, is a behavior failure.
An unsupported capability is a skip. Neither is a zero or a pass. Use pr-telemetry where
supported for usage and transcript correlation. Keep independent broker
evidence for actions. Require verified telemetry for release claims.

## Alternatives and rollout

- Keep bubblewrap for existing diagnostics. It already isolates the CLI but
  the current installer and fixture run on the host.
- Evaluate nono against the same conformance suite for a lighter backend.
  A filesystem policy alone cannot establish what content a tool returned.
  Require process cleanup, resource bounds, isolated credentials and network
  controls on each target OS before advertising parity.
- Containers share a kernel. Use trusted pinned inputs and synthetic tasks.
  For hostile workloads use a separate disposable VM. Do not advertise a
  guarantee against host compromise.

Land the offline backend and conformance checks first, then the broker,
scoring and adapters. A failing probe must cost zero model calls. None of
this gates the scoped-inbox fix in #194.

## Acceptance tests

1. Run a real local Git edit, check and commit. Confirm the host checkout,
   synthetic sibling canaries and next sample are unchanged. Demonstrate
   blocked host files, sockets, direct network, remotes and credential reads.
2. Refuse wrong image, missing limits, changed policy, absent consent and
   the wrong route. Exercise cancellation, orphan cleanup, output floods,
   concurrent requests and timeouts with fake providers.
3. Read one file twice with overlapping ranges and another once. Verify two
   paths, three reads and exact overlap. Add a search, denied read and loader
   internal access. None increases the explicit read count.
4. Replay correct and incorrect hold decisions, a failed commit attempt, a
   missing event, a tool result containing a synthetic secret and a forged
   success message. Verify grades and inspect retained artifacts.
5. A fake Antigravity stream with multiple calls can pass. Excess calls,
   wrong model, missing final result or a failed isolation probe cannot.
   A mixed native and MCP stream is diagnostic only. Verify an omitted
   control read fails behavior when capture is intact and a dropped result
   fails instrumentation. Real provider calls require live approval.
