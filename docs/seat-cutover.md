# Seat and assignment recovery

Use the bound caller in the installed checkout. Replace example IDs with
the IDs from dispatch or inventory. A supervisor is the seat's recorded
parent. A coordinator can manage its own owners and an owner can manage
its own reviewers.

## Inspect, park and finish

Run `aos seat inventory` for your subtree. Add `--lane deploy` to filter
or `--retired` to include terminal seats. A nonempty `after` value is the
next page's `--after` argument. The operator can inspect the entire fleet.
A seat is created on bind, so a planned but unstarted receiver has no
seat row.

| State | What to do |
| --- | --- |
| `active` | Verify the actual receiver in its harness. A stored binding alone does not prove liveness. |
| `frozen` | Inspect the [handoff](seats.md) before taking further action. |
| `lost` | The handoff fenced this execution. Continue the seat to keep its work, or retire it after reconciling the work. |
| `retired` | The logical seat is closed. Its last execution and end time remain visible. |

A pause applies independently of receiver state. To stand down a lane,
the director runs `aos fleet hold parked --lane deploy`. Inventory shows
the applicable pause tokens. The holder can run
`aos fleet release parked --lane deploy` to resume. Action-specific holds
are narrower than a pause.

After the harness confirms a direct child stopped, its parent can retire
the exact execution. Use the actual shutdown evidence reference. Resolve
open effects and decisions first and work from children up. An owner
retires its finished reviewer after the verdict is recorded. A coordinator
can release a finished owner's assignment and retire its receiver in the
same transaction, including when an issue closes without a PR.

```sh
aos seat retire reader7 --execution r1 --evidence task-ended-17
aos seat retire owner7 --execution o1 --evidence task-ended-18 --release-request work42
```

Use `aos fleet assignment release owner7 --request work42` separately to
release only the reservation. A wrong request, a changed execution or a
live child leaves the assignment in place. The supervisor supplies the
evidence. The runtime does not query the harness or infer shutdown from
inactivity. Retirement removes that receiver's pending notifications.
Use `aos seat continue --help` instead for a lost child with work to deliver.

The [0.8.5 import](migration.md) reserves terminal IDs and fences old
routes. It does not import the old 0.5 assigned-without-execution shape.
Resolve those stale rows in the source installation before migration.

## Fold a second issue or bind a follow-up

The supervisor can add an issue to an existing build or landing assignment
after approving the scope change. Keep the original assignment request ID.

```sh
aos fleet assignment expand owner7 --request work42 --issue 43
```

If issue 43 already has a linked open PR, pass `--pr 8` on that same
command. This reserves both in one transaction. Include any other newly
linked issues explicitly. The scheduler refuses overlaps. A single-issue
root cannot use expansion to grant itself a different issue.

The owner verifies the forge link and branch. Once the body has the
correct closing reference, use the following command to record it.

```sh
aos issue link 43 --pr 8 --repo org/repo --branch follow-up --head "$HEAD_SHA" --request work42
```

For a follow-up to an already assigned issue, the owner can use
`aos fleet assignment bind owner7 --request work42 --pr 8 --branch follow-up --issue 42`.
A confirmed closed or merged PR leaves the assignment automatically
after its effects and landing work settle. An absent observation cannot
prove closure. Refresh the old and new PRs with
`aos fleet sync --repo org/repo --pr 7 --pr 8` when needed.

## Ask a ruler about an existing grant

A director can name a PR-scoped ruler in the grant instructions. The
coordinator asks that bound ruler about fit within the approved scope.
Pass the original grant reference and current head. Use a distinct
question ID for each question.

```sh
aos fleet decision ask fit-helper --owner owner7 --ruler ruler7 --kind advice --revision 1 --pr 7 --head "$HEAD_SHA" --ref board/123
aos fleet decision answer "$ID" --kind advice --revision 1 --ref board/124
aos fleet decision close "$ID" --ref applied-124
```

The ruler answers and the requester closes. Advice changes no permissions.
For a binding decision use `--kind ruling` on both ask and answer.
Send new scope to the director. The runtime checks assignment, ruler,
execution and head. It cannot infer the boundaries of a prose grant.

## Change a build assignment to landing

When authorized to land, keep the build owner and its readers. Before
releasing the assignment, the direct supervisor checks its scope and
promotes it in place. Include every current PR, repeating `--pr`.

```sh
aos fleet assignment status owner7
aos fleet assignment promote owner7 --request work42 --pr 7
```

The owner can now sign off and enqueue after the usual checks. This does
not authorize a merge or transfer reviews to a different owner. A changed
head or policy still needs verification. Review-only assignments cannot
be promoted.

## Retire a confirmed batch

For a drain, the unbound operator can collect exact seat and execution
pairs from `aos --operator seat inventory`. Verify each receiver has stopped
in its harness. A completed turn, an old timestamp or a verdict alone
does not prove shutdown. Keep the evidence private.

```sh
aos --operator seat retire-batch --pair owner7 o1 --pair reader7 r1 --evidence stopped-17
```

Inspect the preview. If the evidence covers every listed execution, repeat
the command with `--confirm-shutdown`. The command never adds unlisted
seats. It checks children before parents, even if the parent appears first.
Other seats in the same lane do not count as children.

Each eligible seat commits separately through the ordinary retirement
checks. An unlisted active child, changed execution, open assignment or
unresolved effect can still block retirement. Review the per-seat results
even on a nonzero exit. Resolve outstanding work separately. After an
interruption, preview the same pairs again. Already retired seats are
harmless. Never substitute a newer execution without fresh shutdown proof.
