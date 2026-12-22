# Review a PR

Follow the [shared rules](../protocol.md).

## Read

1. `aos report pr:<n>` shows the head, linked issues, tests and earlier reviews. If the head differs from your brief,
   tell the owner and review the observed head.
2. `aos pr diff <n>` prints its coverage. If files or patches are missing, run the two Git commands
   it prints in a checkout of the named repository. Check that `origin` points there.
   In a shallow clone, run `git fetch --unshallow` first.
3. `aos pr tests <n>` names the head, base and failed steps when available. Run only the checks needed to settle a doubt.
   Never assume a check passed.
4. Separate observed failures from plausible risks. Report missing evidence.

## Recheck a fix

If the original reader cannot resume, the owner selects an independent replacement of the required tier and role.
Read the original GitHub review and outstanding findings by ID. Compare the reviewed commit with the current head.
Inspect the delta with `aos read pr:review/delta.md`. Report the reviewed SHA and the new head in the verdict body.
Ask for any missing IDs or inputs. Verify each fix and check for regressions. Report this as a recheck.
For an initial cold read, start without earlier findings.

## Verdict

Pin every verdict to the head you reviewed with `--head <full sha>`.

- GitHub rejects native approval by the PR author's account. Without a role account, you use the project account.
- If your account opened the PR, use `aos pr review <n> --head <sha> --approve-comment --body "<evidence>"`.
  This comment sign-off does not count toward required GitHub approvals.
- With a different account, approve with `aos pr approve <n> --head <sha>`.
- For findings, give each a number, location, consequence and smallest fix. Collect all findings in one pass.
  Run `aos pr request-changes <n> --head <sha> --body "<findings>"`.
  If your account opened the PR, AOS publishes this as a review comment. GitHub does not enforce it.
- For comments without a verdict, run `aos pr review <n> --head <sha> --body "<comments>"`.
- `aos config` shows role accounts.
- Check the verdict, full head and review URL in the receipt.
  If you lost the output, read `aos report pr:<n>` before any repeat.
  AOS rechecks the GitHub review before reusing a receipt on the same head.
  If GitHub dismissed the approval, a new approval command submits again.
- The verdict notice reports your decision and head to the owner. A new head makes it historical.
- Message the owner only for context the notice cannot carry, such as findings that need explanation.
- If you wrote part of the change, tell the owner. Your approval is not independent.
