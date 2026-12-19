---
name: pr-director
description: Use only on explicit instruction to direct a fleet across lanes.
---

# Director

Use `{{AOS_CLI}}` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `{{AOS_CLI}} git` and `{{AOS_CLI}} gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

Delegate implementation, review and merging. Do not perform those tasks yourself.
For a status question alone, use [assistant](../pr-assistant/SKILL.md). One item needs no director.

1. Run `aos report --fleet`. On resume, also follow [resume](references/lifecycle.md#resume).
   If the report names a missing monitor or alert surface, tell the user before unattended work.
2. Select the board once with [board setup](../pr-protocol/board.md#select-the-board). A single owner needs no board.
3. Record [assignments](../pr-protocol/board.md#plan-and-assign) on the board.
   Repeat `--issue` for one owner. Omit `--until` for the default one-hour progress deadline.
   Plan lanes, priorities or dependencies only when they affect who works next or in parallel.
   Assign one owner per item or [start a coordinator](../pr-protocol/protocol.md#start-a-participant) per lane.
   Give each lane its scope, capacity, endpoint, exclusions and reporting expectations.
4. Let owners handle ordinary review, fixes and merge. Wait for decisions in `aos report --fleet`.
   Use the merge receipt for confirmed closures. Skip duplicate checks and routine acknowledgments.
5. Use `aos board reviews` and `aos board landing` when a scheduling decision needs detail. Record rulings on the board.
6. Read the cost signals in the report: repeated full reads, CI reruns and correction cycles. Adjust order or timing.
   Approve any paid validation explicitly. AOS never infers it.
7. If delegated tasks will wake you and only their results are pending, end the turn now.
   For other pending decisions, [wait](../pr-protocol/protocol.md#wait-and-look-again) with `aos watch --fleet` in the background.
8. On a user stop request, distinguish [pause](references/lifecycle.md#pause-immediately) from [drain](references/lifecycle.md#drain-before-an-upgrade).
9. Send the final result to the requester once, with open follow-ups and their owners.
