# Seats, assignments and takeover

[Architecture](README.md) · Proposed · M2, external markers in M3

## First call · M2

Every managed session has a seat. No enrollment. Resolve identity before
dispatch. Ignore `AOS_*` variables for identity. Harness thread (for example `T3CODE_THREAD_ID`) and native
session IDs are dedupe hints. Check the instance even when both match.

1. Detect delegation first. Use `CLAUDE_CODE_CHILD_SESSION=1`, hook `agent_id`
   and T3 `relationshipToParent` where available. A child with its own session
   runs `aos seat start reviewer --return-to @owner-417`. Keep its route separate.
   If later calls lack a child marker, look up the same instance's child
   binding after checking for a current exact match. If the parent retired,
   an unmarked call can still use the live child binding.
   Reviewers and security reviewers need separate sessions for independent evidence.
   For other roles, a shared-session child uses `--delegated` for protocol only. It gets no
   independent seat, claim, wait or takeover of its parent.
2. Identify the harness instance by machine ID, boot ID, harness PID, PID start
   ticks, native session ID and harness thread ID when present. Distinguish PID namespaces where
   visible. Read `CLAUDE_PID` and `CLAUDE_CODE_SESSION_ID` on Claude Code.
   Verify ancestry and liveness before trusting inherited values. On Linux use
   `/proc/sys/kernel/random/boot_id` and field 22 of `/proc/<pid>/stat`.
   See the [v0.8.5 reference](migration.md).
3. Without a live harness ancestor use the persistent shell ancestor and start
   time on this boot. Repeated operator or CI calls in that shell reuse its
   seat. Never key on the short-lived CLI process. An existing background wait
   keeps its original tokens even if orphaned.
4. Look for a competing primary instance on the project and harness thread
   before allocating a seat, even for unbound work. Serialize first creation.
   Concurrent calls from one instance get one unbound `@seat-417`. Its
   initial binding is part of that row. Compaction with the same instance
   preserves the execution.
   Only writes and waits bind on first use. Reads, dry runs and inbox presentation never create a seat.

## Wake status in the roster

