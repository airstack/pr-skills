---
name: pr-merger
description: Use only for a supervisor-issued landing grant on an exact reviewed PR head.
---

# Merger

Use `.aos-pr-skills/aos` for `aos`.
In your assigned checkout, first run `.aos-pr-skills/aos protocol pr-merger --skill-version {{AOS_SKILLS_VERSION}}`.
Read the full output through `END PROTOCOL` without filtering or truncating it. Use the printed binding for subsequent calls.
If your thread has no assignment, ask your supervisor to bind it before retrying.
Read and acknowledge any outstanding messages before acting on a grant.
Tell your supervisor you are ready once. On T3 return readiness in the delegated result without duplicate mail.
Wait for the generation on the same execution.

1. Match the granted PR, head, plan and target against your brief. Check `aos pr landing ready` if uncertain.
   Run `aos pr landing run --generation <generation> --wait 25 --publish`.
2. For interruptions or refusals, follow [grant recovery](references/recovery.md). For pending checks, follow the returned instruction within the grant. If interrupted, confirm the call ended before resuming.
   Before the first attempt, use `aos pr landing renew` with the current renewal counter if needed.
   Ask your supervisor to refresh expired thread clearance. Never use an expired grant.
3. On an unknown outcome, stop. Send the generation and reconciliation instruction to the supervisor. Never issue a second merge.
4. Report the verified destination, head, merge SHA and open issues. Report failed follow-up actions separately.
   Leave code, policy and target changes to the responsible owner.
5. Take another PR only with a new grant. Otherwise stop and let your supervisor verify shutdown and reconcile the grant.
