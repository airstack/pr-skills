# Publish test-broker evidence

[test-broker](https://github.com/airstack/test-broker) runs test suites and records the results. AOS can publish
those results on a PR. This is optional.

Run the required suites through test-broker on a clean checkout of the commit
you push. Wait for them to finish. On the machine that ran them, publish
the results for the open PR. Replace the number and SHA with yours.

```sh
aos pr tests publish 12 --verified --head aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
aos pr tests 12
aos report pr:12
```

Publication starts no tests. It can publish failures. For example, if lint
failed and unit passed, the publication includes these lines.

```text
lint · failed · run L2 · remote
unit · passed · run L1 · remote
```

After a poll, both readers show the current statuses. Look for these lines.

```text
status · test-broker/lint · failure · verified · run L2 · remote · base unknown · https://example.invalid/comments/1
status · test-broker/unit · success · verified · run L1 · remote · base unknown · https://example.invalid/comments/1
Checks · 1/2 passing
```

Use `aos pr tests 12` for rerun history. It marks the current head with
`current` and prints the full SHA for an earlier head.

## Select runs

Use repeated `--suite NAME` options to select suites. Omit them for all
verified suites. Use `--days N` for 1 to 366 UTC days including today.
The default is seven. AOS reads only the local command below for this
default window. It never reads the broker database.

```sh
test-broker usage --runs --json --no-color --days 7 --repo sample/project
```

The JSON object must have schema `test-broker-usage/2` or a numeric minor
such as `test-broker-usage/2.1`, and a `runs` list. The read times out after
30 seconds or 10 seconds for backfill. If it fails, run `test-broker doctor`.

- AOS matches the repository without regard to case. It counts other heads
  separately. The full 40-character head must match the PR. If the checkout
  lacks the commit, fetch it with `git fetch origin <full-sha>`.
- The run's tree must equal the Git tree of that commit. A missing tree,
  a dirty snapshot or a narrowed run cannot qualify. The shape must be
  `whole`. The argument count must be zero or absent.
- AOS requires a run ID, suite name, environment, `endedHow=done` and
  ordered start and end times with time zones. Exit 0 passes. Exits 1–127
  except 3 fail. Exit 3, signals, incomplete runs and infrastructure
  failures give no result. Counts appear only if all shards supply valid
  passed, failed and skipped counts.
- The newest start time wins per suite. The higher run ID breaks ties.
  AOS lists skipped runs with reasons and warns about missing named suites.
  Without any qualifying run, publication returns `UNAVAILABLE` before writing.
  The message names up to five narrowed runs for the head. If your project tests only the changed parts, record
  the result with `aos pr tests publish <n> --state success --head <sha>`. AOS marks it as manual and not verified.
  A missing suite never blocks another command.

## Read or verify the evidence

AOS updates the oldest evidence comment by the publishing login or creates
one. It compares the comment and statuses before writing and reads them
back. Each suite gets a `test-broker/<suite>` commit status on the pinned
head. The status links to the comment. Its description includes the result,
run ID and short tree prefix, subject to the 140-character limit.

The first line identifies the PR. Consecutive run markers follow it.
The visible table is for people. For example, the marker block begins like this.

```html
<!-- aos:test-evidence v=1 provider=test-broker repo=sample/project pr=12 -->
<!-- aos:test v=1 suite=unit run=L1 head=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa tree=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb result=passed started=2026-01-01T00:00:00.000Z completed=2026-01-01T00:01:00.000Z environment=remote seat=%40owner-1 role=owner -->
```

Decode percent-encoded values. Each record requires the fields shown
except `seat` and `role`. It can also include the group `total`, `passed`,
`failed`, `skipped`. AOS excludes machine and account details, paths and
logs. Polls store evidence as facts. They send no inbox mail.

To use this evidence in your own CI, first check the latest status creator
against your trusted logins. Require a success for every required suite on
the exact head. Check the same author's evidence for that repository and PR.
Match the newest record for that suite and head to the run in the status
description. Check the tree against Git. Require `passed` for success or
`failed` for failure. Anyone with write access can set a status. Keep CI
if any proof is missing or ambiguous.

AOS labels matching polled statuses `verified`. A broker status without
matching proof is `unconfirmed`. A local verified receipt can appear before
the poll. For a manual claim, use `aos pr tests publish 12 --state success`.
The default context is `aos/manual`, labelled `manual`. Its description is
`Manual result · not verified`. Custom manual contexts cannot start with
`test-broker/`.

## Enable automatic backfill

Backfill defaults to off. In `.aos/config/runtime.jsonc`, or in its sibling
`runtime.local.jsonc` for one machine, set the following option.

```json
{"test_broker": {"backfill": true}}
```

After a fresh confirmation of a ready PR creation, `pr ready`, `pr approve`
or `pr request-changes`, AOS tries verified publication on the confirmed
head. It skips draft creation, ordinary review comments, previews and
inspections. A warning leaves the primary result intact. Publish late
results explicitly on the machine that ran them.

## Limits and recovery

- Select at most 24 qualifying suites per publication. AOS keeps three
  runs per suite, preferring the pinned head. It merges by suite and run ID.
  Conflicting heads, trees or results for the same key cause rejection.
  AOS refuses a stale result that would replace a newer winner.
- The publisher reads up to 1,000 comments and 300 statuses. The evidence
  body must be shorter than 60,000 characters. A malformed own marker
  stops edits. Check the comment, remove the broken evidence and republish.
- A head change before dispatch causes a conflict. A changed head or closed
  PR at execution causes rejection. Check the new head before publishing.
- If a reply is lost, use `aos pr tests publish --inspect <attempt>`.
  Inspection sends nothing. After an absent or partial result, publish
  again to fill the gaps. An identical publication reports `unchanged`.
- Different logins have separate comments. Machines with the same login
  share one comment and keep each run's seat. Concurrent edits can overwrite
  records. Republish missing records from their source machine.
