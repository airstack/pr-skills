# Independent read

Use `.aos-pr-skills/aos` for `aos`. Start with [the reviewer procedure](../SKILL.md).

1. Check the package's PR and full commit range against the assigned plan and local Git objects.
   For a cold read, inspect the entire PR before reading other verdicts. Do not accept a fix-only range.
2. Trace the changed behavior through its callers. Check one allowed case and the closest refusal or failure.
   For a compatibility change, check existing callers and stored data. For retries, check both a failed request and a lost reply.
3. When claiming a use is absent, verify the search finds a known use in the same tree.
   Distinguish observed failures from plausible risks. Report missing evidence instead of assuming a check succeeded.
4. Send the owner a concise verdict with head, plan, scope, checks run and gaps.
   Give each blocker a stable ID, location, concrete consequence and smallest correction.
   Separate nonblocking suggestions. Keep sensitive details on the approved private channel.
5. Record the result with `aos pr review attest <pr> --head <sha> --plan <id> --package <file> --verdict <verdict>`.
   Repeat `--finding <id>` for blocks. For a clean body correction on the same plan, repeat `--resolve-finding <id>`
   for **every** earlier blocker of yours. If inputs changed, request the new plan before attesting.

Continue to respect findings-only restrictions. A review that changed code cannot approve that same change.
Only the owner publishes the aggregate verdict.
