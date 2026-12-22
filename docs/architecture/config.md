# Find a project and explain its settings

[Architecture](README.md) · Proposed · M1

## Bootstrap

```mermaid
flowchart TD
    CLI[Checkout launcher] --> N{Native root?}
    N -->|yes| Raw[git or gh]
    N -->|no| Root[Primary checkout only]
    Root --> Project[project.jsonc]
    Root --> Runtime[runtime.jsonc]
    Runtime --> Local[Merge optional runtime.local.jsonc]
    Project -->|immutable project ID| Lookup[projects.json lookup]
    Project --> Host[Host]
    Home[AIRSTACK_AOS_HOME] --> Lookup
    Home --> Identity[machine.json]
    Lookup --> Dir[projects / project ID]
    Dir --> Machine[Machine config.jsonc]
    Dir --> DB[Verify state project ID and schema]
    Local --> Host
    Identity --> Host
    Machine --> Host
    DB --> Host
    Host --> Registry[Static commands and selected adapters]
    Registry --> Dispatch[Resolve seat and dispatch]
```

The primary checkout’s gitignored `.aos/aos` runs the installed version
written into it. The CLI checks the [compatibility](cli.md) of the
`aos` pin in `.aos/config/project.jsonc` before other project settings. A missing version reports the
install command. An installed launcher can run `setup` without a project
or a seat. Inside the selected runtime, native commands exit first. Only explicit
installation or registration creates a project. Registration is setup,
outside the everyday [command list](cli.md).

1. Resolve the primary checkout through Git’s common directory. Read repo
   settings only from its `.aos/config/`. Ignore every linked worktree copy,
   even when invoked there. Fail clearly if the primary cannot be resolved.
   Apply built-in defaults and validate the files below against separate
   project and runtime schemas. Validate the merged result.
2. Resolve the committed ID through `$AIRSTACK_AOS_HOME/projects.json`. It maps
   each ID to a display name, for example `{"p7":"Acme"}`. Use the ID itself
   as a validated single directory component. Never infer identity from Git
   remotes, mutable names, paths or checkout registrations.
3. Load `machine.json` from that home. Read machine defaults followed by
   `projects/p7/config.jsonc` under its separate schema. Verify private local
   storage, application ID, schema and the state database's project ID before
   use. Pin the trusted installed code and provider selection for this call.
   Candidate validation treats files as data and never imports candidate code.

Bootstrap and project initialization record primary checkout paths in
`checkout-pins.json`, for example `{"roots":["/work/acme"]}`. The index
is separate because a checkout can have a version before it has an ID.
List and prune read each checkout’s current pin and generated launcher.
They report unreadable or invalid checkouts and skip them. Run project
initialization after moving a checkout. Remove obsolete paths from the
index when retiring a checkout.

All installed versions share `machine.json`, `projects.json`, `checkout-pins.json` and `t3/`
under the same private machine home. During 0.x these formats grow by
adding fields only. Readers ignore unknown fields and writers retain
them when changing known fields. Project state schema changes have
separate migration requirements.

If the registry still lists `p7` after you move `projects/p7/`, restore that
directory to keep its state. To start fresh, remove only the stale `p7` entry
from `projects.json` and run `aos project init`. AOS leaves the entry intact
until you choose how to recover.

| Layer | Values |
|---|---|
| `project.jsonc` | Exact AOS version, committed project ID, boards, lanes, labels, resource mappings, routing, visibility, mirroring, adapters, message caps per backing and review policy. No local override file. |
| `runtime.jsonc` | Committed fleet settings such as models, wait timeout, batch window and wait bounds per role. |
| `runtime.local.jsonc` | Optional, uncommitted and ignored by Git. Only runtime keys. |
| Machine identity | Required user-chosen machine alias and stable random ID. Never derive either from the hostname. |
| Machine per project | Poll, sweep and lease timings, sync backoff, retry and age limits, counter interval, storage limits, reserves, history caps, retention and backup schedules |

Merge `runtime.local.jsonc` over `runtime.jsonc` recursively by object key.
Arrays and scalars replace the whole previous value. A temporary coordinator
model change takes just this local file. The role’s wait settings and all
other roles keep their existing values.

```json
{"roles":{"coordinator":{"model":"model-b"}}}
```

Reject stable project keys in runtime settings, machine keys in repo files
and any change to the registered project ID. Keep credentials outside these
files. Only `AIRSTACK_AOS_HOME` chooses the machine storage location.
No configurable subpaths. A queued message keeps its frozen destination,
account and adapter. Report missing dependencies under the [retry limits](sync.md).

