# Keeping review evidence current

## Before the first read

Check the PR body against local merge requirements before planning. Give each
reader its own seat, execution and verified delivery address. A subagent sharing
the owner's session cannot serve as its reader. Bind the seats and run
`aos pr review plan` before anyone reads. The plan checks identities against
the owner, contributors (including retired implementers) and each other.

A repository can set `AOS_REVIEW_FINDINGS_ONLY="security performance"` under
`managed.environment` in the trusted branch's `.aos/config/config.jsonc`. Pass the reported
`restricted` mode to the reader. In restricted mode report suggested changes
and leave commits to the implementer. The CLI refuses an edited attestation.
It cannot prevent pushes made outside the CLI.

## Keep a classification across cosmetic changes

The owner, its coordinator or root can inspect the recorded class with
`aos pr review classification 7`. No record returns `empty`. To check
freshness, include the current head and every assigned issue.

```sh
aos pr review classification 7 --repo org/repo --head HEAD --issue 42
aos pr review status 7 --repo org/repo --head HEAD --issue 42 --plan PLAN
```

A gate list, closing reference or cosmetic change to a Review depth line
does not invalidate a read. Closing intent and gates still need to pass at
landing. A change that alters the cold-read requirement counts. New input
requires another root decision. The coordinator can inspect that decision
but cannot lower floors or grant an exception. Repeating the same decision
leaves the plan and deliveries alone.

## Correct a blocked verdict after a body-only fix

Re-read the fix on the original seat, execution, head, plan and package.
List every finding from your earlier block. For example, after fixing a
missing closing reference, the original reader can run this command.

```sh
aos pr review attest 7 --head HEAD --plan PLAN --package review.md --verdict approved --resolve-finding F1
```

This records the resolved IDs on the current result. It cannot undo another
reader's verdict, an edit to code or an incomplete resolution. Other blocks
still count. The cold pass opens only after all ordinary readers clear their
blocks. A public finding still needs its separate public acknowledgment.

## Diagnose a policy change across queued plans

`aos pr landing ready` and `select` show the reason for each local refusal
encountered while choosing a batch for your root. Between grants run
`aos pr landing ready --repo org/repo` to compare the current target policy
with all your queued classifications in one pass. This checks the shared
policy only. The grant and merge still verify the full inputs for each PR.

On `review.policy_changed`, use the fresh classification command above to
read the original and observed policy digests. Review the actual policy
diff. When it changes the meaning for this PR, classify again and collect
a new round. Only the assignment root can attest equivalence for an existing
signed plan after a prose edit. Supply the exact observed digest and the
previous classification ID, using the existing class and reader counts.

```sh
aos pr review classify 7 --repo org/repo --head HEAD --issue 42 --owner o \
    --level standard --reads 1 --cold 0 --previous CLASS \
    --carry-plan PLAN --reviewed-policy DIGEST
```

The authority verifies the original signoff, assignment, roster, package
digests and decisions. It refuses changes to the PR evidence, review floor,
priority rules, findings-only policy or documentation exemption policy.
An accepted ruling records the authorizing execution and previous policy
on the new classification. It keeps the signed plan ID and queue position.
It grants no merge permission. A plan from a build without separate policy
fingerprints requires a fresh classification and round.
