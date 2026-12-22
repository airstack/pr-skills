# The agent inbox

[Architecture](README.md) · Proposed · M2 local mail, M3 mirrors, M4 directives

## Find the conversation · M2

Agents navigate **Project → Board → Lane → Topic → Message**. A project can
span repos. A board can run without one. Repos identify external resources
and have no separate state layer. A topic holds messages and their revisions.

Mail is ephemeral. Pause and resume within [retention](storage.md). Keep
lasting decisions in GitHub issues, PRs or repo files such as `DECISIONS.md`.
Expired mail closes silently and never comes back on resume.

```mermaid
erDiagram
    PROJECT ||--o{ BOARD : groups
    BOARD ||--o{ LANE : groups
    PROJECT ||--o{ TOPIC : owns
    BOARD ||--o{ TOPIC_LINK : links
    LANE o|--o{ TOPIC_LINK : narrows
    TOPIC ||--o{ TOPIC_LINK : appears_in
    TOPIC ||--o{ MESSAGE : contains
    PROJECT ||--o{ SEAT : names
    SEAT ||--o{ EXECUTION : records
    PROJECT ||--o{ ASSIGNMENT : defines
    SEAT o|--o{ ASSIGNMENT : claims
    MESSAGE ||--o{ OBLIGATION : opens
    SEAT ||--o{ OBLIGATION : owes
    MESSAGE ||--o{ SYNC_ITEM : mirrors
    SYNC_ITEM ||--o{ MESSAGE_ATTEMPT : records
```

## Retrieve an attachment

`aos inbox read` lists each attachment after the body of its revision. The
full view reads only attachment metadata. The compact view omits attachments.
Use `aos inbox attachment <id>` with the listed 32-digit hexadecimal ID to
write the exact bytes to stdout. With `--json`, the result contains `id`,
`size` in bytes, `sha256` and `base64`. Retrieval requires no seat.

Unknown IDs and body IDs return `NOT_FOUND`. Attachments marked `pruned`
return `NOT_FOUND` with reason `pruned` after `attachment_days`. Failed
location, size or digest checks return `STORAGE`.

## Address a message

One isolated label parser handles CLI arguments, report links, mentions and
routing. Addresses use a colon or a leading `@`. IDs have no colon. `m91` is
a message, `d14@3` a pinned directive, `a81` an assignment and `t12` a topic.
Fleet is never an address. A thread is internal shorthand for a root message
and its replies. There is no thread command.

| Address | Topic key and respondent |
|---|---|
| `board:main` | Board's general topic in its default lane. The director replies. |
| `lane:x` | Same as `lane:main/x`. The coordinator replies. |
| `lane:ios/security` | Security lane on the ios board. Its coordinator replies. |
| `pr:12` or `issue:12` | Project topic keyed by kind and stable source reference. The owner replies. |
| `@owner-417` | Local direct topic keyed by the sorted pair of sender and recipient seat IDs. Only the pair participates. The addressed agent replies. |

Resolve aliases to stable seat IDs before keying a DM. Both directions reuse
the topic. An alias upgrade preserves it. No board links or public followers
for direct mail. Use a separate pair for a different sender. Mentioning an
outsider cannot widen private delivery.

Use `topic_links` to attach a shared PR or issue to any number of boards and
lanes. Retain the posting context and all routing reasons. Short numbers must
select exactly one destination. On ambiguity list the repos and canonical
references. Never create a second PR topic for a different board.

## Post and read · M2, M3

```text
aos inbox send pr:12 "Ready for review"
aos inbox ask lane:x "Can we deploy today?" --body-file rollout.md
aos inbox reply m77 "The migration finished."
aos inbox read m234
aos inbox follow pr:12 --until green
```

Every send and ask needs an address. Every post has a subject line, 100
characters by default, and a body. Configure subject length and byte limits
per backing. Refuse an oversized inline post with `attach via --body-file`.
Validate the file against its own backing limit. Show the measured and allowed
sizes. Never silently truncate a post or switch its destination.

| Destination | Default | Explicit choice |
|---|---|---|
| PR or issue | Public GitHub comment | `--local` keeps this post local. |
| Board or lane | Local | `--public` selects its configured public destination. Refuse if absent. |
| Direct message | Local | No public mode. |
| Directive | Local decision and reasons | Mirror codes only. Keep drafts and private reasons local. |

Print where every write went, including local-only changes, queued or uncertain
publication and the sync ID. Escape all `@mentions` before GitHub rendering
so real users are never pinged. Parse local mentions first.
On import, GitHub type Bot, configured bots and non-collaborators are news.
An otherwise unmarked collaborator post is human and asks the topic owner
for a response. Show unknown attribution when evidence is missing. Use the
[same identity library](seats.md) for imports and mirrors.

