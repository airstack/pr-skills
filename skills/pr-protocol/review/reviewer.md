# Review an assigned package

1. Before reading, confirm your distinct seat, execution, route and identity. Do not share the owner's session.
   Run `aos pr review status <pr> --repo <repo> --head <sha> --plan <id>` with every assigned `--issue`.
   Verify the package header and scope against your brief. Wait for your assigned phase. Return mismatches to the owner.
2. Use the independent read checklist below for cold reads, scope checks and corrections.
   Inspect the assigned diff and relevant callers. Cold readers use the full diff.
   Isolate dependencies in your own worktree. Never link node_modules to the primary checkout.
3. Identify concrete consequences and verification gaps. Report a need for specialist review to the owner.
4. Run `aos pr review attest` with the exact head, plan, checked package and verdict.
   Use `approved`, `nonblocking` or `blocked`. Supply a `--finding` for each blocker.
   For a body-only correction on the same plan, reread the fix and name each resolved blocker with `--resolve-finding`.
5. Return findings privately. The owner handles public feedback. Send the owner the verdict, evidence and limitations. Leave fixes to the implementer.

## Independent read checklist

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
