# Seat replacement and scoped mail

A logical seat owns its assignment. Its current execution can use one delivery
address. Use a stable thread ID as the route for a thread and add the child
ID for a delegated task. Multiple provider sessions in the same thread share
one route. In an enrolled repository, verify the route before setting
`routing_verified`. The runtime checks uniqueness and fences old addresses.
Local confirmation of routing or shutdown is an assertion by the supervisor.
The runtime does not contact the harness to prove it.

Run `aos schema OPERATION` to inspect each request and response. Use the
[ordinary CLI or SDK](contracts.md) and keep sensitive payloads on stdin.

## Launch or retire a seat

Both `seat.bind` and `seat.continue` check launch holds on the fleet, caller,
target seat, lane and work. The check includes inherited assignments and
observed issue links even when the caller omits them from the request.

Use `seat.retire` only when the logical seat has finished. Read lane reports
and receive referrals before retiring a director. Retirement permanently
fences that seat and removes its private wake hints. Other recipients keep
their hints. Unread lane orders stay with the lane under fresh delivery IDs.
A later acknowledgment of a retired sender's message creates no wake for
that sender. Use a handoff to keep the same logical seat and pending work.

## Replace one receiver

1. The supervisor calls `handoff.begin` with the seat, its execution, a
   unique transfer ID and a reason. A root needs the operator. Resolve live
   landing leases first. The freeze covers the seat's subtree and its work.
   `handoff.abort` is available only before disabling the original execution.
2. Page through `handoff.inventory`. It returns resource keys, a snapshot
   digest and blockers. Close outstanding effects using actual destination
   evidence. Check monitors, schedules and queued wakes in the harness.
3. Stop the receiver. Prepare a fresh execution ID, verified route and a
   private random claim with `secrets.token_hex(32)`. Give `handoff.disable`
   the SHA-256 hex digest of the ASCII claim, the exact shutdown evidence,
   `receiver_disabled` and `routing_verified`. Identify every active descendant
   by seat and execution in either `survivors` or `lost`. The transaction fences
   old addresses, rotates pending IDs and reserves the next receiver.
4. Deliver the raw claim privately. As the new execution, call
   `handoff.bind` with the seat, transfer and claim. No other operation can
   run under a reserved execution. A failed launch or failed successor can
   be replaced by repeating disable with that exact ID, fresh proof, new
   claim and fresh destination. Omit the child lists and model changes.
5. The successor reads the inventory and reconciles pending work. It may
   read and acknowledge mail. Decisions wait until completion. Call
   `handoff.attest` with the snapshot digest. The supervisor calls
   `handoff.complete` naming the successor. Changed obligations require
   fresh inspection and attestation. Resume lost children with
   `seat.continue`, parents first, using new routes and executions.

## Publish and consume mail

`inbox.send` takes a unique message ID, subject, optional body and one
target such as `seat/ops`, `lane/deploy`, `pr/7`, `issue/9` or `fleet`.
Without a key, the audience is fixed at publication. With a key, future
matching seats also receive the current instruction. The current keyed
audience drops recipients when they retire or leave the target scope.
A lost seat keeps membership while it awaits a replacement. Replace a keyed
instruction with a new message ID, the same target and key, and
`replace` set to the current ID. Use `inbox.clear` for a keyed instruction
or `inbox.cancel` for a transient message. Previous readers see a removal
notice without the old body.

Use `inbox.list` for headers and `inbox.read` to read the message.
`inbox.ack` takes up to 32 distinct, current, read IDs and commits the
whole batch. A transport acknowledgment alone never consumes mail.
Persistent receipts belong to an execution. Acknowledged transient mail
stays acknowledged across replacement. `inbox.status` shows the sender or
authorized supervisor the counts for one publication.
