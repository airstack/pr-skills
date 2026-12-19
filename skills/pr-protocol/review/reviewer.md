# Review a PR

Use `{{AOS_CLI}}` from the checkout root for `aos`. Follow the [shared rules](../protocol.md).
Use the same `--agent <alias>` on the review and verdict. Use the public alias in your brief or choose a short distinct public alias for this PR. Never use a private thread ID.

## Start

1. Run `aos pr review <pr>`. Add `--kind <kind>` for each requirement in your brief, such as `--kind security`.
   It returns the pinned head, scope, linked issue text, diff, test evidence and guidance. Use the printed commands for omitted details.
2. Add `--cold` only for a fresh full read. You must have no earlier part in this PR and no inherited conversation about it.
3. For a narrow fix to your own earlier cold finding, add `--follow-up` instead.
4. Read the returned guidance. If the head or scope differs from your brief, tell the owner and review the returned head.

## Read

1. Inspect the supplied diff. Use `aos pr diff <pr>` if it was truncated. Use `--round <n>` for a submitted delta. Use `aos git show <commit>` for one commit.
2. Trace the changed behavior through its callers. Check one allowed case and the closest refusal or failure.
   For a compatibility change, check existing callers and stored data. For retries, check a failed request and a lost reply.
3. When you claim a use is absent, verify the search finds a known use in the same tree.
4. Use the supplied test evidence. Refresh with `aos pr tests <pr>` only when needed. Run only the checks needed to settle a doubt. Never retest by default.
5. Run code in your own worktree. Never link node_modules to the primary checkout.
6. Separate observed failures from plausible risks. Report missing evidence. Never assume a check passed.
   Report a need for a specialist to the owner.

## Publish the verdict

- To approve, run `aos pr approve <pr>`. AOS records the reviewed head, your scope and your corrections.
- For findings, write them to a file. Give each a number, location, consequence and smallest correction.
  Collect related problems and side effects in one pass. Separate nonblocking suggestions.
  Run `aos pr request-changes <pr> --body-file <file>`.
- If output was cut short, run `aos pr reviews <pr>` to confirm your verdict. Never repeat a write to recover output.
- Add `--head <sha>` only when you inspected a different full head than your published start.

## Correct the change yourself

Follow the repository guidance on risk and editing. Editing ends cold status.

1. Make the correction with `aos git commit` on the PR branch. Keep it small.
2. Classify it with `aos pr approve <pr> --correction minor` or `--correction behavioral`.
3. For a behavioral correction, give a peer the printed delta command. The peer runs `aos pr approve <pr> --commit <sha>`.

Return the verdict once in your delegated reply with the head, scope, checks and gaps.
