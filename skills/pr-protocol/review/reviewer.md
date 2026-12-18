# Review an assigned package

1. Before reading, confirm your distinct seat, execution, route and identity. Do not share the owner's session.
   Run `aos pr review status <pr> --repo <repo> --head <sha> --plan <id>` with every assigned `--issue`.
   Verify the package header and scope against your brief. Wait for your assigned phase. Return mismatches to the owner.
2. Inspect the assigned diff and relevant callers. Cold readers use the full diff.
   Isolate dependencies in your own worktree. Never link node_modules to the primary checkout.
   Report a need for specialist review to the owner.
3. Trace the changed behavior through its callers. Check one allowed case and the closest refusal or failure.
   For a compatibility change, check existing callers and stored data. For retries, check both a failed request and a lost reply.
4. When claiming a use is absent, verify the search finds a known use in the same tree.
   Distinguish observed failures from plausible risks. Report missing evidence instead of assuming a check succeeded.
5. Run `aos pr review attest <pr> --head <sha> --plan <id> --package <file> --verdict <verdict>` once.
   Choose `approved`, `nonblocking` or `blocked`. Repeat `--finding <id>` for each blocker.
   For a clean body correction on the same plan, reread the fix and repeat `--resolve-finding <id>`
   for every earlier blocker of yours. If inputs changed, request the new plan before attesting.
6. Return one private verdict with head, plan, scope, checks and gaps. Give each blocker a stable ID,
   location, consequence and smallest correction. Separate nonblocking suggestions.
   On T3 use the delegated result when it reaches the owner. Avoid a duplicate inbox message.

Continue to respect findings-only restrictions. A review that changed code cannot approve that same change.
Only the owner publishes the aggregate verdict.
