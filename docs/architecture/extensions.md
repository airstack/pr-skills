# Registration and extension contracts

[Architecture](README.md) · Proposed · M1 contracts, M2–M4 implementations

A **plugin** is returned by `aos.plugins.installed()` and contributes commands,
rules, sections or hooks to the registry. An **integration** supplies catalog
entries for thread providers, runtime settings or early commands. Early
commands run before project resolution is required. They bypass the plugin
registry and seat binding.

## One command table · M1

The host builds one static table of built-in paths, owners and modes. Select
one configured provider per enabled adapter slot. Pin selection per invocation.
Validate duplicate paths at startup and report both owners. Reject command
shadowing, ambiguous prefixes, duplicate sections within a kind, unknown rule
types, cycles and unbounded lookups. Explicit groups such as `pr tests` may
also have a command. No dependency resolver, API-major negotiation or generic
leaf reservation.

Only the owning plugin adds verbs to a noun. **One named exception** is the
test-broker hook at `pr tests publish`. It is a fixed, explicit command entry
in the table. The plugin also uses `registry.follow` for one foreground
follow-up after each fresh confirmation of `pr create`, `pr ready`,
`pr approve` or `pr request-changes`. The follow-up skips draft creation
and runs only when `test_broker.backfill` is true. It pins the confirmed
head and opens a separate publication attempt. Advisory
before and after hooks cannot publish. A report section grants no verb.

Core owns the event vocabulary, routing engine, obligations, sync backlog
and foreground attempts. Plugins declare bounded rules, closure policy and
report sections.
Adapters translate external records and evidence. The host alone selects
concrete providers. Core imports no plugin or adapter.

## Python contracts · M1

These sketches share the immutable records in `sdk.py`. A snapshot exposes
indexed typed reads. No plugin receives a writable database connection.

```python
class Plugin(Protocol):
    id: str
    def register(self, r: Registry) -> None: ...

class Registry(Protocol):
    def command(self, path: str, mode: Literal["read", "write", "wait"],
                handler: Callable[[Call, Snapshot], ResultPlan]) -> None: ...
    def route(self, event_type: str, v: int, rule: RouteRule) -> None: ...
    def section(self, kind: str, name: str,
                render: Callable[[Snapshot, Address], Section]) -> None: ...
    def hook(self, path: str, phase: Literal["before", "after"],
             fn: Hook) -> None: ...
```

`Call` includes parsed arguments, flags, correlation ID, project, scope, seat,
execution tokens and prepared inputs. A read proposes no changes.
A wait returns the seat and deadline to the host loop. A write handler runs
inside `BEGIN IMMEDIATE` on the current snapshot. It returns a bounded
`ResultPlan(events, messages, foreground_actions, result)` for immediate
application. Core accepts only PR and issue comment mirrors and chat posts
in `messages`. Reject attempts to queue any other external change. A section
returns heading, rows and coverage. No remote calls under the writer lock.

Register route and closure rules as data. Validate supported event versions,
indexed lookups, fan-out and a finite acyclic evaluation order. Required
rule failure rolls back. An unavailable optional contribution is labeled.
Changing providers requires compatible state or an explicit migration.

```python
class SlackAlerts:
    id = "slack-alerts"

    def register(self, r):
        r.route("board.decided", 1, RouteRule(
            destination=BoardSetting("alerts.channel"),
            content=Field("public_code"),
            require_both=True,
            message=Post(slot="chat", purpose="decision"),
        ))
        r.section("board", "slack", self.status)

    def status(self, snapshot, address):
        return snapshot.delivery_section(self.id, address)
```

In M4 a configured public decision code creates one pinned chat post in
the decision commit. Enabling it changes future decisions only. A chat outage
delays its own deliveries. Private reasons stay local.

## Adapters · M1 fakes, M3 providers

```python
class Adapter(Protocol):
    id: str
    slot: str
    capabilities: frozenset[str]
    coverage: CoverageContract
    absence: Mapping[str, AbsenceRule]

    def pull(self, source: Source, cursor: Cursor | None) -> Page: ...
    def push(self, attempt: Attempt) -> Outcome: ...
    def inspect(self, attempt: Attempt) -> Outcome: ...

class GitLabNotes:
    id, slot = "gitlab-notes", "forge"
    capabilities = frozenset({"pr.comments.read", "pr.comments.create"})
    coverage = notes_coverage
    absence = {"pr.comments.create": require_authoritative_listing}

    def __init__(self, client):
        self.client = client

    def pull(self, source, cursor):
        return self.client.normalized_notes(source, cursor)

    def push(self, attempt):
        return self.client.create_note_once(attempt)

    def inspect(self, attempt):
        return self.client.find_matching_note(attempt)
```

The host injects clients. `Source` carries project, provider, host, namespace,
collection, filter and account reference. `Page` gives normalized items,
continuation, coverage, upper bound and observed time. `Attempt` carries the
frozen intent, key, number and claim generation. `Outcome` supplies status,
evidence, remote ID and URL. Only the originating command or the leased
project helper can `push` a message. Only the requesting command can
`push` other actions. Call once per started attempt. Pull and inspect never
mutate external state. Declare [coverage and absence rules](sync.md) per
capability. Name unsupported operations explicitly.
The example supports comments only. Full GitLab support would also need
merge requests, checks and SHA-pinned merges. Never parse provider wire
fields in PR commands.

