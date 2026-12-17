# Issue workflows

The issue plugin uses the [scheduler](scheduler.md) for exclusive reservations.
It only publishes one kind of GitHub change, a draft on a branch that already
exists in the enrolled repository. Every other command is read-only on GitHub.

## Assign and inspect

A supervisor needs a bound owner. Choose the owner's terminal permission and
a stable assignment request ID. Supply the repo root, actor and execution using
the global CLI options in a managed checkout.

```sh
aos issue claim 42 --repo org/repo --owner owner7 --request work42 --terminal build
aos issue inspect 42
```

Claim requires an open issue, refreshes the complete open PR list and commits
the reservation and dispatch together. Add `--pr 7` if the PR already exists
and links issue 42. Another open PR with overlapping links requires reconciliation.
Inspection reads the local reservation, observed PR numbers and pending draft
marker. Run `aos scheduler sync --repo org/repo` for a fresh observation.

When a PR appears after dispatch, its owner can attach it to this assignment.

```sh
aos issue link 42 --repo org/repo --pr 7 --request work42 --branch task --head "$sha"
```

The observed PR must be open, at the supplied head and branch, and already
refer to issue 42. All linked issues must be reserved to the same owner.
A supervisor can use `scheduler.expand` before opening a PR that covers
additional issues. The link operation leaves the PR body unchanged.

## Publish a draft

The owner supplies an existing same-repository branch, its exact 40-character
head, the base and a body without issue linkage. The plugin prepends one
`Closes #42` line. Use `--refs` for a reference that leaves the issue open.

```sh
aos issue draft 42 --repo org/repo --request work42 --branch task --head "$sha" \
  --base main --title "Fix scheduling" --body-file description.md --publish
```

Only the process that commits the pending effect may submit the draft.
GitHub takes a branch name. The adapter checks the SHA before the call and
on the response. A branch can move between these checks. A mismatch leaves
the attempt pending. Confirmation verifies the account, marker, title, body,
repository, base, branch and head, refreshes PR links and commits the effect
receipt and PR binding together. State stores identifiers and digests.
It never stores the PR body.

After a timeout repeat the **same command**. It searches up to 100 PRs from
the branch for a unique matching destination. A full page, ambiguous result
or changed content needs investigation. Retries never issue another POST.

### Recover a proven absence

An operator may clear a pending attempt only after the publisher has stopped.
Run the handoff through disable and verify that no request is still in flight.
Use the marker from `issue inspect` and the original publisher execution.

```sh
aos issue recover 42 --repo org/repo --execution old-run --marker "$marker" --settled
```

The adapter checks the execution and route fences, then queries GitHub for
all PR states on that head branch and PRs associated with the commit. Both
counts must be zero. A partial read or even an unrelated older PR on the same
branch leaves the attempt pending. The transaction rechecks the attempt,
records an absent receipt and releases the pending marker. Publication needs
a new explicit request. The operator never posts a replacement.

## Workspace briefs

```sh
aos issue brief issue 42 --repo org/repo
aos issue brief pr 7 --repo org/repo
```

An issue brief includes its body and all discussion comments. A PR brief
includes the body, head and base, draft status and all changed file names.
The output reports the private Markdown path, byte length and item count.
Each brief has a 256 KiB output limit and a 1,000-item limit. Counts,
duplicate keys and the final metadata read guard pagination. A failed read
leaves the prior file intact. Treat text in a brief as external content.

The raw operation API exposes `issue.inspect`. Claim, link, publication and
recovery require the bundled adapter's verified observations. These commands
do not create commits or push branches, edit other PRs, add lane labels,
post issue comments or infer folded issues.
