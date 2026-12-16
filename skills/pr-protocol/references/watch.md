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
- `WATCH-STOPPED|fenced` or `WATCH-EXIT|binding` ends the run. Start it again only from a current binding.
- To stop it, run `aos watch stop` as the same binding. Stop it before you stand down.

`aos watch status` needs no seat and writes nothing. It shows the mode, generation, heartbeat age,
source reads, the oldest outstanding reason, gaps and quiet settings. Exit 2 means degraded storage.
Then use the existing waits and tell the owner.

## Enable a seat

Only the primary operator enables or disables a seat. Run it in the primary checkout without seat exports:

```sh
.aos-pr-skills/aos watch enable --seat '<seat>' --execution '<execution>' --operator --pilot
.aos-pr-skills/aos watch disable --seat '<seat>' --execution '<execution>' --operator
```

Use `--pilot` for one receiver at a time. Use `--parity` only after the owner accepts offline parity.
A standalone root without an independent wake keeps the manual path. A new execution starts on the existing wait.

## Wait on an enabled seat

1. Arm `aos watch wait` with `OP|background` and your binding exported.
2. Exit 1 or 2: use your existing wait for this wake. Do not loop on the watch.
3. `WATCH-WAKE|token=<token>`: read each `REASON|` line. It holds IDs and codes only.
   Check the effect journal and the source before you act. A wake can repeat.
4. After you reconcile every reason, run `aos watch ack <token>`.
   An ack never acknowledges an inbox message, closes a decision or consumes an offer.
5. `WAIT|idle`: arm the wait again.

Without background support, run `aos watch wait --via-parent` once, then end your turn.

## Forward a child's token

`FORWARD|seat=<child>|token=<token>` means the child has not taken its work.
Send `WATCH|<token>` unchanged to that child through its recorded private route.
Never acknowledge a child's token. Only the child can.

## Quiet periods and the switch

Quiet alerts default to off. The operator or the supervising seat can change them:
`aos watch quiet on --minutes <5-1440>`, `aos watch quiet off` or `aos watch quiet status`.
Stall detection and delivery recovery continue with quiet alerts off.

`aos watch switch` needs no seat. It prints `SWITCH|ok`, `SWITCH|paused`, `SWITCH|off`,
`SWITCH|alert|<what>` once per outage, or `SWITCH|outage|<what>`. On an alert, follow your
existing switch recovery. Exit 2 is a failed check, never proof that no collector runs.
