# Terminal state compaction

Use the operator account to preview one merged PR, up to 16 retired seats, or both.
Select targets explicitly. This keeps each plan bounded and avoids a fleet scan.
The operation neither contacts the forge nor requires diagnostic history.

```sh
aos call retention.preview '{"seats":["i"]}'
aos call retention.apply '{"seats":["i"],"digest":"REPLACE_WITH_PREVIEW_DIGEST"}'
```

Use `{"pr":7}` for a PR. Review the affected resource count and the estimated
encoded payload bytes before applying. Submit the same selection and the digest.
The authority rechecks the touched revisions and pending wakes at commit.
A changed selection or stale proof requires a new preview. An identical completed
request returns its receipt.

## What survives

- A retired seat needs both its execution and route fenced. Its identity,
  parent, role, scopes and fences remain. Only duplicate routing information,
  model settings and the execution's protocol completion are disposable.
  An active or lost child, open assignment, outstanding effect or unresolved
  decision blocks compaction.
- A PR needs a completed landing and a matching merged observation at the exact
  head. A missing PR and a closed, unmerged PR both fail that check. Reservations,
  active grants, effects, pending wakes and incomplete reviews block cleanup.
  The compact proof at `retention/pr/N` preserves authors, cold readers, reader
  executions, package links and verdicts. Linked issues may still be open.
  Landing suppression, classifications, scheduler observations and retry
  receipts stay in state. Completed review requests and per-reader payloads
  leave the live review API.

## Measure

Run `python -m benchmarks.retention` to create an isolated temporary workspace.
The probe binds and retires 128 owners with protocol completions and compacts
them in batches of eight. It checks the reported byte change against SQLite.

## Automatic maintenance

Once per minute the managed watcher checks a page of up to 32 seats and
32 landing records. After 24 hours it can compact up to eight retired
seats and one landed PR per pass. Pending work defers cleanup. Restart
resets the scan position and revisiting an item is harmless. Without the
watcher, operators can still run the commands above.

Every write drops obsolete response bodies and their reference lists
in the transaction that supersedes them. A compact key and revision
remain so late retries still fail. This also works without a watcher.

A local 128-seat probe reduced resource bodies from 105,682 to 65,856
bytes. Receipts, including retained keys, grew from 4,361 to 12,934
bytes during manual cleanup. Automatic sweeps use resource checks and
create no sweep receipts. SQLite retains reusable pages. These numbers
measure payloads, not a fixed disk ceiling. Unique retry keys, tombstones
and execution fences still occupy space.