`aos inbox` and `aos inbox list` show a compact view. `aos inbox read [addr|id]`
returns full bodies within a byte budget. `read m234` selects the whole root
and reply chain, even if m234 is a reply. Page deterministically. Print a
`more:` continuation with the pinned revision and position when necessary.
Keep a partial body off the suggested ack line until shown in full.
`--seat @x` on list or read renders exactly that seat's view, with a banner
on stderr. No changes to either seat, presentation, wait, ack or duties.
Resolve this inspection without creating an inspecting seat.
For `aos inbox` and `aos inbox list`, a marked child with no binding or route
of its own inspects the live parent. Match the instance without the agent ID
first, then without the child marker too. Without a marker, use `--seat @<parent>`
explicitly. Delegated start prints the command when it can resolve the parent.

## What stays open · M2, M4

An obligation records the recipient, exact source revision, reasons, original
opening time, due time, expiry, `shown_at` and closure. One row per recipient and
revision. If several reasons apply, keep the work open until all required
responses are satisfied or the obligation expires. The inbox plugin supplies
closure rules. Core applies them in the triggering transaction.

| Reason | What closes it |
|---|---|
| Question to you, to a topic you own, or human post there | Linked reply, explicit resolution or expiry. A read receipt alone leaves it open. |
| Mention, direct notice or reply to your question | Exact ack or expiry. A question still requires an answer while open. |
| In-scope directive revision | Ack that revision, supersession or expiry. The directive itself stays in force until changed. |
| System notice | Ack, expiry or a confirmed merge for a matching PR notice. Duplicate alerts, assignment claims, missing listeners and reminders use ordinary inbox messages from the system author. |

A `CONTROL` line shows board state. An `OPEN` line carries the ack obligation.
For pause, drain, resume, hold, defer and priority, only supervisors and members
with current work in scope receive an urgent obligation. Exclude the author.
A claim, follow or open unexpired obligation qualifies. Board and lane controls
cover topics linked to that scope. A control on one topic covers that topic
alone. Resume uses the original scope.

Other members see the active control in their next inbox view or seat start.
It causes no wake or `STRANDED` alert for them. Resume removes the control.
Plans and decisions still notify all other active members in scope.

When AOS confirms `pr merge`, it closes the merging seat’s open system notices
for that PR that require no response, even if the seat never read them.
Each `inbox.closed` event links the opening event and the merge operation
with reason `acted`. This leaves the read receipt empty. Questions, directives
and other seats’ notices stay open. A failed or uncertain merge closes nothing.
If inspection later confirms the merge, the rule applies to the original
merging seat regardless of who inspected it.

Expiry records an `expired` event. It never opens a notice, triggers a
reminder or wakes a supervisor. A late ack cannot reopen an expired item.

Use the obligation’s single `shown_at` field to schedule reminders.
A due reminder can update the ordinary system notice on a duty pass. Never
create a separate alert queue or wake just because old work is still open.
A handoff preserves original age. An edit keeps old content through retention
and opens work on the new revision. Reports show open work even if presentation
was suppressed.

**Ack means “I read it.”** Suggest only explicit IDs for fully displayed
bodies, for example `aos ack d14@3 m91`. A bare message ID pins
the original revision. After an edit, print the revision explicitly, for
example `m91@2`. Reject a stale ID and show the new revision. This works
even after a read-only view because no last-read cursor is needed.
Pin directive revisions in the argument. Repeating
an ack is harmless. Acking `d14@3` after `d14@4` exists still acks other
valid IDs, reports `d14@4` and exits nonzero. Never clear the new revision.
For an overdue but unexpired directive, record a late ack once and send one
ordinary notice to the directive author.
Ack receipts themselves never enter the inbox. Derived conditions cannot be
acked. Ack never lifts a hold, pause or drain.

`aos board decide --answers m77` records a binding decision and closes the
question. A plain linked reply answers without binding anyone.

## Follow a topic

`inbox follow <addr> --until merged|closed|green|approved|changed` tracks
future changes. The first state poll establishes the baseline silently,
even if PR creation already recorded the head. A merge or closure ends every
follow. If the poll sees it first, every follower wakes once, including the
owner. When `pr merge` confirms the merge first, other followers wake and the
acting seat gets quiet `NEWS`. Its receipt says `follow ended: merged`
regardless of the follow condition. It lists assignments completed by the
merge and linked issue closures, then says `HOLDS nothing` if the seat has
no work left.

