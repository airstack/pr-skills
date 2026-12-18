# Pause, drain and resume a fleet

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [director procedure](../SKILL.md).
Coordinators apply these steps within their lanes. Fleet pause and resume stay with the director.

## Resume

1. Read the latest user instructions. Run `aos report --fleet`. Check every page through the printed continuation.
2. Check pauses, holds, parked work, open rulings and outstanding follow-ups in the report.
   AOS shows the last known pause when the board is unavailable. Treat an unknown pause as active.
3. Resume an existing participant when the report shows it available. Inspect the PR and branch before you replace one.
   Silence or an ended thread does not prove that writes stopped.
4. After the paused cutover, end old sessions. Start fresh participants with the installed role skills.

## Pause immediately

1. Run `aos board pause --fleet --user --condition <code>`. Use a scope instead of `--fleet` when the user asks for less.
2. Tell each participant directly to stop new writes and report any action already in flight.
3. Inspect the destination of each uncertain write. Stop background waits you own.
4. Report remaining work, exceptions and the condition for resume to the user.

Only resume when the user confirms the condition: `aos board resume --fleet --reason "<reason>"`.
A single override leaves the wider pause in place. Never infer consent from a restart or an expired deadline.

## Drain before an upgrade

1. Run `aos board drain --fleet --until <time>`. Admission of new work stops now. Running work may finish until the cutoff.
2. Tell supervisors to finish current work within their existing authority. Do not launch replacements.
3. At the cutoff, AOS stops automated merges and parks unfinished work with its owner, evidence and next step.
   Inspect each uncertain write. It stays an exception. It never counts as drained.
4. Run `aos report --fleet` until it shows the fleet quiescent. Report live or uncertain participants separately.
5. Stop waits and schedules you own across checkouts. List any outside automation that can still act.
6. Leave state, worktrees and branches intact for the operator's upgrade and rollback.

## Check coverage

Report and watch rediscover missed work. They do not alert anyone when no agent waits.
For unattended guarantees, the operator runs independent monitoring with a reachable alert surface.
Without it, tell the user at startup. Never promise a timed rescue.
