# Active board

Contents: Find it · The body · Comments · Labels · The merge turn ·
Rotation · Finding the director. Scripts are in `scripts/`.

The board is the director's channel to the lanes: one open issue labeled
`active-board`, a new one each day. A closed board's last comment is that
day's report.

**Find it** with `scripts/board.py show` (pointer `<state>/active-board` in
the primary checkout, else the open `active-board` issue). It prints:

```
BOARD|<n>|opened=<date>|rotate=due|no|director=<seat ID>|thread=<t3 thread id>|heartbeat_m=<m>|live=yes|no
```

`BOARD|none`: no board. `live=yes`: a director claim stands and its
heartbeat (body line 1) is ≤30 minutes old. `board.py watch` beats for the
director while it touched the board in the last hour.

**The body** is the director's: heartbeat line, then the authority line, then Plan (`board.py plan`,
`board.py heartbeat`). Others only read it.

**Comments** are tagged acts (`aos-tag.sh <board> <action>`):

| action | posted by | fields | means |
| :--- | :--- | :--- | :--- |
| `director-claim` | director | — | newest claim stands; an older claimant stands down. resolve the seat privately for T3 (#168) |
| `register` | coordinator | `lane` | runs the lane; newest per lane stands. resolve the seat privately for T3 (#168) |
| `directive` | director | `lane` (`all` = every lane) | start, drop, hold or merge, and why. Say what moved, not what remains |
| `lane-report` | coordinator | `lane` | what changed. Last line: `followups: #n, #m` or `followups: none` |
| `design-done` | designer | — | the issue, and the spec PR or decision comment id |
| `stand-down` | any seat | `lane` (optional) | nulls the same agent's claim or lane registration. The director's lane stand-down clears that lane's seat, whoever holds it |

`board.py sweep` (director) and `board.py inbox --lane <x>` (coordinator)
print acts newer than the seat's last `board.py ack`, ending `MARK|<id>`. Ack
that id as the tick's last step. The watch never acks. Both start with
`TIME|<UTC time>`: the tick's time (#103).

An imported lane with queued orders from before the cutover gets up to ten `RECONCILE` rows per read and a `REVIEW-MARK`
instead of executable orders and a queue. Preserve the cursor until the director confirms each disposition.
Carry unresolved work forward explicitly. Ack the review mark only then and read again.

**Labels:**

| label | written by | means |
| :--- | :--- | :--- |
| `ready` | director only | scheduled: the lane may start it |
| `lane:<x>` | director on issues and on PRs it hands to a lane; the PR owner on PRs it opens | which lane owns it |
| `active-board` | director | the open board: one issue each day |
| `design-wanted` | triage adds it; the director removes it when it accepts a design | needs a design before anyone builds it |
| `held` | director only | do not start or merge until the board says so. `pr-sweep.sh` shows a held READY PR as `HELD` |
| `off-board` | the director, for the owner (`board.py offboard <n>`) | the sweep skips it until the label is removed |

**The merge turn.** The fleet has one queue across lanes and direct work (#237).
Run `board.py landing show` to inspect it. Each PR owner submits a reviewed head.
Only the responsible root claims the offer and launches a merger
(`references/scheduling.md`, "Landing supervisor"). A lane never takes or releases
a turn. Only the active merger renews its grant. No lease expiry proves shutdown.

**Main is red.** The director sets `board.py main-red set --note <why> [--issue <n>]`.
Check with `board.py main-red show`. Only the confirmed fix may enter with
`--main-red-fix`. Recheck the mark before branch updates and final merge. On green
the director runs `board.py main-red clear` and rechecks eligibility. A missing
director or a silent board never proves the gate is green.

For two independent causes (#63) name the other failing test in the merger's
brief. Use `--gate <cmd> --known-red '<test file>::<test name>::<failure text>'`
only with a complete test name and at least ten characters of failure text from
main. Require evidence for every gate part. Never exempt a failure the PR could
have caused or a gate that did not run.

An issue is taken when an open PR body links it (`references/tags.md`, "Issue claims").

**Rotation.** On `rotate=due` the director runs `board.py open` (new board,
Plan carried, report posted, old closed). `inbox` prints
`ROTATED|<old>|<new>`; the coordinator registers again (the roster falls back
to the old board's registrations until then).

## Finding the director

Use `aos_scheduler.py admit status` and the assignment's private route.
For a work request follow `references/scheduling.md`, "Admit a request".
A board heartbeat is a signal only. Direct work may have no board. Never infer
authority or start a director from a missing or stale board. Only an explicit
operator request starts, resumes or replaces the director. Use `board.py title director`
for an explicitly authorized new thread.
