# Model choices and session hooks

## Inspect before dispatch

Run these from the installed checkout. Bound seats omit `--operator`.

```sh
.aos-pr-skills/aos --operator machine inspect
.aos-pr-skills/aos --operator setup check --role director --role coordinator
.aos-pr-skills/aos --operator setup check --role implementer --harness codex
```

`machine inspect` reports local harness markers, loaded operations, registered
services and enrollment. Codex markers take priority over inherited Claude
markers. `AOS_RUNTIME` and `AOS_T3=0|1` override detection. No session IDs,
private paths or provider probes appear in the report. The installed check
compares the active runtime pin to the checkout lock and checks the launcher,
telemetry adapter, plugin manifest and dependency lock against it. Use the
[package verifier](packaging.md) for a complete audit. A missing runtime cache
prevents the launcher itself from starting. Prepare it before these checks.

`setup check` adds a file-only check of machine routes. By default it checks
all roles against T3 instances. A role without a usable route, a missing panel
member, an invalid input or an installed check failure returns exit 1.
Discovery age is advisory. The default freshness window is 14 days, configurable
through `AOS_MACHINE_STALE_DAYS` in repository settings. Missing discovery dates
give `unknown`. Provider access remains unknown until dispatch. Dynamic fleet
exclusions and seat overrides are reflected in `fleet models explain`.

On `Setup ready`, proceed directly to dispatch. Repeated notes appear once
under `Advisory`. Skip discovery, provider tests and setup reading. When a
route is missing, limit diagnosis to the named role. A read-only helper can
return the failed checks, gaps and decision needed. Without a helper use
`aos setup check --role ROLE` and, when enrolled, `aos fleet models explain ROLE`.
Keep raw inventories out of the handoff. Leave actual setup changes to an
owner-led session and recheck the affected role afterward.

Both inspection commands can run before enrollment. Neither creates a workspace,
changes policy, records events or enrolls a host. An offline workspace
checks only the bundled registry and its own configuration.

## Read bounded excerpts

```sh
aos workspace read -C 1 README.md:1-20 'docs/runtime.md:/compact/'
```

Each spec selects a file, a 1-based inclusive line range (omit the upper
limit to read to the end), or regex matches with context. Use paths relative
to the invoking checkout root, or the current directory offline. Only regular
UTF-8 checkout files up to 2 MiB are accepted. The reader skips Git metadata
and paths outside that root. A failed spec returns exit 1 after processing
the others. Lines over 2,000 characters are clipped. `--max-chars` defaults
to 25,000 across all excerpts. For truncated regex output, the continuation
covers the current group. Narrow the expression for later matches.

## Resolve before dispatch

The runtime reads schema 1 policy from the main checkout's
`.aos-pr-skills/config/config.json` and machine inventory from
`config.local.json` beside it. An offline workspace uses its own
`config/` directory. No command here discovers providers, tests a
model, starts a seat or changes a running seat.

```sh
aos --repo-root . --as d d1 fleet models explain coordinator
aos --repo-root . --as o o1 fleet models pick implementer --pr 7
aos --repo-root . --as o o1 fleet models pick review-reader --pr 7
```

Use each returned choice's model, instance, effort and options. A gap
returns exit 1 and names the missing models. A partial panel is
incomplete. Resolve each gap before treating the panel as finished.

- Choose the role's route, then the wildcard, then the built-in top
  tier. A security reader inherits the review reader's route when
  unspecified. Use the explicit reader role for `pr-reviewer`.
- T3 instances are the default. Use `--harness codex` or
  `--harness claude` for the machine's native harness list. Disabled
  models, disallowed proxy routes, unsupported efforts and active
  exclusions cannot be selected.
- `need: first` uses the first reachable choice. `need: all` requires
  distinct models. Use `--pr` on both picks for `differFrom` to prefer
  a different vendor from an earlier selection. `explain` reads the
  same policy without recording a selection.
- A seat can lower effort or increase it one step with `--effort`
  and `--reason` for one dispatch. Only the operator can persist an
  override or a route exclusion. The record retains the reason digest.
  An identical retry preserves the original expiry. The maximum is
  one day. A changed role policy invalidates the override.
- A current machine approval can fill an unreachable model if its role
  hash matches and the substitute is available. An approval cannot
  duplicate another member of a panel.

```sh
# A director needs no lane for a single dispatch, even for a ruler or merger.
aos fleet models pick ruler --effort low --reason "One short ruling"
aos fleet models pick merger
# Owner-authorized, for dispatchers in deploy only.
aos --operator fleet models approve designer --lane deploy --effort high --minutes 60 --reason "Owner requested a design pass in deploy"
aos --repo-root . --operator fleet models avoid claudeAgent --minutes 90 --reason "Owner requested quota pause"
```

Duration and scope are independent. Without `--lane`, operator approval
covers **every lane** for the role. Use that form only with explicit owner
authorization for all lanes. Otherwise pick once or ask. The 0.8.x sitting
override flags have no role in a one-time pick. The seat names `owner` and
`reviewer` resolve to `review-owner` and `review-reader`. For an all-reader panel, a model change requires `--replace`
and `--model` with the canonical IDs. For a route exclusion, optionally
name an individual `--model`.

## Observe session boundaries

Print a project settings fragment. This writes only to stdout. Merge the
desired command entries with the project's existing settings. Enable only
the events supported by the installed harness and check its loaded settings.

```sh
.aos-pr-skills/aos --operator machine hooks claude
.aos-pr-skills/aos --operator machine hooks codex --launcher "$PWD/.aos-pr-skills/aos"
```

Claude defaults to its project directory and uses the `compact` matcher for
`SessionStart`. Codex defaults to the checkout root as its working directory.
Use an explicit launcher path for callbacks that run in a subdirectory.
The installed launcher selects the invoking checkout, requires no operator
flag for a hook and limits the hook process to three seconds.

The equivalent development commands take the harness's JSON on stdin.

```sh
aos --repo-root . hook observe claude
aos --repo-root . hook observe codex
```

Bind a verified `claude:SESSION` or `codex:SESSION` route, or include
`--harness codex --native SESSION` (or the Claude equivalent) when binding
a verified `t3:THREAD` route. The native session address is reserved and
fenced together with the thread. Both must still identify the same active
execution when the observation commits. A new execution needs its own
registration. A thread ID alone never identifies a provider session. The hook ignores subagents, reviewers, mismatched sessions,
unknown events, broken setup and input over 64 KiB. A supplied
`--as` must match the route. Observation never grants authority.

`PreCompact` marks recovery due. The next `SessionStart` or
`PostCompact` gives a single handoff reminder. Claude `Stop` can also
accept a numeric `context_tokens` supplied by an adapter. It gives
one reminder at `compactAt` and repeats at `compactMax`. The role's
settings override wildcard settings. The default maximum is 120% of
the first threshold. No code reads a transcript or saves a message,
prompt, file path or tool input. Codex only receives lifecycle reminders.

The hook is advisory. It exposes the `autoCompact` preference to the
picker and never sends a compaction command. Seat binding and model
selection remain separate. The offline tests cover routing and callback
behavior without invoking either harness.
