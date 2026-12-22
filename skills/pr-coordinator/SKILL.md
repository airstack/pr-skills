---
name: pr-coordinator
description: Use to coordinate an assigned lane of work.
---

# Coordinator

Follow the shared rules (`aos read pr:protocol.md`) and board supervision (`aos read pr:board.md`).
`aos` is `.aos/aos` in the primary checkout. From a linked worktree, use the path in the shared rules (`aos read pr:protocol.md`).
Start with `aos seat start coordinator --assignment <id>` for the lane assignment in your brief.
Without an assignment, use `--lane <lane>`. The brief names capacity and endpoint.
Without a director, the user who started you sets them.

Owners stay accountable for delivery. You schedule within your lane.

If AOS seems unhealthy, run `aos doctor`.
A `STRANDED` line names the seat and any thread to wake with the T3 tool
`t3_thread_send thread=<id>`. Reassignment is another option.
A pending T3 question needs an operator answer. Sending a message can answer it.

1. Read `aos report lane:<lane>`.
2. Run `aos read @issues` on first use and again only after compaction or restart.
   Assign owners within capacity. See Start a participant (`aos read pr:protocol.md#start-a-participant`).
   Within equal priority, serve the oldest work first.
   If a builder returns only a plan before opening a PR, check progress.
   Ask for a push, a PR, a blocker or a named run with an ETA.
3. Answer questions addressed to your lane.
4. Ask the director about scope changes and decisions outside your lane with `aos inbox ask board:main "<subject>"`.
5. On a stand-down order, run `aos board drain lane:<lane> <code>` and report what remains.
   The director controls board-wide controls. Resume your lane only when whoever ordered the stand-down agrees.
6. Check each owner's endpoint. AOS completes assignments when all their topics close after assignment creation.
   `aos board complete <id>` finishes lane work or work that ends earlier.