## Advisory hooks · M1

```python
class Hook(Protocol):
    def __call__(self, call: Call, result: Result | None) -> tuple[str, ...]: ...

def mention_scope(call, result):
    if result is not None and result.coverage == "partial":
        return ("Some sources are stale. Check the dates before landing.",)
    return ()

# During registration
r.hook("report", "after", mention_scope)
```

Before hooks get `None`. After hooks get the immutable result. Run in
configured order outside the transaction. Bound output and time. Use a
disposable process for project hooks needing a hard deadline. Turn timeout
or exception into a warning. No veto, nested command, payload rewrite or
direct publication. Durable actions require rules. In-process Python is
trusted code. The protocol cannot sandbox it.

## Package map · M1–M5

Start with the smallest subset exercised by [M1](model). Port the package
and tests together.

```text
aos/
  entry.py                         # launcher and native fast path
  host/
    config.py  projects.py          # layers, provenance and ID lookup
    machine.py  execution.py        # machine, shell and harness instances
    registry.py  cli.py             # static commands, hooks, dispatch and output
    catalog.py                      # adapter selection and integration registration
    poll.py  wait.py  sync.py       # duties, subscriptions, wakes and leased helper
  sdk.py                            # records and protocols
  core/
    store.py  migrations/           # schema and bounded transactions
    router.py                       # rules and obligations
    content.py  backup.py            # publication, retention and backup
    claims.py  sync.py              # fences, message backlog, attempts and evidence
  observe/
    store.py  files.py              # direct post-commit history writes and losses
    segments.py  settings.py  reader.py  inspection.py
  plugins/
    foundation.py  coordination.py  report.py  inbox.py  board.py  workflow.py
  integrations/
    __init__.py                     # registration module names
    t3/                             # early commands and thread provider
  adapters/
    github.py  comments.py  fake.py  harness.py
tests/
  contracts/  history/  races/  recovery/  retention/
benchmarks/
  contention/
```

The config command reports host settings. Events reads retained history
without waiting for a writer. Neither command owns persistence. The GitHub
adapter serves both the forge and issue tracker slots.

## Harness thread evidence

At binding, the harness selects the caller's provider by exact registration
or detection. It saves the provider name and thread ID together on the seat.
A process-only seat has no thread row. For an existing destination, every
caller and detached duty looks up that stored provider by exact name for
reads, lists, hints and wakes. A plain shell can therefore wake a T3 seat.
The same thread ID on another provider is a different destination.

If the provider is absent or cannot run locally, skip the sample or wake
without changing evidence, backoff, holds or alerts. The sender sees
`not woken · thread provider unavailable (<name>)`. A failed read on an
available provider still yields unknown state.

The T3 integration reads `T3CODE_THREAD_ID` at binding. Its `observe` method
discards message content and returns status, settled flag and time, archive
flag, active run ID and latest run ID. The host adds the sample time and
the provider's recovery hint.

The scheduler and detached worker skip live waits, activity inside listener
grace and providers that cannot run locally. A turn checks each candidate
provider once per scan. If none can run, it starts no thread worker and
leaves shared state unchanged. The next turn can use a newly available
provider immediately.

After grace, unsampled seats bypass any earlier project backoff. The worker
prioritizes those seats, pending mail and previously working threads over
quiet retired seats. AOS projects can span several T3 projects. A `show`
lookup learns the project of an unknown thread. When more unknown seats
remain, the worker lists that project to cover peers in the same batch.
Lists and poll schedules are scoped to the provider and project. A thread
omitted from a successful list gets an individual lookup if budget remains.

