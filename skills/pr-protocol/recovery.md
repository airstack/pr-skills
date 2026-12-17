# Recover a seat or delivery

Run `.aos-pr-skills/aos` for `aos`. Start with the [shared procedure](protocol.md).

## Recover a missed wake

1. Check `aos seat whoami`, `aos fleet check` and the original work. Respect any hold or freeze.
   Check `aos inbox list`, applicable board orders, assigned PRs, decisions and landing status.
   Compare GitHub with local observations. If evidence is incomplete, report the gap before acting.
2. Run `aos service watcher status` for a service problem. If automatic delivery is off or unreliable,
   agree on direct wake messages and a bounded independent check with the supervisor.
   Use `aos watch mode manual` for this execution. Avoid loops that immediately rearm a manual wait.
3. For a private instruction, send `aos inbox send <id> --target seat/<seat> --subject <topic> --body-file <file> --notify-ack`.
   Keep the message ID. Only after confirmed delivery failure send one direct wake to the verified receiver. A direct nudge grants no authority.
   If the receiver is missing, tell its supervisor. Never replace a seat solely because of silence.
4. For an overdue alert, verify the original recipient handled the work.
   Acknowledging the reminder does not clear the recipient's obligation.
   Restore configured waits with `aos watch mode auto` after verifying delivery.

## Recover an interrupted write

For a manual write, inspect `aos fleet effect status <key>` and the original destination.
Reconcile the exact attempt with `aos fleet effect reconcile <key> --attempt <n> --outcome done --evidence <ref>`.
Use `absent` only after proving the sender stopped and the action cannot still arrive.
If uncertain, preserve the key and evidence and escalate. Use each managed command's own recovery path.

## Replace a receiver

The direct supervisor handles a child. An unbound operator handles a root.
For a live merger lease follow [landing supervision](landing.md) first.

1. Run `aos seat handoff begin` with the current execution, reason and a unique transfer ID.
   Inspect every page of `aos seat handoff inventory <seat>`.
   Reconcile pending writes. Before disabling, use `aos seat handoff abort` if the original receiver can safely continue.
2. Stop the old receiver, monitors and queued wakes. Verify shutdown independently.
   Prepare a fresh execution and verified destination. Generate a private 32-byte random claim as hex.
   Give `aos seat handoff disable` the SHA-256 digest of the ASCII claim, shutdown evidence and verified route.
   Account for every active descendant as surviving or lost. Keep the claim out of logs and command arguments.
3. Deliver the claim privately. With the reserved binding the successor first runs
   `aos seat handoff bind <seat> <transfer>` with the claim on stdin.
   If that receiver fails, repeat disable for that execution with fresh proof, destination and claim.
4. The successor checks inventory, assignments, controls, mail and pending work.
   Run `aos seat handoff attest` with the current snapshot. On changes, inspect and attest again.
   The supervisor runs `aos seat handoff complete` naming the successor.
   After completion, the successor runs the full startup command from its role skill.
   Close or escalate decisions only after completion. Restore lost children with `aos seat continue`, parents first.
