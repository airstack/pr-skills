# Land a PR

Follow the [shared rules](protocol.md). No merger seat, grant or queue exists. Whoever the brief allows to land runs the merge.

1. Read `aos report pr:<n>`. It shows the head, review, test and independence evidence, holds and risks.
   Check requested changes, failed checks and holds on linked issues.
   Preview with `aos --dry-run pr merge <n>`. Without a head, the preview names the last observed head.
   Read the `Issues` block. After retargeting, read the report again.
   If closing references are unknown, use `gh pr view <n> --repo <owner>/<repo> --json closingIssuesReferences`.
   AOS shows gaps. You decide.
2. Run `aos pr merge <n> --head <full sha>` with the head you checked. Add `--method squash` or `--method rebase`
   when repository policy says so. The default is `merge`.
   It merges that exact head once, in the foreground. It never queues.
3. Without `--head`, AOS merges the head it observes now. It warns when the evidence is for an older head.
4. Check the merge commit, observed target and issue closures in the result.
   For an intended closure that is missing, open or unknown, run `aos issue view <n>`.
   Recheck an open issue twice over a few seconds. Report open and unknown outcomes separately.
   A link records the work. A reference without a closing keyword only mentions the issue.
   Only closing references close issues on merge into the default branch.
   A local link alone never justifies closing an issue.
   The warning that the target can still be retargeted is expected.

## Merge a train

A train is one branch that contains several PRs, so that one full test run covers them.

1. Merge the exact reviewed head of each PR into the train branch, with a merge commit. GitHub does not recognize a squashed or rebased head.
2. Open a PR for the train branch with `aos pr create`. Its target is the target of the contained PRs. Test its head.
3. Land it as above: `aos pr merge <train> --head <full sha>`. Keep the default `--method merge`.
4. Never run `aos pr merge` for a contained PR. GitHub marks a PR with the same target as merged when its head is in the train.
   AOS records that when it next reads the PR. It adds the train PR if GitHub shows it clearly.
5. Wait a few minutes. Then read `aos report pr:<n>` for each contained PR. For a PR that is still open, first check GitHub itself.
   If it is open there too, compare its head and target with the train. A new head needs its own review, tests and merge.

## Check generated files

Run the repository's generator consistency check on the current integrated tree.
If the base moves, discard earlier results and rerun the check.
Use required checks with up-to-date branches where available.
Otherwise, test a scratch merge of the exact head into the current base in a disposable checkout.
Treat that result as advice. A base move after preflight remains possible.

## When it stops

- `MERGE_LOCKED`: another merge on this board is in flight. Inspect the holder with `aos report pr:<holder's n>`.
  Wait, or ask the user to approve `aos --override pr merge <n> --head <full sha>`.
  An override never repeats the holder's merge or an uncertain merge of the same PR.
- `PAUSED`: your board or lane is paused. Ask whoever set the pause.
- A hold on the PR gives advice. Ask whoever set it before you merge.
- `CONFLICT` on the head: the PR moved. A new head makes earlier review and test evidence historical.
- GitHub unavailable: nothing was submitted and nothing is queued. Run the merge again later yourself.

## Uncertain merge

1. Never submit the merge again after a lost reply or timeout. An open PR proves nothing.
2. AOS inspects the attempt by itself. To inspect now, run `aos pr merge --inspect <attempt>`.
3. If the outcome is still unknown, stop. Give the owner or director the PR, head, target and the attempt id.
