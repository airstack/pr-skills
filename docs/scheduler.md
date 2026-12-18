# Assign work and reconcile rulings

The [scheduler](../aos/plugins/scheduler/) owns one assignment per PR
owner and one exclusive reservation per issue or PR. The
[decision plugin](../aos/plugins/decisions/) stores rulings separately.
Both use the [operation API](contracts.md). Receipts alone cannot grant
a retry. Each planner checks current scope, authority and restrictions.

## Required reads

Text output starts with a page list, line counts and abbreviated digests. The final
`END PROTOCOL` marker repeats the protocol digest. If absent, check the command result
and read the entire output. A recorded version alone cannot prove the caller read it.
JSON retains the full digests. Director and queue startup can commit a fleet sync.

Read the assigned role's SKILL.md first. Run its startup command, for
example `.aos-pr-skills/aos protocol pr-merger --skill-version 0.9.0-rc.6`.
On a trusted T3 host this resolves the current thread against the assigned receiver.
Only a new director or standalone queue can start without a prior binding. The command checks admission,
binds the root, and returns setup and sync results. Retry in the same thread to resume.
A supervisor must bind children first. Outside T3 supply the verified binding in the environment.
Use `aos --operator protocol pr-director` to inspect without binding.
The response includes the shared procedure, the T3 runbook for a T3 route
and any configured readings. Directors, standalone queues and work-on-issue seats also
receive the landing procedure. The response never repeats the role skill.
Owners choose the review-reader or security-reader model policy before binding. For a security read, use `aos seat bind` with `--role reviewer --profile security-reader` and dispatch `pr-security-reviewer`. The profile adds security guidance. It preserves review counts, phase, independence and attestation rules.

The installed launcher compares the supplied version with the primary
checkout's installed tag. A match automatically records the version and
page digest for the bound execution. This records presentation only.
A mismatch returns the current pages and a reminder to reload the skill.
Later bound commands warn on stderr when the recorded version is stale.
An update still needs the operator or director to tell existing sessions
to reload. The reminder never grants or withholds permission to write.

Inspect the T3 defaults and repository policy with
`.aos-pr-skills/aos --operator protocol pr-merger`, even before enrollment.
Operator inspection, dry runs and calls without a version never update
the execution's record.

### Migrating required reads from 0.8

In `.aos-pr-skills/config/config.json`, use `roles.merger.requiredReads`
or the fallback `roles.*.requiredReads` to add repository Markdown paths
or a section such as `policy.md#Landing`. A matching list in
`config.local.json` takes precedence. Each file checks the exact role
before the wildcard. The default pages are always included. The
`@builtin` placeholder adds nothing. `@runbook` now reads
`.aos-pr-skills/policy/merger.md` for a merger. Explicitly add any
repository procedures that used to be referenced by the old skill.
Check the preview for every role before the switch.

## Walk through a local assignment

Use a fresh offline workspace. The explicit observation substitutes for
a GitHub read in this example only.

```sh
demo() { .venv/bin/aos --workspace scheduling "$@"; }
lead() { demo --as d d1 "$@"; }
owner() { demo --as o o1 "$@"; }

demo call seat.bind '{"seat":"d","execution":"d1","role":"director","identity":"alex"}'
lead call seat.bind '{"seat":"o","execution":"o1","role":"owner","identity":"jo","parent":"d"}'
demo call scheduler.observe '{"pr":7,"branch":"feature","issues":[42],"head":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","state":"open","generation":1}'
lead call scheduler.reserve '{"owner":"o","request":"task7","terminal":"land","prs":[7]}'
lead call scheduler.dispatch '{"owner":"o","request":"task7"}'
owner call scheduler.status '{"owner":"o"}'
owner call scheduler.inspect '{"pr":7}'
```

The reservation includes issue 42. A second owner cannot acquire it
while this assignment is open. Dispatch commits the owner's wake in
the same transaction. A retry with the same request rechecks the work
and leaves an unchanged assignment alone. A new terminal permission
requires a new assignment.

| Operation | Caller and boundary |
| --- | --- |
| `scheduler.admit` | Advisory routing for director, queue, item, merge or status work. Actual writers check again. |
| `scheduler.refer`, `scheduler.receive` | An operator sends an identified reference to the incumbent director. Only that director receives it. |
| `scheduler.reserve`, `scheduler.dispatch` | The owner's immediate supervisor declares terminal permission and a stable request ID. Review permits reads, build permits changes and land permits landing subject to the review and merger rules. |
| `scheduler.expand` | The supervisor adds issue scope. The plugin refreshes scoped mail for the owner and its children. |
| `scheduler.bind` | The owner attaches an observed open PR with an exact branch and verified issue links. A follow-up can replace a confirmed closed or merged PR. The issue stays reserved. Outstanding effects or landing work block removing a PR. |
| `scheduler.release` | The supervisor releases work after children stop, effects settle, decisions close and landing completes. Use the same owner and request ID as dispatch. |

