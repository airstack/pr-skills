# Supervise a running fleet

Run `.aos-pr-skills/aos` for `aos` from the assigned checkout.
Follow the [director procedure](../SKILL.md). Coordinators apply these steps within their lanes and escalate fleet controls to the director.

## Manual startup

For a new root the unbound operator checks `aos --operator fleet assignment admit director`.
Only on `start`, use `aos --operator seat bind <seat> --role director --identity <identity> --execution <execution> --route <route> --routing-verified` with the verified receiver.
Set the assigned binding and run the startup command from the director skill.

## Reconcile on resume

To locate an existing director from an unbound operator session, use `aos --operator seat inventory`
then `aos --operator seat status <seat>`. Verify the private route and execution before resuming that thread.
A request to resume the original receiver does not authorize replacing it.

1. Verify the original binding and latest user instructions. If another execution owns the seat,
   use [receiver replacement](../../pr-protocol/recovery.md#replace-a-receiver) before taking over.
2. Check `aos fleet check`, `aos fleet status` and `aos seat inventory`.
   Continue with `--after` until the inventory is complete. Match each seat to its actual receiver.
   Check paused scopes, unresolved mail, assignment requests and remaining landing grants.
3. For lane work read `aos board show --plan` and `aos board orders`.
   Verify each item with `aos board read <order> --ack`. Resolve conflicting instructions with the user.
   Check the target, dependencies, priorities, capacity and existing reservations before dispatch.
   Send each lane the goal, allowed endpoint, exclusions and reporting expectations.
4. After an upgrade, ask each continuing receiver to reread its role skill and run its startup command.
   Keep the current pause until the user authorizes resume. Release only that pause.
   Check controls again before waking continuing seats. Preserve parked lanes and scoped holds.

## Pause immediately

When the user asks for an immediate pause, stop dispatch and apply `aos fleet hold <token>` as director.
Choose a fresh token for each pause. Keep the token and reason privately.
If already held, inspect the existing control. Never replace or release an unrelated hold.
Notify receivers directly. Ask them to stop new writes and report any action already in flight.
Verify the destination of uncertain writes. Stop background waits and suspend scheduled wakes.
Preserve active assignments. Report remaining work, exceptions and the conditions for resume.

Only the original holder or unbound operator can use `aos fleet release <token>`.
For a scoped hold repeat its exact scope and action. Never infer consent from a restart.

## Drain before an upgrade

1. Stop taking new work. Tell each supervisor to finish current assignments within existing authority.
   Respect existing holds. Keep receivers available until their outstanding actions are settled.
   Park blocked work only with authorization. Preserve the head, evidence, unresolved findings and next decision.
2. Verify each queue entry with `aos pr landing status <pr>`.
   Follow [landing supervision](../../pr-protocol/landing.md) for active grants.
   A timeout does not prove shutdown. Never drop reservations or delete state to clear a blocker.
3. Reconcile decisions, mail, board reports and pending writes. Finish children before their parents.
   Check every page of `aos seat inventory` against actual receivers, including older children.
   Release settled assignments with `aos fleet assignment release <owner> --request <id>`.
   Each supervisor verifies shutdown and retires its own children using [the finish procedure](../../pr-protocol/protocol.md#write-and-finish).
4. Collect lane reports, acknowledge them and verify all lanes have stood down.
   For a completed board, get its current version and run
   `aos board close <board> --expect <version> --intent <id> --report-file <file> --publish`.
   Keep private details in the [session report](../../pr-protocol/session-report.md).
5. Apply the fleet pause last. Stop all waits, monitors and independent schedules across checkouts.
   Ask the unbound operator to stop the shared service with `aos --operator service watcher stop` if running.
   Recheck inventory, holds and outstanding obligations. Report every exception before declaring a drain complete.
   Leave state intact for the operator's backup and migration decision.

## Check delivery independently

Arrange an authorized operator schedule outside the director's thread for `aos --operator watch overdue`.
During automatic operation escalation advances one supervisor every 120 seconds.
Check the reported state even on exit zero. Manual mode needs separate direct checks.
On an alarm inspect the source, receiver and service. On an inspection failure report the gap to the operator.
Use [missed wake recovery](../../pr-protocol/recovery.md#recover-a-missed-wake).
