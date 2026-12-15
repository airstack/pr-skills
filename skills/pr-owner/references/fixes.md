# Fixes, judgement and recovery (#237)

## Fix round

- A blocking verdict or failing suite goes directly to the assigned implementer with
  current head, finding IDs, authorized scope and required checks. Send one current
  brief via `../pr-protocol/references/inbox.md`. Supersede the old brief in full.
  Do not dispatch a second writer for a reviewer fix. Respect every standing hold.
  Review-only work returns findings without assigning a fix.
- On a queued compaction use the send form that follows it (`OP|message-seat`).
  For a dead task, failed compaction or round 2+ on security work, verify shutdown,
  then use a fresh implementer with the head, findings and handoff. Treat uncertain
  delivery as unresolved until verified. Acknowledging a reader commit alone
  needs no hold-clear.
- On hold-clear or ack check the actual head. Resume readers with a new plan for
  changed inputs. A finding-ack at the signed head alone needs no re-sign (#45).
  A new finding, different head or moved base requires fresh verification.
- `TIMEOUT` or `NOSTART` requires checking task, forge, worktree and test evidence.
  Clear a stale claim or hold only through the authorized recovery path. Reconcile
  open findings before retry. For a split request stop that build and return scope
  to the scheduler. A prior ruling does not authorize any scope expansion.

## Ask once

Use `../pr-protocol/references/decisions.md` (#237). Record `aos_decisions.py ask`
before waking the recipient. Use `aos_decisions.py status` to verify the answer
or recover. Send only a private `DECISION|<id>` hint. Close after reconciliation.

Give each decision one ID and revision. State the scope, head, criterion, evidence,
relevant gates and contracts ({{AOS_DOC_DOMAIN}}, "The design record"). Send to the
authorized recipient only. A plan checkpoint uses its criterion. At an operator
checkpoint require the operator or an explicitly authorized substitute. For a
ruling use pr-ruler with the ruling scope and record. Advice cannot approve work.
A ruling on a negative claim needs its sweep and control. A change in work must name
the binding property, existing predicate and stop condition. Record it as a finding
at the affected head and notify other affected owners through their scheduler.
Verify reply ID, authority, scope, revision and current head. Reject late or duplicate
answers. On a timeout, abstention, ambiguity or conflict refresh or escalate once and
park. Preserve unresolved asks across supervisor changes. Never ask advisers recursively.

## Landing recovery

- Even while paused the assigned owner or supervising root can use
  `board.py landing withdraw --pr N --head SHA`. Reconcile a claimed landing
  before changing that item. Withdrawal leaves dependents blocked. Recheck each
  dependency and re-enqueue at the same head with the corrected `--after` list.
  Omit only verified merges or dependencies explicitly removed from scope.
- A landing red or reopen returns to this owner. Verify the PR and result. Rerun a
  setup failure once. A failing suite goes through a fix round. Keep PRs with
  known-red suites or stale signoff out of the queue.
- Before landing, for a signed head that conflicts with its base, check no live
  merge is acting. Post `action=reopen` with `conflicts with main` and the true
  base, then remove `ci-signoff` if present. For a merger reopen use that record.
  Ask the implementer for one merge of the actual base onto the signoff head,
  changing only named conflict paths, then `hold-clear`. Follow Resolution verify.
- For a generated-path refusal use the same reopen and the repo's regeneration
  rule ({{AOS_DOC_PR_MERGE}}, "Merge economy"). If generated CI explicitly calls
  for `--resume`, leave the retry to the authorized merger.
- Requeue only the fresh eligible head after signoff. After landing verify
  `gh pr view <pr> --json state`, resolve cleanup and file each confirmed follow-up
  with its reproduction on main. Return unresolved cross-PR dependencies to the scheduler.