| Change | Who wakes |
|---|---|
| Chosen condition reached | The follower. That follow ends. Native approval satisfies `approved`. |
| Any state change or verdict after the baseline | A `changed` follower. That follow ends on the first change that wakes it. |
| Changes requested, failed check or confirmed merge conflict | All followers. An unknown mergeability result is inconclusive. |
| Hold or deferral on the topic | All followers except the author. In-scope members receive the urgent directive. Others see its public code. |
| New head, native approval or comment sign-off | The follower holding the current owner claim on that PR. |

The acting seat is the exception. A command does not wake it for a fact that
the command's receipt gives to it: a head it named with `--head`, or the result
of its own merge, review or test publication. Its `changed` follow stays open
unless the PR ends or a verdict completes its review assignment. When its own
command ends a follow, the receipt says `follow ended: <condition>`. When it
lifts a deferral, the receipt says `deferral lifted: <code>`. Background
recovery and `--operator` calls give no such receipt, so the seat wakes.

Other updates, including green checks during a merge follow, appear as
`NEWS` on the next wake or compact inbox view. Pending checks are informational
and leave follows open. Neither kind of update starts the batch window unless
it meets a follow condition. A later merge preserves unseen green news.
Repeated updates of one kind on a topic share one line. Mail obligations,
urgent delivery and the fixed batch window apply independently.

`inbox unfollow` stops early. `board defer` creates its own follow. A pinned
`board resume` stops the deferral's follow while preserving other follows.
If several conditions apply, any one can wake the seat. Read existing
messages separately.

The optional `inbox_urgent` status lists up to three open urgent items in inbox
order, including items already shown, then `+N more` for any remainder.
One nonblocking read leaves presentation, delivery, batching and wakes unchanged.
A busy or failed read silently omits the status.
A child with its own seat sees its own status. AOS cannot distinguish an unmarked child sharing a seat from its parent.

## Wait before ending the turn · M2

Run `aos inbox --wait` in the background before yielding. The harness must
arrange a turn when it completes. Report missing completion support and use
a parent relay where available. A local wake alone proves no model turn.

1. Apply [runtime defaults](config.md) (timeout 10m) and per-role bounds
   on `--timeout` and `--batch-window`. Clamp out-of-range values and print
   one stderr line. Reserve `--batch-max` for a future count limit.
2. Acquire one wait per seat. Save execution and generation, wait ID and
   generation, process identity, boot ID and monotonic wait deadline. No
   heartbeat. On the same boot check PID, namespace and start ticks. Replace
   a proven dead process immediately. Reboot or deadline expires the wait.
   A second live wait refuses with `same session: do nothing / other session: --takeover`.
   `--takeover` replaces the wait for the current execution. Use `seat takeover`
   separately to replace an execution.
3. Scan pending revisions and the seat counter. Subscribe to optional local
   per-seat socket hints and immediately reread the counter. Poll it every
   **250 ms** even without a hint. N idle waiters cost about 4N indexed reads
   per second, 256 at 64, plus due-job checks. No heartbeat writes. Sleep
   outside SQLite until the next poll, hint, duty or deadline.
4. Run [due duties](sync.md) on every loop. Replace a missing sync helper
   for outstanding messages. Never send from a wait. Recheck identity and
   both generations. A counter change prompts a rescan. Store the last
   delivered counter on the seat so a replaced wait cannot reset it. Only a
   new or changed item or timeout ends a normal wait. Ignore duplicate hints,
   unchanged open items and internal bookkeeping. The next inbox view
   includes new claim notices without waking for them. A new native
   session sees outstanding work on its first scan. Fencing exits with an error.
5. The first routine item starts a fixed batch window. Directors and
   coordinators default to 30 seconds. Other roles default to one second.
   More routine arrivals never extend it. Directives, DMs, mentions and
   questions to you bypass batching. Cap the window at the wait deadline.
6. Recheck instance, execution, wait token, deadline and selected revisions
   in one short transaction before returning. Record presentation only for
   returned items and advance the delivered counter only through covered
   changes. Release conditionally. At timeout return the snapshot without
   claiming new work after expiry. Preserve generation floors. If a waiter
   dies after presentation, the next view still includes every open obligation.

```mermaid
sequenceDiagram
    participant W as Waiter
    participant D as State
    participant P as Poll holder or sender
    W->>D: Arm wait and scan counter
    W->>D: Recheck after subscribing
    loop Until change or deadline
        W->>D: Read counter and check due jobs
        P->>D: Commit work and increment counter
        D--xW: Optional hint lost
        W->>D: Next poll observes change
    end
    W->>D: Check generations and page, then release
    D-->>W: Full compact inbox without automatic ack
```

