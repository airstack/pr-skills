# GitHub polling and delivery

AOS uses the GitHub CLI `gh`. It reads GitHub by polling. It has no webhooks and no server.
Store credentials only in `gh`. For each call AOS asks `gh` for the token of the configured account.
It does not change your active `gh` account.

## What AOS polls

AOS polls a PR or issue after a command names it. One poll reads one page. All agents on
the machine share the result. Polls run during `aos inbox --wait` and after writes. If nobody waits or
writes, nothing polls.

| Topic | Interval |
|---|---|
| Active | 60 seconds. Change `poll_seconds` in the [machine settings](configuration.md#machine-settings). |
| Finished, with no follow, open assignment or active directive | 4 hours, to notice a reopened PR or issue. |
| The same, but with open mail about it | 15 minutes, to notice a late reply. |
| Failed poll | A growing delay, up to about 15 minutes. |

For active topics with a complete scan, AOS asks GitHub for a summary of up to 32 due
topics in one GraphQL request per repository and account. One wait holds the project lease
for this request. If the summary matches, the report shows the time of this check.
AOS saves a summary for comparison only after the direct read that follows it finishes.
A change during the read can therefore trigger another read on the next check.

| Change | How AOS checks |
|---|---|
| Title, state (including reopen), first 20 labels and label count | Summary |
| New comment, edit to the newest comment, change in comment count | Summary. A drop in count also starts a full scan to verify deletions. |
| PR head, base, draft, mergeability, newest review and review count | Summary |
| Overall check result on the same head | Summary |
| Edit to an older comment, older review dismissal, individual check or status with the same overall result, other labels, linked issues | Direct read at least every five minutes at the default interval |

The five minutes bound the time until AOS requests a read while a wait runs.
Pages, retries and rate limits can add time. Changes can cancel out between checks.
AOS still reconciles missing comments hourly, including a deletion hidden by an addition.

New topics, unfinished or failed scans, explicit requests and PRs with pending or unknown
checks go directly to the page reader. Missing or invalid summaries and GraphQL failures
also fall back to this reader. At intervals of five minutes or longer every poll reads directly.

During a direct read AOS checks the issue or PR and its comments separately. For a PR it also checks reviews,
check runs and commit statuses. AOS sends the last ETag, a value GitHub supplies to identify
a response, so GitHub can reply without sending unchanged data. AOS checks the PR head again
between pages in case a push changed it.

Once per hour AOS checks the repository ID again and reads each active topic in full.
This finds deleted and changed comments.

`aos report pr:12` shows the **coverage** of the data:

| Coverage | Meaning |
|---|---|
| `unknown` | No poll has finished yet. |
| `scanning` | A scan needs more pages. |
| `complete` | The last scan read all pages. |
| `partial` | A request failed or the list moved. The error is on the same line. |

A report shows saved data. Check its age before you act on it.

## Rate limits

GitHub limits requests per account and hour. An authenticated request that returns
`304 Not Modified` does not count against the primary limit. An unchanged direct read can therefore
use no hourly REST quota. Summary queries use GitHub's separate GraphQL quota.
An exhausted summary quota does not stop REST reads. First reads, full scans, changed pages and requests without a usable
ETag still count.

When GitHub rate limits a direct read:

1. AOS stops all GitHub polls on this machine, for every project.
2. Reports and inbox headers show `GitHub rate limited until <time>`.
3. Polls start again at the time that GitHub names. If GitHub names none, AOS waits one minute.
   It never waits longer than about an hour.

The shared limit is in `~/.airstack/aos/github-rate-limit.json`. AOS replaces it as needed.
Commands that you run still try GitHub, and can fail with the same limit.

To use fewer requests:

- Raise `poll_seconds`.
- Follow only what you need. Complete assignments that ended early.
- Check other tools that use the same account.

## Comments can wait

AOS saves a comment first and then sends it. If GitHub is not available, the comment stays in the
**sync backlog**. A background helper retries it. The helper stops when the backlog is empty.

After several failures or one hour, AOS marks the comment as **stuck** and stops. `aos report board:main`
lists stuck items with their sync IDs:

```text
Unsynced backlog  3 messages · 1 stuck
```

To close a stuck item:

1. Check the PR or issue on GitHub. The comment may be there.
2. Run `aos --operator inbox resolve <sync id>`. This closes the item. It sends nothing.
3. If the comment is missing, send a new one.

## Other changes cannot wait

AOS runs these actions once, in the foreground: PR creation, readiness, reviews, merges, issue labels
and test results. If GitHub is down, the command fails and AOS queues nothing.

If the answer from GitHub is lost, the attempt is **uncertain**. The change may have happened.

- Never repeat the command. AOS checks the result by itself, first after 30 seconds and later less often.
- To check now, run the `next` command that AOS printed. It uses `--inspect <attempt>` in place of the
  other arguments, for example `aos pr merge --inspect <attempt>`. Inspection sends nothing.
- Each review that AOS publishes has a hidden marker with the ID of its attempt. Inspection accepts only the review
  with that ID, so an equal review of another seat on the same account does not count.
  An approval without text shows `Approved.`
- For PR creation, AOS needs exactly one matching PR, even if it has since closed. For manual test results,
  one or more matching statuses count. Both checks require the same account and a creation time in or after
  the second of the last GitHub read before the write. Older attempts without the time field skip the time check.
  If AOS could not save a usable GitHub time for a new attempt, check the result by hand.
- If inspection still leaves the outcome uncertain, check the PR, commit or issue on GitHub. Once you know
  the outcome and the sender has stopped, run `aos inbox resolve <attempt>`. Any seat can do this.
  Human operators use `aos --operator inbox resolve <attempt>`. This closes the local attempt without
  resending the change or recording it as successful.
- If AOS proves that the change did not happen, you can run the command again.

## Accounts

`account` in `project.jsonc` is the login for posts and PRs. A role can use another login:

```json
{"roles": {"reviewer": {"account": "team-reviewer"}}}
```

GitHub does not accept an approval from the author of a PR. Use a second account for reviewers, or let the
reviewer record a sign-off with `aos pr review <n> --head <sha> --approve-comment --body "<evidence>"`.
A sign-off does not count as a native GitHub approval.

GitHub also refuses a change request from the author of a PR. `aos pr request-changes` then publishes the findings
as a review comment. The comment starts with a verdict line and a hidden marker with the seat and the operation.

- AOS records `changes_requested`, as for a native change request. The owner gets the same notice.
- The request stays open until the same seat gives a new verdict. A session that takes over the seat can close it.
  After a push, `aos pr merge`, `aos pr ready` and `aos report pr:<n>` still show it first:
  `Changes requested by @reviewer-3 at 1a2b3c4 · not reviewed again since`.
- The line ends when the same seat approves, signs off or requests changes again, when GitHub shows the review
  as dismissed, or when the PR closes. A plain comment or the approval of another reader does not end it. If the seat
  is retired for good, the line says so and stays. The merger decides. Each seat has at most one line, for its latest
  request. If the PR is reopened, an unanswered request shows again. Native change requests follow the same rule.
- The history in `aos report pr:<n>` gives the outcome of each older request, for example
  `closed by approved-comment at 5d6e7f8` or `dismissed on GitHub`.
- If the local record is lost, AOS reads the request back from the marker. It accepts a marker only from the project
  account or from an owner, member or collaborator of the repository. An edit of the comment or a sign-off
  that AOS only reads back does not close such a request. A later verdict that the same seat gives on this
  machine closes it. A review without a marker belongs to its GitHub login.
- GitHub does not enforce it, and `aos pr merge` does not refuse. For enforcement, give the review roles their own
  `account` and require reviews on the branch.

Sign in to every account with `gh auth login` on each machine that uses it.
