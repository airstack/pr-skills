# test-broker plugin

The optional test-broker plugin reports completed [test-broker](https://github.com/airstack/test-broker)
runs on a PR. It follows [Tests belong to the PR](specs/2026-12-17-scoped-work.md#tests-belong-to-the-pr).
It never starts tests.

```console
$ aos test-broker publish 203
#203 · unit · passed · reported on a13be42 · run L-105-mxssgfan
```

## What the command does

1. Resolve the PR and its full head through the forge adapter.
2. Read `test-broker usage --runs --json --days N --repo <owner/name>` from the checkout.
   The call reads the broker's history. It admits no run. Only schema `test-broker-usage/2` is accepted.
3. Keep a run only when all of these hold:
   - it has the same repository and the exact PR head;
   - its `tree` equals the tree of that head in the checkout, so it did not test a dirty or unknown snapshot;
   - it ended with `endedHow: done` and a test exit code;
   - it was a whole-suite run, not a narrowed one.
4. Hand one record per suite and run to the evidence publisher. It merges, trims and writes the comment.

An older head, a foreign repository and a dirty tree are never relabelled with the current head.
Runs for the same head that are skipped appear in `skipped` with a reason. Exit 3, signals (above 127),
interrupted, released, infra and not-started runs are not test results.

## Record

| Field | Source |
| --- | --- |
| `head`, `suite`, `run` | run `head`, `suite`, `id` |
| `attempt` | always 1. A rerun is a new broker run |
| `started`, `completed` | `startedAt`, `endedAt` as UTC ISO with milliseconds |
| `result` | exit 0 is `passed`. Any other test exit is `failed` |
| `environment` | `where`: `local` or `remote` |
| `inputs` | `tree:<tested tree>` |
| `total`, `passed`, `failed`, `skipped` | sum of shard log counts. Omitted unless every shard has them |
| `skill`, `agent` | `--skill` and `--agent`, falling back to `AOS_SKILL` and `AOS_PUBLIC_AGENT` |

`base`, `candidate` and `definition` are not set. The broker does not record them.
The newest three runs per suite are sent. The evidence publisher keeps the latest attempt and a short history.

## Options

| Option | Effect |
| --- | --- |
| `--days N` | Read N days of broker history. Default 7, at most 366 |
| `--suite NAME` | Publish only this suite. Repeat it. A suite with no verified run appears in `missing` |
| `--skill`, `--agent` | Add attribution fields |

The command returns `published`, `skipped`, `missing`, `warnings`, `summary` and `next`.
With no verified run it publishes nothing and says to run the suite. If the writer cannot confirm
publication, the command fails and names the retry: `aos test-broker publish 203`.

## Backfill

`aos.plugins.scoped.broker.backfill(api, pr)` runs automatically on `pr.ready`,
`pr.approve` or `pr.request-changes`. It never raises. A broker, git or writer failure becomes a
warning plus the retry command, so the PR action continues.
Enable backfill with `"testBroker": {"enabled": true}` in trusted `config.jsonc`. It defaults to off.

Run the repository’s required suite on the clean commit you intend to publish.
With backfill enabled, `aos pr create --ready` also runs `pr ready`. No extra publish step or runner change is needed.
If the suite finishes later or its history is on another machine, run `aos test-broker publish <pr>`
on the machine with the results. If a write is uncertain, inspect `aos pr tests <pr>` before retrying.

## Limits

- It reads only this machine's broker history. Runs from other machines are invisible.
- A tree match proves the content equals the head. It cannot prove the runner's environment.
- Narrowed runs, such as `test-file`, are not published as suite results.
- Pending records and integration `base` and `candidate` trees are not supplied.
- Counts come from broker shard logs. Local runs have none.
- The comment tag is a claim. See the spec for trust limits.
- The broker JSON can change. Unknown schema versions are refused.