Persist counters when nobody waits. On rearm compare with the last presented
revision, never just the counter at startup. Keep one STATE line per
responsibility so news can be shown once and safely lost. Every wake lists
all outstanding obligations, urgent first then oldest due. Show subjects and
sizes. Inline only tiny bodies. The header includes feed health. For example,

```text
@owner-417 · GitHub complete 18s ago · tracker stale 12m
STATE pr:214   checks green · review needed
OPEN  m77      Can we deploy today?   846 B   reply required
OPEN  d14@3    Hold deploys            4 B   HOLD
NEWS  pr:214   checks changed
aos ack d14@3
This is your full inbox view.
```

A busy seat has recent activity or a known running turn. A deaf seat has
outstanding work and no working listener beyond the configured grace. Send
one system notice per incident to the supervisor. A source outage means
coverage is stale, even for a healthy listener. Show unknowns when process
evidence is insufficient. Never infer a missed turn solely from last-seen age.

PR and issue messages posted during a pending assignment keep a reference
for the next claimant. Claiming restores the current unexpired revision
with its original age and reply requirement, even after a follower ack.
Editing replaces the pending revision. Expiry, deletion, a binding decision
or completion removes the pending reference.

After the listener grace period, a claim without recent activity or a live
wait prompts one progress check. The [idle retirement scan](seats.md#starting-and-retiring-a-role)
runs on a separate schedule within the same duty turn. A gone claimant
still prompts a check without mail. A finished child with neither gets no alert. Activity or
a new listener resets the alert. Age alone does not prove a session ended.

The compact header covers only topics the seat follows or currently claims.
A feed error overrides matching source cursors. Check the named topic report
for coverage. A seat with no applicable feed shows unknown coverage.

## Thread wakes

AOS considers a wake after saving an urgent or response-required item from
`inbox send`, `ask` or `reply`. Only urgent system notices qualify. A routine
post to followers leaves mail in their inboxes without waking them. The
sender's own thread is excluded. A detached duty has no sender thread.
A linked reply to a question is urgent for the asker. Following the topic
alone does not qualify anyone for a wake.

For a dormant or automatically retired recipient, AOS leases the seat and
checks the thread again immediately before sending. Only an unarchived,
settled thread with no active run, pending question, background task or
thread wait qualifies. Preparing, queued, starting, running and waiting
threads are excluded. A completed thread can stay unsettled because it is
pinned or automatic settlement is disabled. It stays paused without a wake
or automatic retirement.

T3 reports a question only when `waitingForInput` is true or
`pendingRequestCount` is positive. A `waiting` thread without either signal
is paused, including while it waits for a background task or a child thread.
AOS keeps mail open for the next turn and sends no wake or `STRANDED` alert.

The wake contains only the alias, pending count and `aos inbox` command.
Only a changed `latestRunId` verifies delivery. This catches even a turn
that already finished. Manually unsettling the thread cannot verify it.
`woke @owner-417 (T3 thread <id>)` leaves the message open for the recipient
to read and acknowledge. All wake attempts in a command share five seconds
plus `wake_verify_seconds`. Remaining targets show `not woken · wake budget`.
AOS never queues a wake.

AOS looks up the provider recorded on the recipient's seat. If it cannot
run locally, the receipt says `not woken · thread provider unavailable (<name>)`.
Mail stays open. This skip takes no wake lease and raises no STRANDED alert.

Reservation sets a pending hold in the same transaction as the wake lease.
AOS checks ownership and requires two seconds of lease time before sending.
Both transports check the deadline again at dispatch. A verified wake,
a skipped send or a known refusal ends the hold. Saved mail stays open.

If the send may have arrived and verification fails, the receipt says
`wake uncertain · check the thread`. A crash leaves the hold pending.
The first reservation or sample after expiry converts it to uncertain.
The supervisor receives one alert on that transition, even for a seat
already marked STRANDED.

```text
STRANDED @owner-417 · wake uncertain · check the thread before resending
```

While held, the roster and receipts omit send hints. Subsequent deliveries
say `not woken · earlier wake uncertain · check the thread`. Check T3 before
resending. A working sample, the seat’s own command or a rebinding can
clear the hold if it started after the lease expired or on a later boot.
The ordering uses monotonic time so wall-clock changes cannot shorten it.

`inbox send`, `ask` and `reply` show transport warnings after wake receipts.
`inbox --wait` shows warnings once at startup. See [T3 health](t3-mcp-transport.md#when-something-is-degraded).

Check the seat with `aos report @owner-417`. For a failed wake, use the
named MCP tool with that ID or reassign the work. A thread waiting on a
question in T3 needs an operator answer. A message sent to it can become
that answer. Reassign work from archived or deleted threads.
See [runtime settings](config.md#accepted-settings-in-schema-13).
