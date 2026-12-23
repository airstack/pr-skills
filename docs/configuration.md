# Configuration

[Set up a repository](../guides/setup.md) gives the steps. This page is the reference.

Run `aos config` to see what your files set, or `aos config --verbose` for every value and its source. Run `aos doctor` after a change.

## Files

| File | Holds | In Git |
|---|---|---|
| `.aos/config/project.jsonc` | Version pin, project ID, boards, routing, accounts | Yes |
| `.aos/config/runtime.jsonc` | Models, waits, logs and other settings for agents | Yes |
| `.aos/config/runtime.local.jsonc` | Your local changes to runtime settings | No |
| `~/.airstack/aos/projects/<id>/config.jsonc` | Machine settings: polling, retention and backups | No |

- The files are JSON with comments.
- AOS reads the `.aos/config/` files only from the **primary checkout**. It ignores copies in linked worktrees.
- `runtime.local.jsonc` changes only the keys it names. An array replaces the whole earlier array.
- An unknown key is an error. Never put credentials in these files.

`AIRSTACK_AOS_HOME` moves `~/.airstack/aos` to another private local directory. Use an absolute path
outside Git and set it for every session. An empty value counts as unset.

## Project settings

Only `id` and `aos` are required. A series pin such as `0.10` uses the version selected for that series on this
machine. An exact pin such as `0.10.1` always names one release. Omit the leading `v`. AOS never updates itself.
A [local fork](../guides/fork.md) overrides the launcher only. It leaves the pin and machine selection intact.
See [Upgrade](../guides/install.md#upgrade) to change the selection or switch pin types.

This example shows the common keys:

```jsonc
{
  "id": "demo",                          // permanent
  "aos": "0.10",                         // series
  "board": "main",                       // default board
  "boards": {
    "main": {
      "repo": "example/app",
      "repo_id": 123456789,              // gh api repos/example/app --jq .id
      "lanes": ["api", "web"],
      "public": "issue:example/app#42"   // optional: for public board and lane posts
    }
  },
  "labels": {"area: api": "lane:api"},   // GitHub label to lane
  "adapters": {"forge": "github", "tracker": "github-issues"},
  "account": "my-login",                 // GitHub login for posts and PRs
  "bots": ["ci-helper"],                 // comments from these logins are news
  "docs": {"pr": ".agents/skills/pr-protocol", "docs": "docs"},
  "docAliases": {"testing": "docs:testing.md#local-tests"}
}
```

| Key | Default | Meaning |
|---|---|---|
| `routing` | `{"board":"director","lane":"coordinator","assignment":"owner"}` | The role that answers for each kind of topic. |
| `visibility` | `pr` and `issue` are `public`; `board` and `lane` are `local` | Where new messages go. |
| `review` | `{"required":1,"independent":true}` | Advice on `pr ready` and `pr merge`. It blocks nothing. |
| `adapters` | `harness` is `local` | See [adapters](extensions.md#adapters-in-010). A T3 thread is detected by itself. |
| `docs` | Seeded at install | Prefixes for `aos read`, such as `docs:`. Paths start at the checkout root. |
| `docAliases` | Starter guides, seeded at install | Names for `aos read @name`. An alias cannot name another alias. |
| `subject_limit` | 100 | Characters in a subject. |
| `body_limit` | 4096 | Bytes in an inline body. |
| `file_limit` | 1048576 | Bytes in a `--body-file`. |
| `limits` | `{}` | The three limits above for `local`, `pr` or `issue`. |
| `read_budget` | 65536 | Bytes in one `inbox read` page. |

IDs, names and aliases use letters, digits, `_` and `-`. They start with a letter or digit and have at most 64 characters.
A lane name cannot contain a colon. Map a label such as `area: api` to a lane with `labels`.

## Runtime settings

| Key | Default | Meaning |
|---|---|---|
| `roles` | `{}` | Settings per role. See below. |
| `log` | `{"level":"off"}` | [Command logs](telemetry.md#command-logs). `info` records writes, waits and `--help` calls. Command summaries need at least `info`. |
| `telemetry` | `{"enabled":false,"tag":""}` | [Local export](telemetry.md#export). |
| `traits` | `{}` | Facts about a machine, each `true` or `false`, for [parts of a document](../guides/setup.md#parts-for-one-setup). |
| `model_groups` | `{}` | Names for lists of models, for the same use. |
| `memory` | `{"enabled":false,"retention_days":30}` | [Private notes](memory.md). |
| `test_broker` | `{"backfill":false}` | [Automatic test evidence](test-broker.md#enable-automatic-backfill). |
| `wake` | `auto` | Wake settled T3 threads. `off` stops this. |
| `wake_verify_seconds` | 5 | Time to verify a wake, at most 30. |
| `t3` | `{"mcp":"auto"}` | [T3 transport](t3.md#configuration). |
| `urgent_status` | `true` | Show urgent mail after other commands. |
| `no_wait_status` | `true` | Remind a board or lane lead to [restart its wait](inbox.md) after 15 minutes with open work. |
| `hooks` | `true` | Run the built-in advice hooks. |

Before you set `traits` or `model_groups`, update every machine to v0.10.17. Earlier versions reject these keys.
Leave `no_wait_status` unset to use the default. Earlier 0.10 versions reject this key, including in role settings.

### Roles

```json
{"roles": {
  "owner":    {"models": ["model-a", "model-b"], "effort": "high"},
  "reviewer": {"model": "model-b", "account": "team-reviewer", "timeout": 1200}
}}
```

| Key | Meaning |
|---|---|
| `model`, `models` | One model, or models in order of preference. AOS does not check that they exist. |
| `effort`, `options` | Values for the harness. AOS passes them to the agent that launches a session. |
| `account` | GitHub login for this role. |
| `timeout`, `min_timeout`, `max_timeout` | Wait timeout and its limits, in seconds. The default timeout is 600. |
| `batch_window`, `min_batch`, `max_batch` | Batch window and its limits, in seconds. The default is 30 for directors and coordinators and 1 for others. |
| `log`, `urgent_status`, `no_wait_status` | The shared settings for this role only. |
| `startup`, `references`, `format` | What the role reads at start. See below. |
| `reads` | The older form of role reading. Use `startup` and `references` for new projects. |

### What a role reads at start

```json
{"roles": {
  "*":        {"startup": {"inject": ["@protocol"]}},
  "reviewer": {"startup": {"instructions": "Check transaction boundaries."},
               "references": ["@review", "@testing"]}
}}
```

- `startup.inject` prints documents in full at `seat start`. `references` lists documents to read later.
  `startup.instructions` adds text.
- A document can have [parts for one setup](../guides/setup.md#parts-for-one-setup), such as one harness or machine.
- The `*` role applies to all roles. Each role adds to it. Use `{"replace": []}` to clear a list.
- Each list has at most 16 entries per role.
- Check the result with `aos seat protocol reviewer`.

`aos project init` writes the `*` entry for a new project.
[Role reading](../guides/setup.md#role-reading) explains how to move from `reads`.

## Machine settings

Put these positive numbers in `~/.airstack/aos/projects/<id>/config.jsonc`. All checkouts of the project
on this machine share them.

| Key | Default | Meaning |
|---|---|---|
| `poll_seconds` | 60 | Time between GitHub polls of one topic. |
| `listener_grace` | 120 | Seconds without a wait before a seat counts as unreachable. |
| `open_days`, `obligation_days` | 30 | Life of an open message and an open item. |
| `acked_days`, `closed_days`, `attachment_days` | 30 | Life of read messages, closed messages and attachments. |
| `event_days`, `history_bytes` | 30, 512 MiB | Limits of the event history. |
| `log_days`, `log_bytes` | 1, 32 MiB | Limits of the logs. |
| `sync_days`, `attempt_days`, `observation_days` | 30 | Life of finished delivery records and imported facts. |
| `fence_days` | 30 (minimum) | Life of records that reject old sessions. |
| `inactive_days` | 30 | Fallback for retiring an unused seat. |
| `backup_days`, `backup_copies`, `backup_bytes` | 1, 3, 2 GiB | Backup interval, number and size. |
| `sweep_seconds`, `checkpoint_seconds` | 300 | Time between cleanup passes and database checkpoints. |
| `counter_ms` | 250 | Time between checks in a wait. |
| `retries`, `age`, `backoff` | 6, 3600, 0.25 | Tries, maximum age and first delay (seconds) for a queued comment. |
| `lease`, `request` | 2, 0.5 | Time limits of background work. GitHub uses its own longer limits. |

A deadline is fixed when AOS creates a message. A later change affects new messages only.

## Other files in the machine home

| File | Holds |
|---|---|
| `machine.json` | The machine alias and ID. |
| `projects.json` | Registered project IDs and display names. |
| `checkout-pins.json`, `checkouts.json` | Known checkouts. |
| `cli/<version>/` | Installed versions. |

- **Moved checkout:** run `aos project init` in its new location.
- **Moved project directory:** if `projects.json` names a project but its directory is gone, put the
  directory back. To start with empty state, remove that entry and run `aos project init`.
- **Separate Git directory** (`git init --separate-git-dir`): run `aos project init` in the primary
  checkout before you use a linked worktree.