`aos seat list` shows `wake uncertain` while a wake is pending or its result
is unknown. Inspect the thread before sending anything else. The roster
omits the send hint until the [wake hold](inbox.md#thread-wakes) clears.
Transport warnings appear below the roster. Run `aos t3 status` for details.

## Resume across turns

A seat belongs to a session. T3 can resume a session with a new process
after the earlier one exits. Some harnesses keep a process running between
turns or share an app server. AOS sees no process exit in that case.
Match a primary seat by T3 thread when present, otherwise by native session.
Child routes also include the native session ID and agent ID. This separates
reviewers that inherit the same T3 thread. Only one seat owns each wake
destination. A native agent or a child inheriting another seat's thread
uses process evidence. A delegated T3 child with its own thread keeps it.
Without either session identifier the route is specific to the process.

For a new instance on that route, compare the previous execution with the
local machine ID, boot ID, PID namespace, PID and process start ticks.
A different boot on the same machine, a missing process in the same visible
namespace or a reused PID proves the old process is gone. Record
`seat.resumed` and advance the execution generation without a duplicate
notice. Preserve the alias, role, parent, assignments, follows and open
mail. Only a matching nonempty native session ID preserves presentation
state. A different or unknown native session sees outstanding items and
news again. Fence the old wait and tokens. Keep unresolved attempts for
inspection.

If the seat is active and its old process is live, treat the new instance as a duplicate. Do the
same when liveness is uncertain, including a different machine, inaccessible
`/proc` evidence or another PID namespace. Never retire on age alone.
Explicit takeover still works independently of process evidence. A caller
with a different seat leaves that seat and its work intact. Future calls on
the caller's route use the target. Keep execution history so stale tokens
cannot reclaim it.

## Starting and retiring a role

Only `seat start` creates a role alias. Keep the number, ID, attribution and
inbox across the upgrade to `@owner-417`. Never recycle numbers. Start prints
identity, the role protocol shipped with the installed AOS and the inbox.
Record the assignment ID or explicit empty value for independent work.
Repeat the same start safely. End with this line.

```text
after compaction or restart run `aos seat start <role>` again
```

`seat protocol` prints the installed guidance. `seat list` shows alias, role,
scope, session or thread, reachability and last seen. Reports and supervisor
waits use the same evidence. Supervisor pages omit working and listening
seats and automatically retired seats with no pending mail.

A live wait means `listening`. A pending question means `waiting` and needs
an operator answer. An archived or missing thread calls for reassignment.
Without a question, a `waiting` status, a pending background task or a
blocked thread wait means `paused`. Otherwise
an active run or recent seat activity means `working`. A settled idle thread
is `dormant`. A completed thread with no run that stays unsettled is `paused`,
including pinned threads and those with automatic settlement disabled.
Paused threads get no automatic wake, retirement or `STRANDED` alert. Without a thread
observation, a proven process exit after grace means `dormant`. Inconclusive
evidence is `unknown`.

A seat with a thread can retire automatically only on positive settlement
evidence. A failed lookup leaves the seat in place even if its process exited.
For a seat without a thread, foreground and wait duties check a bounded batch
after listener grace and require proof of process exit. Both paths and
retention check for claimed assignments, open obligations, subscriptions,
unresolved attempts, pending deliveries, live waits and unretired children.
Any of these keeps the seat. A settled seat that still holds work triggers
a `STRANDED` notice. Only the seat's direct parent gets its thread recovery hint in
alerts. Other supervisors get `reassign its work`. The roster still shows role seats' threads.

Automatic retirement records `seat.auto_retired`, drops active board and lane
memberships and shows `auto-retired` in reports. The next turn on that
route can resume the same seat, even in the same harness process. AOS restores its previous memberships and
shows current board and lane controls. A child without its own membership
stays outside the board. Parent alerts, verdicts for a parent or PR creator,
direct messages and replies still reach an auto-retired inbox. The receipt
identifies auto-retired recipients. Overdue mail still alerts the supervisor.

Explicit retirement ends the role. It keeps historical identity and open
mail, invalidates the wait and records `seat.retired`. A supervisor can
make automatic retirement final with `seat retire @alias`.
Self-retirement returns `CONFLICT` while the seat holds claimed assignments.
Complete or release each listed ID first. A delegated child shares the parent’s seat.
Run `seat retire @alias` to retire a stopped child without switching seats.
Stop its live wait first. Retirement records the last retired generation.
A new process on that route gets `FENCED` on ordinary calls. The retired
instance gets `FENCED` with the alias on reads, writes and takeover,
even after another instance recovers the alias. Remote retirement also names
the retiring seat and the assignment IDs released for reassignment. `aos config` needs no seat and remains available.
Only an explicit `seat start ROLE` resumes managed work. After takeover
and retirement, the hint names the earlier active seat and role to resume.

## Assignment lifecycle · M2

```mermaid
sequenceDiagram
    participant S as Supervisor
    participant D as Project state
    participant A as Launched session
    S->>D: aos board assign pr:214 --role owner
    D-->>S: a81 pending
    S->>A: Launch with --assignment a81 and brief
    A->>D: First managed call
    D-->>A: Unbound @seat-417
    A->>D: aos seat start owner --assignment a81
    D->>D: Claim, upgrade alias and record creator notice
    D-->>A: @owner-417, protocol and inbox
    D-->>S: a81 claimed by @owner-417 on next wake
```

Store board, optional lane, role, creator, brief, timestamps and claimant.
Use one or more PR or issue references in `assignment_scopes`, or one lane.
Several assignments can share a topic. Completing an assignment leaves
the PR or issue unchanged.

| Action | Change |
|---|---|
| Assign | Create `pending`. The launcher passes the ID. It never chooses an alias. |
| Start with a pending ID | Set `claimed`, role and creator notice atomically. Skip the notice when the creator is the claimant's `--return-to` parent. If this is the first call, create the seat too. |
| Repeat | The same claimant resuming the same start gets its existing identity. Another claimant gets an error and stays unbound. |
| Reassign with `board assign … --from …` | Move one assignment. Record old and new seat, route future work and transfer applicable obligations with original age and predecessor. |
| Release | Return to `pending` and record `assignment.released`. |
| Confirm a merge or observe closure | Set `pending` or `claimed` work to `done` when all its topics have merged or closed after assignment creation. |
| Observe a reopened PR or issue | Restore automatically completed work to its claimant. Use `pending` if there was no claimant or the claimant explicitly retired. |
| Complete with `board complete ID` | Set `done`. A new claim reports that this ID is done. Retirement by alias releases only unfinished claims. Preserve the scope and transition history needed for reporting. |

AOS completes work for every role, including reviewers. A confirmed
`pr merge` or a poll showing a merged or closed PR ends PR work.
A linked issue needs its own closed result from the merge receipt or a poll.
A reader's claimed reviewer or security-reviewer assignment ends earlier, at its
confirmed approval on that PR (`data.reason` `approved`). A change request keeps it claimed.
Open topics and missing closure times keep shared assignments active.
Compare creation time strictly with the local confirmation time or GitHub's
`merged_at` or `closed_at`. A late first poll leaves later work alone.

Automatic completion records `assignment.done` with `data.reason` set to
`endpoint` and the triggering topic. The event's `cause` is the ID of the
`attempt.confirmed` or `source.observed` event. Merge events also carry the
operation ID. Completion sends no notice and wakes no seat. Existing follows
and merge notices still apply. Idle retirement uses the usual checks.

If any scoped issue or unmerged PR reopens, restore the assignment and
record `assignment.claimed` or `assignment.pending` with reason `reopened`.
An auto-retired seat keeps its claim and receives new mail.
`board complete ID` makes completion final, even after automatic completion.
Repeating it adds no second completion event. Use it for lane work or
work that ends before closure.

An unknown ID points to the board report and a start without an assignment.
The creator sees a claim notice on the next wake or inbox view. The notice
requires no ack and cannot wake a waiter by itself. The report retains the claim.
Self-claims return a receipt and appear in the report without waking the claimant. A takeover
keeps the assignment, original start, alias and unexpired mail. A successor
can rebuild context from GitHub issues, PRs and repo files.

## Duplicate sessions · M2 · Best effort

Exactly one execution is current per seat. Give a distinguishable competitor
its own execution ID. If the previous process is live or its exit cannot
be proved, the new primary instance takes over the current seat. Notify
the supervisor once through a local system message in that commit. A known
old instance cannot take it back implicitly. Without a supervisor show a
routing gap. A parentless seat tells the user which session must take over.
Present the gap once on the current execution's inbox or start. Inspection
leaves it intact. Shared delegates and independent children never replace the parent.

`aos seat takeover @owner-417` makes the caller current in one transaction.
No proof, role, prior permission or live-process check can veto takeover.
The command always succeeds for an existing seat with writable state, even
for a previously fenced caller. A repeated call by the current execution
returns its binding. Replacement advances the generation and records
`seat.taken_over`. Use a fresh incarnation for a returning instance so old
tokens never work again.

```mermaid
sequenceDiagram
    participant X as Old execution X
    participant D as State
    participant Y as Instance Y
    participant S as Supervisor
    participant G as Forge
    X->>D: Wait w7 and started attempt 1 on seat 417
    X->>G: One request may be in flight
    Y->>D: Same primary thread, X still live
    D-->>S: Ordinary duplicate notice
    Note over X,D: X is fenced on replacement
    Y->>D: aos seat takeover @owner-417 (idempotent)
    D->>D: Bind Y, advance generation, fence X and w7
    D->>D: Revoke old claims, retain started attempts for inspection
    D->>D: Save event and commit once
    D-->>Y: Same assignment and open inbox
    D-->>X: Hint or next counter poll returns FENCED
    G-->>X: Late response
    X->>D: Append evidence only
    Y->>G: Inspect attempt 1 without resending
    X->>D: Delayed ack with old generation
    D-->>X: FENCED
```

Recheck available instance evidence on every call and wake. Compare execution
and generation on every coordination write. Only the current execution can
claim, reply, ack or wait for that seat. A known noncurrent caller gets the
takeover instruction immediately. A delayed call never implicitly reclaims
the seat. Signal the old waiter and supervisor after commit. Invalidate the old
wait and that execution’s dispatch claims in the takeover commit. A project
sync helper keeps its own lease and the original message attribution.
Release a pre-dispatch reservation. A started attempt remains [inspection
only](sync.md). Preserve assignment claims owned by the seat.

Return `FENCED — send a handoff note to your parent with any session-only state, then stop.`
Use the harness for the handoff. If the wrong instance was fenced, recover
with the same takeover command. Ordinary independent work can continue with
a warning. AOS cannot kill the other process or stop native commands.

## External identity · M3

One identity library resolves attribution. Local display is `@owner-415`.
The canonical external form is `owner-415/machine-a`. Escape visible mentions
even in copied text. Every marker and board record includes the project,
seat and machine. This is attribution, never an access check.

```html
<!-- aos {"seat_id":"s417","seat_alias":"seat-417","machine_id":"m-63f1","machine_name":"machine-a","project_id":"p7","message":"m91","sync_id":"sync92ab"} -->
```

Resolve stable machine ID, then project and frozen seat identity. A later
role upgrade or machine rename cannot invalidate a genuine echo. Never guess
from the display string. A different machine's marker imports as ordinary
remote mail from that alias. See [echo matching](sync.md) and the
[known limitation](known-issues.md).
