# Unified watch

Run `.aos-pr-skills/aos` from the checkout. In this file `aos` means that launcher.
The collector reads shared state once for the fleet. It never posts, classifies, dispatches,
lifts a pause or merges. It runs in shadow mode. Shadow mode records pending work but wakes no seat.
Keep every existing wait, board watch, PR sweep and switch until the operator enables your seat.

## Run the collector

Only the bound director or a queue root supervises the collector. Run it in the primary checkout.
Start it only when the owner approves a shadow evaluation. Arm it with `OP|background`:

```sh
AOS_AGENT='<seat>' AOS_EXECUTION='<execution>' AOS_SKILL='<skill>' .aos-pr-skills/aos watch start --shadow
```

- `WATCH-BUSY|generation=<n>|…` with exit 1 means a collector already runs. Do not start another.
- `WATCH-GAP|<source>` reports a failed source once per outage. Pending work stays.
- On `WATCH-UNRESOLVED|board=<id>|comment=<id>`, verify the directive on the board. It wakes no lane.
- `WATCH-STOPPED|fenced` or `WATCH-EXIT|binding` ends the run. Start it again only from a current binding.
- To stop it, run `aos watch stop` as the same binding. Stop it before you stand down.

`aos watch status` needs no seat and writes nothing. It shows the mode, generation, heartbeat age,
source reads, the oldest reason of an enabled seat, gaps and quiet settings. Exit 2 means degraded storage.
Then use the existing waits and tell the owner.
`PR-GAPS` lists up to 20 PRs with missing evidence. Other PRs stay on the normal sweep.
If a gap persists, check comments and reviews directly on that PR. Keep its existing wait until coverage recovers.

`aos watch report [--hours <1-168>]` needs no seat and writes nothing. It gives shadow evidence by role.
A `mode=shadow` line counts hypothetical wakes. It never shows a delivery. `cleared` and `clear_p50_s`
measure when the source cleared, even if no seat acted. `open_notices` counts PR, classification and
review notices that stay open until the source changes. These do not count as `late`.

A `mode=enabled` line shows deliveries, acknowledgments and missed wakes. An enable or disable splits
open work by mode. `switched` counts parts that ended at a mode change. A split never counts as a repeat.
The `UNKNOWN|` line names what the collector cannot see, such as when an existing wait woke a seat.

## Enable a seat

Only the primary operator enables or disables a seat. Run it in the primary checkout without seat exports:

```sh
.aos-pr-skills/aos watch enable --seat '<seat>' --execution '<execution>' --operator --pilot
.aos-pr-skills/aos watch disable --seat '<seat>' --execution '<execution>' --operator
```

Use `--pilot` for one receiver at a time. Use `--parity` only after the owner accepts offline parity.
Only the director can receive managed delivery without a parent. Other seats need an active parent.
Each receiver needs a unique delivery route.
A standalone root without an independent wake keeps the manual path. A new execution starts on the existing wait.
The same enable again prints `|unchanged` and keeps the open token.
`PARENT|<parent>|arm=…` means the parent is not enabled. Tell that parent to arm a forward-only wait.

## Wait on an enabled seat

1. Arm `aos watch wait` with `OP|background` and your binding exported.
2. Exit 1 or 2: use your existing wait for this wake. Do not loop on the watch.
3. `WATCH-WAKE|token=<token>`: read each `REASON|` line. It holds IDs and codes only.
   Urgent reasons come first. Check the effect journal and the source before you act. A wake can repeat.
   For `offer-stale` or `offer-expired`, run `aos board landing select`. Only a current offer permits a claim.
   A `decision` reason with code `stale` means the receiver can no longer reply. Refresh the request or escalate it.
4. After you reconcile every reason, run `aos watch ack <token>`.
   An ack never acknowledges an inbox message, closes a decision or consumes an offer.
5. `REFUSED|replaced token` means the batch changed: a pause, a hold, a newer revision or urgent work. Wait again.
6. `WAIT|idle`: arm the wait again.

`more=1` means more work waits. Ack, then wait again. A page holds at most 32 lines after the header and 4 KiB.

## Use your parent as transport

Without background support, run `aos watch wait --via-parent` once, then end your turn.
`parent_waiting=no` means your parent has no watch wait yet. Your work still reaches it after the grace.
`WAIT|busy|transport=self` means a direct wait of your execution runs. Use one transport only.
A direct wait ends the parent registration.

When `WATCH|<token>` arrives, run `aos watch fetch <token>`. It prints your current batch and keeps the transport.
`WATCH-STALE|token=<token>` means the batch changed. Use the token on the `WATCH-WAKE` line that follows.
`WAIT|empty` means nothing waits. Then reconcile and ack as in steps 3 and 4 above.

## Forward a child's token

`FORWARD|seat=<child>|token=<token>` means the child has not taken its work.
Send `WATCH|<token>` unchanged to that child through its recorded private route.
Never acknowledge or fetch a child's token. Only the child can.

An enabled parent gets forwards in its own wait. A parent that is not enabled arms a forward-only wait
with `OP|background` and its binding exported. It needs no subscription:

```sh
.aos-pr-skills/aos watch wait --forward
```

`WATCH-FORWARD|seat=<you>|forwards=<n>|more=<0|1>` heads its output. It has no token. Never ack it.
Forward each line, then arm it again. `WAIT|fallback|reason=no-subscribed-child` means no child needs it.

## Quiet periods and the switch

Quiet alerts default to off. The operator or the supervising seat can change them:
`aos watch quiet on --minutes <5-1440>`, `aos watch quiet off` or `aos watch quiet status`.
Stall detection and delivery recovery continue with quiet alerts off.
Only real task changes count as progress: a changed head, a verdict, a decision change, a done effect,
a completed child or a lane acknowledgment. Receipts, acks and alerts never count.
A seat that is paused, blocked, waiting on others or recorded as waiting does not stall.

`aos watch switch` needs no seat. It prints `SWITCH|ok`, `SWITCH|paused`, `SWITCH|off`,
`SWITCH|alert|<what>` once per outage, or `SWITCH|outage|<what>`. Only enabled seats can make work overdue. On an alert, follow your
existing switch recovery. Exit 2 is a failed check, never proof that no collector runs.
`delivery` means enabled work passed every supervisor's grace. Use the existing supervisor monitor and manual hint.
