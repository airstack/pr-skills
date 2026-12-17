# Public PR feedback

Use `aos tag COMMAND --help` in an enrolled repository. Each feedback
command requires a bound seat, the enrolled repository, a PR number,
the current full head SHA, a stable `--intent` ID, a UTF-8 `--body-file`
and explicit `--publish`. Use `--body-file -` to read from stdin. Feedback
is public. Do not include private instructions, claims or other secrets.

```sh
aos --repo-root . --as o o1 tag verdict 7 --repo org/repo --head HEAD --plan PLAN --issue 42 --verdict approved --intent verdict7 --body-file summary.md --publish
aos --repo-root . --as i i1 tag hold 7 --repo org/repo --head HEAD --intent fix7 --body-file reason.md --publish
aos --repo-root . --as i i1 tag hold-clear 7 --repo org/repo --head NEW_HEAD --hold COMMENT_ID --intent clear7 --body-file result.md --publish
```

## Who publishes

| Command | Writer and evidence |
| --- | --- |
| `verdict` | The PR owner publishes the aggregate for a completed plan. Repeat `--issue` for each assigned issue. `approved`, `nonblocking` and `blocked` produce LGTM, NON-BLOCKING and BLOCKS. Give one sentence. A block also requires `--finding ID` for a verified finding at this head. |
| `finding` | The PR owner or a ruler assigned to this exact PR posts numbered blocking findings beginning with `1.` or `1)`. |
| `finding-ack` | The owner or assigned implementer names up to 32 verified comment IDs with repeated `--finding ID`. A finder cannot acknowledge their own finding through another seat. |
| `review-release` | The owner releases its own claim. The public tag explicitly names that owner to avoid releasing other seats' claims. |
| `hold`, `hold-clear` | The assigned implementer posts a hold. The same seat and GitHub login clear it with `--hold ID` at the final head. |
| `reopen` | The owner, assigned implementer or PR-scoped ruler explains why an existing signoff is invalid. The command requires `ci-signoff` to be absent. It never changes labels or starts CI. |
| `signoff` | The owner uses the separate [verified signoff workflow](review.md). After invalidation on the same plan, include `--after-comment ID` naming the invalidated signoff. |

Reviewers record their independent decisions with `aos review attest`.
The owner publishes their aggregate. Cross-seat releases, clearing
another actor's hold and acknowledging unverified external comments are
unsupported. The landing adapter checks the implementer's acknowledgment
against its local receipt. Resolved public history also requires
[operator approval](review.md#local-checks-before-the-grant).

## Retry after an unknown result

The provider records intent and an outstanding effect before the GitHub
write. The public v2 tag carries the seat, action and intent. A reply
must match the exact repository, PR, author and body before confirmation.
The authority keeps digests and receipt IDs. It stores no public prose.

If the reply is lost, repeat the **same command with identical input**.
A pending attempt searches for one matching comment. It never issues a
second post. A missing, ambiguous or changed destination requires
investigation. A new intent means a new publication. Preserve the
original intent until reconciliation finishes.

Head checks run before the write. GitHub issue comments lack an atomic
head precondition. A concurrent push can leave an old-head comment on
the PR. The comment receipt alone cannot authorize landing.