## Refresh from GitHub

A managed workspace requires its enrolled repository. The
[adapter](../aos/plugins/scheduler/github.py) reads GitHub outside the
writer lock. It combines closing links and issue references in the PR body
and discards the text before submitting evidence. The planner checks the
snapshot generation and watcher generation again at commit.

| Command | Coverage |
| --- | --- |
| `aos scheduler sync --repo OWNER/REPOSITORY` | Require a complete snapshot and terminal proof for every previously open PR that disappeared. A failed read leaves state unchanged. |
| `aos scheduler sync --repo OWNER/REPOSITORY --pr 7` | Prioritize PR 7 in a bounded sweep. Require the named PR and complete link inventory. Other PRs may have gaps. Repeat the flag for multiple PRs. |
| `aos scheduler snapshot` | Check `gaps`, `incomplete` and the observed open PRs. An unverified disappearance retains the last open record. |
| `aos scheduler inspect 7` | Read one verified observation in the caller's scope. |

The [watcher](../aos/plugins/scheduler/poll.py) shares one sweep per
minute across lanes. Each pass uses at most four GraphQL requests, one at
a time. Up to three fetch open PR pages of 50 rows. The rest rotate across
missing PRs and review thread pages. The list cursor, rotation and one
bounded review checkpoint survive a restart. Resumption checks the head
and first page. A partial thread scan never replaces complete evidence.

A per-PR failure marks the source degraded and keeps that PR's last good
evidence. Healthy PRs continue at the ordinary cadence. A failed whole
source uses the watcher's retry backoff. A GitHub field error can be
isolated only when its path identifies the affected row. Never infer
closure from absence. Only a checked closed or merged response releases
an open PR from the list.

Managed assignments need an inventory younger than 120 seconds. If all
open PR links are known, a missing review or delayed closure blocks only
the affected PR and overlapping scope. Unknown links or a scan spanning
multiple passes block collision-sensitive writes. On
`scheduler.refresh_required`, refresh before retrying. Use the complete
sync for inventories beyond the bounded sweep. A fresh CI wait uses the
evidence for its own PR, even when another PR is unavailable.

The first observation establishes a baseline. A change to the head,
state, links, CI, signoff label, mergeability, review decision, discussion
or unresolved threads wakes the assigned owner and supervisor and any
active merger holding that PR. For owners assigned directly by a root to land,
the owner handles CI, review, signoff and mergeability until enqueue wakes
the root. Head, state and linked issue changes still wake both. Coordinators
keep their own notifications because enqueue goes to the root.
An observation grants no authority.
An identical snapshot within 30 seconds needs no write. Later identical
snapshots refresh only the source record.

The [signal reader](../aos/plugins/scheduler/signals.py) preserves known
mergeability through a temporary unknown at the same head. It digests
comment and review totals, the ten newest IDs and update timestamps per
channel, review states and unresolved thread IDs. Edits outside those
tails can be invisible. The limits are 1,000 threads per PR, 100 labels,
64 local issues per PR and 100 pages of 50 PRs for complete sync.
The normalized request must also fit 64 KiB. A larger repository needs
staging before raising these limits.

## Ask a ruler

Continuing the example, bind a ruler to the exact issue or PR. Pass
an evidence reference. Keep the underlying question out of diagnostics.

```sh
lead call seat.bind '{"seat":"r","execution":"r1","identity":"lee","role":"ruler","parent":"d","pr":7}'
owner call decision.ask '{"owner":"o","ruler":"r","kind":"ruling","question":"depth","revision":1,"ref":"brief-7","pr":7,"head":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}'
```

Use the returned `data.id` in the following calls.

```sh
demo --as r r1 call decision.answer '{"id":"ID","revision":1,"kind":"ruling","ref":"result-7"}'
owner call decision.status '{"id":"ID"}'
owner call decision.close '{"id":"ID","ref":"applied-7"}'
lead call scheduler.release '{"owner":"o","request":"task7"}'
```

The requester can be the owner, supervisor or assignment root. A reply
requires the assigned ruler execution, an unchanged scope and PR head,
the question revision and the correct kind. Set `abstain` on the answer
to decline. The watcher can run `decision.expire` through the provider
API to remove obsolete delivery and notify each requester once. A
ruling still blocks landing after timeout, abstention or reply. Its
requester must reconcile it. Escalating with `decision.escalate` parks
the question until explicitly closed. Advice does not block landing.

A higher revision supersedes an open question from the same requester
unless escalated. A handoff freeze covers both the prior and the new
parties, even when the owner has since moved to a follow-up PR. The
requester can close a stale question after the freeze lifts.