A duty samples at most 128 seats with available providers, using at most
three lists and three individual lookups. Each list has up to 20 seconds
and each lookup has up to four.
All calls share a 43-second budget inside a 45-second lease. Unsampled
overflow stays eligible for the next duty. A project normally polls again
after a minute. Unchanged quiet projects and failures back off to ten
minutes. Working threads and seats with pending mail keep the one-minute
interval. The next write or wait duty must run for a scheduled poll to start.
See [Refresh seat status](cli.md#refresh-seat-status) for manual refreshes.

A failed list leaves its known seats with unknown evidence. The roster
shows `refresh failed` and a fixed description until a successful sample.
Private `logs/poll-*.jsonl` segments record the same error under `threads`.
Raw output, credentials and command arguments stay out of those diagnostics.
An explicit thread-not-found response stops further probes until rebinding.

Wake preflight and verification read T3 synchronously. Explicit
`aos t3 mcp` operations, `aos t3 status --check` and confirmation of a
missing thread also make live calls. A failed confirmation leaves the
seat unknown. After acquiring the refresh lease, the duty gives providers
in the batch a shared maintenance deadline of at most 15 seconds.

Any adapter can implement `health()`. Read local settings and files only.
Make no network calls. For the roster, inbox wait and wake receipts, the
host takes up to two lines per already constructed adapter. Checking health
never constructs an adapter.

### Registering an integration

Add an import-free `registration.py` to `aos/integrations/<name>/` and list
its dotted name in `REGISTRATIONS` in `aos/integrations/__init__.py`.
Keep package initializers lightweight. The catalog reads the declarations
at startup. Duplicate runtime sections, command prefixes or thread provider
names fail at catalog load.

| Optional field | Type | When the host uses it |
|---|---|---|
| `RUNTIME_SECTIONS` | Map of names to (defaults, validator) pairs | Merge at catalog load and validate each runtime layer |
| `EARLY_COMMANDS` | Map of prefixes to `module:function` strings | Import the handler only when its prefix matches |
| `THREADS` | Map of harness names to `module:factory` strings | Import the selected factory when constructing the harness |
| `DETECT` | Map of thread provider names to identity variable names | Detect a provider from a nonempty variable when the harness has no exact registration |
| `PRIVATE_ENV` | Additional caller identity variable names | Strip these and all detection variables from detached workers, including those of unselected providers |

The built-in harnesses `local` (default), `claude` and `codex` work
with process identity alone. An exact `THREADS` registration takes precedence
over detection. If several markers match, select a provider explicitly in
`adapters.harness`. The selection applies to the caller's own binding.
A detached duty receives the project settings and a cleaned environment.
It resolves each destination from the stored route.

For example, a Codex integration can register the existing `codex` name
without changing core or T3. Its registration module could contain just
these declarations.

```python
THREADS = {"codex": "aos.integrations.codex.threads:make_threads"}
PRIVATE_ENV = ("CODEX_THREAD_ID",)
```

The factory receives read-only settings and an optional injected transport.
Return a provider with a display `label`, `process_names`, `current_thread()`,
`is_child()`, `hint(thread)`, `reason(availability)`, `summaries(project, timeout)`
and the following wake operations.

- Optional `available(*, wake)` checks local prerequisites without network
  calls. Return false to skip a read or wake before taking a lease.
- `observe(thread, timeout)` returns normalized evidence including
  `availability` and `latest_run`. Discard message content.
- `send(thread, message, timeout, *, alias)` sends once. Raise a `ValueError`
  with a fixed description for a proven refusal. If the launch deadline
  expires before dispatch, raise `aos.sdk.WakeBudgetExpired`. Raise
  `aos.sdk.SendUncertain` if dispatch was possible.
- Optional `for_wake(deadline)` returns a route with the same `observe` and
  `send` methods. Otherwise the provider itself is the route.

`Harness.wake` chooses one route and checks for a dormant thread. It calls
`before_send()` to confirm the reservation, then sends once. After success
or `SendUncertain`, only a new run ID verifies delivery. A missing run ID
on either read, a verification error, an archived or missing thread, or an
expired verification budget leaves the [wake hold](inbox.md#thread-wakes)
in place with `WakeUncertain`. A timeout can report a skipped wake only
before dispatch.

### T3 integration layout

```text
aos/integrations/t3/
  registration.py   Runtime section, command prefix, provider and identity variables
  threads.py        make_threads, thread identity, evidence and wake routing
  commands.py       aos t3 status and aos t3 mcp enable, pair and disable
  settings.py       Machine config.jsonc and private file operations
  health.py         Health telemetry, CLI environment cache and warnings
  auth.py           Pairing lock, credential journal, renewal and revocation
  tests/            Offline acceptance tests, MCP server and source fixtures
  transport/
    __init__.py     Errors, identifiers and deadline helpers
    t3_cli.py       T3CLI, which calls the t3 binary
    mcp.py          MCP protocol, HTTP deadlines, dispatch gate and tool results
    auto.py         Selection, confirmation, fallback, breaker and wake pinning
aos/adapters/harness.py   Local process identity and shared wake policy
```

The T3 registration supplies the `t3` runtime section, the `aos t3` prefix
and only the `t3` thread provider. A nonempty `T3CODE_THREAD_ID` detects
T3 inside a T3 agent. Detached workers receive the same
runtime sections. They drop `T3CODE_THREAD_ID` and
`T3CODE_RELATIONSHIP_TO_PARENT`.

The [optional MCP transport](t3-mcp-transport.md) requires machine opt-in,
project permission, matching sign-in settings, a matching environment and
a closed breaker. Otherwise reads use the CLI when available. MCP follows up
to ten pages per list; T3 pages can be short. A failed MCP read can fall back to the CLI
within the same deadline. `for_wake(deadline)` pins a route. Only preflight
can switch to the CLI. The send and verification stay on the chosen route.
See [wake holds](inbox.md#thread-wakes) for uncertain delivery.

## Adapters in 0.10

| Slot | Available in project config | Test doubles only |
|---|---|---|
| Forge | `github` | `fake-github`, `gitlab` |
| Tracker | `github-issues` | None |
| Chat | None | `slack` |
| Harness | `local`, `claude`, `codex`, `t3` | `fake` |
