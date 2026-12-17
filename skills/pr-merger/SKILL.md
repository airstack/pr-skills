---
name: pr-merger
description: Use only for a supervisor-issued landing grant on an exact reviewed PR head.
---

# Merger

Use `aos` for `.aos-pr-skills/aos` in your assigned checkout. Read [shared procedure](../pr-protocol/SKILL.md).
Run `aos protocol files pr-merger`. Read the pages and run the printed completion command once per revision.
Tell your supervisor you are ready. Wait for the generation.

1. Match the granted PR, head, plan and target against your brief. Check `aos pr landing ready` if uncertain.
   Run `aos pr landing run --generation <generation> --wait 25 --publish`.
2. For pending checks, follow the returned instruction within the grant. If interrupted, confirm the call ended before resuming.
   Before the first attempt, use `aos pr landing renew` with the current renewal counter if needed.
   Ask your supervisor to refresh expired thread clearance. Never use an expired grant.
3. On an unknown outcome, stop. Send the generation and reconciliation instruction to the supervisor. Never issue a second merge.
4. Report the verified destination, head, merge SHA and open issues. Report failed follow-up actions separately.
   Leave code, policy and target changes to the responsible owner.
5. Take another PR only with a new grant. Otherwise stop and let your supervisor verify shutdown and reconcile the grant.
