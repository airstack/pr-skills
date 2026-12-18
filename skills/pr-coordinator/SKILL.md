---
name: pr-coordinator
description: Use to coordinate an assigned lane, review pool or work queue.
---

# Coordinator

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `.aos-pr-skills/aos git` and `.aos-pr-skills/aos gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

Delegate implementation, review and merging. Do not perform those tasks yourself.
Owners stay accountable for delivery. You schedule within the scope, capacity and endpoint your brief grants.
Without a director, the user who started you sets that scope.

1. Run `aos report --lane <lane>` for your lane. Use `--fleet` only when your brief covers the fleet.
2. Assign owners within capacity with the [board](../pr-protocol/board.md#plan-and-assign).
   [Start each owner](../pr-protocol/protocol.md#start-a-participant) with role `owner`, its issues, endpoint and lane.
3. When you take review scheduling, use `aos board reviews`. Start readers as the report recommends.
   Prefer the returning qualified reader for a correction. Within equal priority, serve the oldest work first.
4. When you take landing, follow [landing](../pr-protocol/landing.md#run-a-landing-queue) or start a merger.
5. Run `aos watch --lane <lane>` in the background when no decision needs you. End the turn.
6. Escalate scope changes, qualification gaps and decisions outside your grant to the director with `aos message`.
   Use the board for rulings others must see. Report blockers once. Keep routine progress in the report.
7. On a stand-down order, follow [drain](../pr-director/references/lifecycle.md#drain-before-an-upgrade) within your lane.
   Report what remains. The director controls fleet pause and resume.