Before a 0.8 cutover, use the [key inventory](../../migrations/v0.10.0/README.md#inventory-08-settings-before-removal).
It reports names and unmapped keys offline. It does not import values.
Model IDs are opaque. Dispatchers check current harness capabilities and preserve
required independent reads in briefs or repo policy. A list alone gives ordered alternatives.

### Role reading

Set `roles.<role>.reads` in `runtime.jsonc` to an ordered list of up to 16
distinct reader selectors. Use aliases, paths, prefixed files, sections or
line ranges. Each selector must contain 1 to 1024 printable characters.
Omit listings and regex searches. Repeat shared entries for each role.
A local list replaces the entire committed list. An empty list disables it.

Seat start and seat protocol print one command. They omit targets already
cited by the protocol or skill. Broken entries stay in the command. Run
`aos doctor` to check them. Reading is advisory.

## Registration and repair

Require a machine alias such as `machine-a` at install. Generate the machine ID
once. An alias change keeps that ID. Serialize registration, recheck the
project ID, stage the config and state with a fresh database UUID, verify them,
then atomically publish the registry. Concurrent registrations reuse the same
verified project. A conflicting existing directory needs repair. Renaming the
project changes the display name only.

Two repos, two clones and a linked worktree with ID `p7` share one database
and timing policy. Deleting any checkout leaves both intact. Unknown ID returns
`Project p7 is not registered. Run project initialization for p7.` A missing
machine config, missing state or ID mismatch names the path and asks for
repair. Never replace state implicitly. To relocate, stop all writers, copy
the home with consistent SQLite backups, verify identities and referenced
files, then switch the home for all callers together.

## `aos config`

Print the effective layers separately, including both identities, the resolved
directory, database UUID and the source of every value after merging. Redact
sensitive details. Example output is abbreviated.

```text
Project p7 Acme
  board                main      .aos/config/project.jsonc
  coordinator model    model-b   .aos/config/runtime.local.jsonc
  coordinator timeout  8m        .aos/config/runtime.jsonc
  subject limit        100       built-in default
Machine machine-a (m-63f1)       ~/.airstack/aos/machine.json
  directory       ~/.airstack/aos/projects/p7/   home + committed ID
  project name    Acme     ~/.airstack/aos/projects.json
  database UUID   db-7…       projects/p7/state/state.sqlite
  open retention  30d         projects/p7/config.jsonc
  counter poll    250ms       built-in default
```

## Accepted settings in schema 13

`project.jsonc` requires `id` and the exact `aos` version without the tag’s `v`. Names use letters, digits,
underscores and dashes, starting with a letter or digit. This example
uses illustrative provider identifiers. Set the account and repository
ID to the actual GitHub login and immutable numeric repository ID.

```json
{
  "id": "acme",
  "aos": "0.10.0",
  "board": "main",
  "boards": {
    "main": {
      "repo": "org/repo", "repo_id": 123, "lanes": ["x","ios"],
      "public": "issue:org/repo#42"
    }
  },
  "labels": {"Team X": "lane:x", "Mobile": "lane:main/ios"},
  "routing": {"board":"director","lane":"coordinator","assignment":"owner"},
  "visibility": {"pr":"public","issue":"public","board":"local","lane":"local"},
  "review": {"required":1,"independent":true},
  "adapters": {"forge":"github","tracker":"github-issues","harness":"local"},
  "account": "my-login",
  "bots": [],
  "subject_limit": 100, "body_limit": 4096, "file_limit": 1048576,
  "read_budget": 65536,
  "limits": {"local":{"subject_limit":120},"pr":{"body_limit":2048}}
}
```

Boards map PRs and issues to repos. An optional public address mirrors
directive codes and explicitly public board or lane messages there. Use
qualified addresses for multiple repos. The label parser associates
observed labels with declared lanes. Literal `lane:x` (default board) and
`lane:board/x` work directly. Aliases map provider labels to these values.
Routing supplies the roles responsible for board, lane and assignment
questions. Visibility sets the default for new messages by topic kind.
Use `--local` or `--public` explicitly to change it. Direct messages stay
local. The optional `limits` object overrides the three message caps for
`pr`, `issue` or `local`. Subjects count characters. Bodies and files count
bytes with a hard 1 MiB publication bound. Review requires a nonnegative
reviewer count and a boolean independence preference. Count distinct
reviewers on the same head, using the larger of observed provider logins
and recorded local seats to avoid double counting. Independence requires
local evidence from a different seat than a claimed owner. Missing evidence
is advice on `pr ready` and `pr merge`.

A role can select a GitHub login for forge actions. Configure both
accounts locally with `gh` and choose a separate reviewer login so that
GitHub can accept approval of a PR opened by the author account.

```json
{"roles":{"reviewer":{"account":"team-reviewer"}}}
```

This setting applies to the named seat role. Without it, actions use the
project `account`. A role selection leaves the shared active login unchanged.
The attempt records the selected login for inspection. Shared feed polling
and message mirroring continue to use the project configuration.

The default `adapters.harness` is `local`. Built-in harnesses use process
identity alone unless a registered provider matches the harness name or
detects a caller identity. T3 detects `T3CODE_THREAD_ID`. This choice
applies when binding a seat. Existing seats use their recorded provider,
including when a plain shell sends mail or refreshes the roster.
See [provider selection](extensions.md#registering-an-integration).

Runtime files accept `{"t3":{"mcp":"auto"}}` for every harness. The default
`auto` permits MCP only on an opted-in machine. Set `off` to force the CLI,
including in detached duties. Project initialization leaves this key
unwritten so older releases can still parse the generated runtime file.

The T3 integration owns `$AIRSTACK_AOS_HOME/t3/` (0700). Its `config.jsonc`
holds machine opt-in, URL, pairing mode and access level. The sign-in
lives in `credential.json` (0600). Project backups and `aos config`
exclude this directory. See [T3 settings](t3-mcp-transport.md#configuration).

Runtime files accept `wake` (`auto` by default or `off`) and
`wake_verify_seconds` (positive, at most 30, default 5). Automatic wakes apply
to urgent or response-required mail for dormant or automatically retired
seats. All attempts share five seconds plus the verification setting.
See [delivery receipts](inbox.md#thread-wakes).

Set `{"log":{"level":"debug"}}` in `runtime.local.jsonc` for local diagnostics
or `runtime.jsonc` for the project. Set `roles.<role>.log.level` to override
the project level for a known role. For example,
`{"roles":{"director":{"log":{"level":"trace"}}}}` traces the director.
Commands without a known role use the project level.

| Level | Additional records included |
|---|---|
| `off` (default) | None. Without role overrides, ordinary reads skip logging imports and writer processes. |
| `error` | Failures, including pin errors when project settings are available. |
| `warn` | Refusals such as conflicts and fencing. |
| `info` | Successful write and wait commands. |
| `debug` | Reads, previews and wait starts. |
| `trace` | Provider, worker and wait timings. |

`urgent_status` (boolean, default `true`) shows urgent inbox IDs on seat commands.
Set it in `runtime.jsonc` or `runtime.local.jsonc`. A role's `roles.<role>.urgent_status`
overrides the shared value. When disabled, AOS skips the status query.

Runtime files also accept `hooks` (boolean) and `roles` (map). Each role may have
a nonempty provider `model`, `models` string array, `effort` string,
`options` object, `timeout`, `batch_window`, `min_timeout`, `max_timeout`,
`min_batch` and `max_batch` in seconds. Provider identifiers are opaque.
The default `batch_window` is 30 seconds for directors and coordinators
and one second for other roles. A call can override it with `--batch-window`.
The role's batch bounds apply to the effective window.
For example, the local file below keeps the committed effort while changing
one nested option. Never put credentials in these files.

```json
{"roles":{"owner":{"model":"gpt-6.3-astra","effort":"high","options":{"context":"normal","parallel":true}}}}
```

```json
{"roles":{"owner":{"model":"provider/model:fast[1m]","options":{"context":"large"}}}}
```

`aos config` prints setting, value and source columns. Use `aos config --json`
for the same effective layers and dotted source keys under `result`.

In `project.jsonc`, `docs` maps prefixes to checkout-relative directories.
Installation seeds `{"pr": ".agents/skills/pr-protocol", "docs": "docs"}`
when the key is absent. `aos:` always names the running release's guides.
`docAliases` maps names to direct selectors, for example
`{"testing": "docs:testing.md#Local tests"}`. Read it with `aos read @testing`.
Aliases cannot point to aliases. The primary checkout supplies the settings.
`aos read` opens files in the active worktree. `seat start` uses the primary
checkout's `docs.pr` for `protocol.md` and `.agents/skills` for role skills.
It warns when the shared rules are missing.

Machine project settings are flat positive numbers in
`$AIRSTACK_AOS_HOME/projects/ID/config.jsonc`. Defaults are 30 days for
`open_days`, `acked_days`, `obligation_days`, `closed_days`, `attachment_days`,
`event_days`, `sync_days`, `attempt_days`, `observation_days`, `fence_days`
(minimum 30) and `inactive_days`. Open deadlines are pinned when created.
The sweep interval `sweep_seconds` is 300. Defaults are `log_days` 1,
`log_bytes` 33554432, `history_bytes` 536870912, `backup_days` 1,
`backup_copies` 3 and `backup_bytes` 2147483648. Schedules are independent
of the initiating checkout's runtime model.

### Separate Git directory

Run `aos project init` in the primary checkout first. Registration records
its path by common Git directory in the private machine file
`checkouts.json`. A linked worktree verifies the mapping against Git before
reading the primary settings. Register again after moving the checkout.

### Local telemetry

Set `{"telemetry":{"enabled":true,"tag":"control"},"log":{"level":"debug"}}`
in `.aos/config/runtime.local.jsonc` for complete command logging and local
collection. Collection defaults to off and the tag to an empty string.
A nonempty tag uses the same syntax as a project label. Logging and export
are independent. See [the telemetry protocol](telemetry.md).
