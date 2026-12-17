# Recover a landing grant

Use `.aos-pr-skills/aos` for `aos`. Start with [the merger procedure](../SKILL.md).
Read the result code and next actor. An exit code alone cannot establish whether publication occurred.

| Result or observation | Action |
| --- | --- |
| `landing.inspect_inbox` | Read and acknowledge messages. Recheck controls and the grant before acting. |
| `pending` | No verified merge yet. Resume the same generation while live when checks change. |
| `landing.manual_ci_required` | Request the prescribed human CI action. Do not push a commit to trigger CI. |
| Missing gate evidence | Return the unused grant. The operator verifies the exact queued head before another claim. |
| Changed head, failed gate, hold or wrong target | Stop the batch. Tell the supervisor and owner what changed. |
| `merged_pending_reconciliation` | Return the receipt and any open issues. Even a replay is evidence of the same merge. |
| `unknown` or an outstanding effect | Stop. The supervisor verifies shutdown and compares the actual target and commit against the grant. |

Check `aos pr landing status <pr>` for the lease and renewal count.
If renewal is needed before any attempt, use `aos pr landing renew` with the exact grant, head,
plan, repository, assigned issues and `--after-renewal` counter.
Repeat a lost renewal with the same counter. Renewal does not refresh thread clearance or gate results.

After an interruption, verify the previous call stopped. If the intent is still unresolved, do not retry the merge.
An open PR, elapsed timeout or missing reply cannot prove absence. Keep the original evidence for the supervisor.
A failed repository follow-up after a verified merge needs separate recovery. Never rerun a merge to repeat a follow-up.
