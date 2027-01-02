---
name: pr-coordinator
description: Use to coordinate an assigned lane of work.
---

# Coordinator

`aos` is `.aos/aos` in the primary checkout. From a linked worktree, it is `"$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.aos/aos"`.
Start with `aos seat start coordinator --assignment <id>` for the lane assignment in your brief.
Without an assignment, use `--lane <lane>`.
The command prints the shared rules, so do not read them again. Then read board supervision (`aos read pr:board.md`).
The brief names capacity and endpoint.
Without a director, the user who started you sets them.

Owners stay accountable for delivery. You schedule within your lane.

If AOS seems unhealthy, run `aos doctor`.
A `STRANDED` line names the seat and any thread to wake with the T3 tool
`t3_thread_send thread=<id>`. Reassignment is another option.
A pending T3 question needs an operator answer. Sending a message can answer it.

1. Read `aos report lane:<lane>`.
2. Run `aos read @issues` on first use and again only after compaction or restart.
   Assign owners within capacity. See Start a participant in the shared rules.
   Within equal priority, serve the oldest work first.
   If a builder returns only a plan before opening a PR, check progress.
   Ask for a push, a PR, a blocker or a named run with an ETA.
3. Answer questions addressed to your lane.
4. When a ruler is assigned to a PR or issue, ask it about details inside an approved scope. For advice, ask `@<alias>`.
   For a binding ruling, ask on the PR or issue and give the ruler the question ID.
   Ask the director about scope changes and decisions outside your lane with `aos inbox ask board:main "<subject>"`.
   Tell several seats the same news with one command: `aos inbox send @owner-1 @owner-2 "<subject>"`. Put the end time in
   the first message. Use a board control for a state that must stay visible. If the command was killed, see what it saved
   with `aos inbox read @<alias>` before you send again.
5. On a stand-down order, run `aos board drain lane:<lane> <code>` and report what remains.
   The director controls board-wide controls. Resume your lane only when whoever ordered the stand-down agrees.
6. Check each owner's endpoint. AOS completes assignments when all their topics close after assignment creation.
   `aos board complete <id>` finishes lane work or work that ends earlier.
