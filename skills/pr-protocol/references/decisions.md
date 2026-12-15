# Ask once and preserve the answer (#237)

Use `../scripts/aos_decisions.py` for an assigned owner's bounded question to
a **bound pr-ruler**. The requester is that owner, its scheduler or the root.
Verify the policy and private route first. A recommendation has no authority.
A ruling cannot grant dispatch, approval or landing. Use the existing operator
checkpoint for decisions reserved to the operator.

1. Put the question, criterion and evidence in a private brief. Keep a short
   reference to it. Assign the recipient for that exact PR or issue. Run
   `aos_decisions.py ask --owner SEAT --to RULER --question KEY --revision 1 --kind ruling --pr N --head SHA --ref REF`.
   Use `--kind advice` for a recommendation. For issue work replace the PR and
   head flags with `--issue N`. Use `--seconds N` to change the 600-second limit.
2. Only `DECISION|ID|new` needs a wake. Send only `DECISION|ID` on that route.
   A retry returns `existing`. Recover with `aos_decisions.py status ID` and
   reconcile delivery before resending. Keep the key stable across revisions.
3. The recipient checks status, reads the named brief and records its answer
   with `aos_decisions.py reply ID --revision 1 --kind ruling --ref REF`.
   Match the requested kind and revision. Use `--abstain` on uncertainty.
   Return the ID once through automatic completion or a wake. Never chain asks.
4. Check status again before use. Only `answered` carries an answer. Verify
   scope, revision, head and authority. Record resolution with
   `aos_decisions.py close ID --ref REF`. A new revision retires the previous
   request. Ignore late or duplicate replies.
5. On changed evidence, a timeout or abstention, refresh once or run
   `aos_decisions.py escalate ID --ref REF`, alert the supervisor and park.
   After escalation, close only after reconciliation. Exit 1 refuses a stale
   or unauthorized operation. Exit 2 means broken evidence. Stop on either.
