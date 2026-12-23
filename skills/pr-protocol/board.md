# Supervise a board

Follow the [shared rules](protocol.md). The board records plans, decisions and controls.
It grants no permission. A single owner needs no board.

## Look

- Board reports show seats involved in that board and its uncertain operations. Use `aos seat list` for the
  whole project.
- Board reports and `aos seat list` count settled work and quiet retired seats. Each count names the command that lists them.
- `aos report <address>` is read-only. Use `board:main`, `lane:<x>`, `pr:<n>`, `issue:<n>` or `@<alias>`.
- `aos seat list` shows each seat's role, scope, session, wait state and last activity.
- `aos inbox --seat @<alias>` shows that seat's inbox without changing it.
- `aos issue list` lists open issues from the board’s repository. The list can be incomplete.
  Use `--board <name>` to select another board.
- `aos issue triage <n> --label <label>` sets labels on GitHub.
- "Open work, no waiter" means a seat has open items and no live wait. Contact or replace it.
- "Open, no owner" marks an open PR or issue whose owner completed its assignment. Assign it again if work remains.
- A `parked` seat waits for work that another active owner holds. It needs no action.
- A busy seat is working. A deaf seat has open work and no listener. A source outage makes data stale.
- A stuck sync item stays in the report until it is resolved. Check the report and the GitHub object first.
  Then close it with `aos --operator inbox resolve <sync id>`. Nothing is resent.

## Directives

A directive has a pinned ID such as `d14@3`. The inbox lists active controls under `CONTROL`.
Only an `OPEN` directive needs an ack.

Pause, drain, resume, hold, defer and priority send urgent notices to supervisors and members with work in scope.
Work includes a current claim, a follow or an open obligation on a matching topic.
Other members see active controls at the next inbox view or seat start without a wake.
Resume removes the control from that view.

Plans and decisions reach active members, including listeners who have finished their assignments.
A finished member with no live wait and a dormant or gone session is skipped unless it supervises
the scope, has current work there or asked the question. Operators receive a decision answering
their own question. Other decisions and plans require no operator acknowledgement.
A pause stays active until resumed.

- The `<code>` is short and public: letters, digits, `.`, `_` and `-`. Put the reason in `--private "<text>"`.
  A configured public destination shows the verb, target, code and seat and machine aliases. Private notes stay local.
- `--due <duration>` sets when the ack is due. The default is one day.
- `--revise <id>` changes an existing directive. `--board <name>` selects another board.

| Command | Use |
|---|---|
| `aos board init [<name>]` | Create a board once. |
| `aos board plan <code> [--lane <lane>]` | Publish the plan. |
| `aos board priority <address> <code>` | Set the order of one PR or issue. |
| `aos board defer <address> <code> --until <condition>` | Defer work until `changed`, `approved`, `green`, `merged` or `closed`. |
| `aos board decide <code> --answers <id>` | Record a binding decision and close the question. |
| `aos board hold <address> <code>` | Flag named work. Automation defers. A manual action gets advice. |
| `aos board pause [<scope>] <code>` | Stop assigned starts, claims, PR and issue changes for seats bound to the scope. Messages, reports, waits and plain `seat start` continue. |
| `aos board drain [<scope>] <code>` | Ask seats in the scope to finish current work and take no new work. |
| `aos board resume <id>` | Lift a hold, pause, drain, deferral or priority with a pinned id such as `d14@3`. `aos board resume <scope>` lifts the only pause or drain there. |

- Answer a question that binds nobody with `aos inbox reply <id> "<answer>"`.
- Assign work as in [Start a participant](protocol.md#start-a-participant). One owner per PR or issue.
- A scope is `board:main` or `lane:<x>`. The default is the board. A lane control leaves other lanes alone.
  Other boards and unbound seats continue.
- Lifting a deferral ends its follow. Independent follows on the same topic continue.
- A deferral lifts when its condition is met. For `--until green`, every check on the current head must pass.
  Anyone responsible for the PR can rerun the tests and publish a pass in the same context with `aos pr tests publish`.
- Other controls require an explicit resume. Ack never lifts a control.
- Resume a user's pause only after the user confirms. Check `aos report board:main` afterwards.

## Before removing a worktree

If the repository provides a primary checkout health check, run it in the primary checkout.
A clean Git status can hide ignored dependency links into the worktree.
Report any link count and repair advice. Report a failed check separately.
Fix the links and recheck before cleanup.

## Hand off a board

### Note location

`<AOS home>/projects/<project>/handoffs/board-<name>-<UTC stamp>.md`

- Outside every worktree. Removing a worktree never removes a note.
- Private: the AOS home is checked for private permissions. Create the directory with mode 0700.
- Not in Git. No `.gitignore` rule can leak it, because it is not in the
  repository.
- Every session on this machine that runs the same project can read it.
- AOS retention does not touch `handoffs/`. The directory is the director's.
- A successor on another machine cannot read it. Then send the completed note
  with `aos inbox send @<successor> "Handoff board:<name>" --body-file <path>`
  after the successor's seat exists. Local mail stays private.

### Rotation procedure

Before a planned rotation:

1. Answer or hand over open questions. Wait for running readers and children
   to report.
2. Save the draft without overwriting:
   ```sh
   set -o noclobber
   aos report board:<name> --handoff > "<Save to path>"
   ```
   Create the `handoffs` directory with `mkdir -m 700 -p` first. If the file
   exists, wait one second and run again. Never edit an earlier note.
3. Fill in each `Director notes` section. Keep thread links, session IDs and
   credentials out.
4. Disable your switch (see [Lifecycle](#lifecycle)).
5. Give the path to whoever starts the successor. Keep pauses in place.
6. Stop your wait and end the turn. Do not run `aos seat retire` while the
   successor needs your claims. The supervisor retires the old seat after
   the successor starts.

Successor:

1. Start with `aos seat start director`. Read the note.
2. Read live state first: `aos report board:<name>`, `aos inbox` and
   `aos seat list`. Live state wins over the note.
3. Keep every pause, drain and hold. Lift one only after the user confirms.
4. For each uncertain operation in the note or the report, run the printed
   `--inspect` command. Never repeat the write.
5. Confirm each owner in the note still holds its claim. Do not reassign a
   live seat's work.
6. Disable the predecessor's switch. Unless the board is paused or draining, create your own.
7. Start a new note only at your own rotation. Never overwrite the old one.

### Rotation during a pause

The draft lists the pause. The successor reads it under Controls and in live
state. The procedure keeps it. The switch is not created while the board is
paused (see [Lifecycle](#lifecycle)).

---

## Director switch

### What it is

One recurring harness task per supervised board, bound to the current
director's thread. Default every 50 minutes. Its prompt does a
cheap check without loading a skill. It loads `pr-director` only when it
finds work.

Name: `Director switch · board:<name> · @<alias>`. The name is the task title
on T3 and the first line of the prompt on Claude Code. The director finds
its switch by this name.

### Per-harness calls

| Harness | Create | List | Disable / delete |
|---|---|---|---|
| T3 (any provider in T3) | `schedule_task` with `title`, `prompt`, `schedule: {type: "interval", everyMs: 3000000}`, `bindToCurrentThread: true`, `sendMode: "queue"` | `list_scheduled_tasks` | `schedule_task` with `scheduledTaskId` and `enabled: false` (pause), or `delete_scheduled_task` with `scheduledTaskId` |
| Claude Code (interactive) | `CronCreate` with `cron: "17 * * * *"` (hourly, off `:00` and `:30`), `prompt`, `recurring: true`, `durable: false` | `CronList` | `CronDelete` with `id` |
| Codex CLI, Claude Code `-p`, other | No agent scheduling tool. Use the [fallback](#fallback). | — | — |

Notes:

- **Cron cannot say "every 50 minutes".** `*/50` fires at :00 and :50.
  A skip rule would need state. So the Claude Code default is **60 minutes**
  at a fixed minute that is not 0 or 30, such as `"17 * * * *"`. Claude Code
  also delays a recurring job by up to half its period (at most 30 minutes).
  The check does not depend on exact timing.
- Claude Code jobs are session-only with `durable: false`. They end with the
  session and expire after 30 days. That fits: a switch belongs to one
  director session. A resumed session reconciles (see below).
- Claude Code fires a job only while the REPL is idle. A director that ends
  its turn with a background wait is idle, so the job runs.
- T3 `sendMode: "queue"` waits for a busy turn. The director never holds one
  long foreground turn, so `auto` is not needed.
- A Codex agent that runs inside T3 uses the T3 tools. The table is about
  the harness, not the model.

### The prompt

`<aos>` is the launcher path from `protocol.md`. `<name>` and `<alias>` are
filled in at creation.

```text
Director switch · board:<name> · @<alias>
Do not load a skill first. Run from the primary checkout:
date -u +%FT%TZ && <aos> report board:<name> && <aos> report @<alias>
Then decide:
- The report fails: reply with one line naming the error and stop.
- A board pause or drain covers board:<name>, or the inbox shows a question
  for the operator that is not answered: reply "paused" or "waiting for the
  operator" in one line and stop.
- @<alias> is retired or not a director: reply in one line and stop. Do not
  start a seat.
- @<alias> is listening or busy, no seat on the board shows "open work, no
  waiter", "stalled", "gone" or STRANDED, and every lane with open
  assignments has a listening or busy seat: reply "healthy" in one line and
  stop.
- Otherwise load the pr-director skill and follow "Director switch" in
  aos read pr:board.md
```

The first `date` line marks the run start. Activity after it is the switch's
own. The check judges other seats by `last seen` before that time.

### Check procedure

Run only when the cheap check sent you here.

1. **Ownership.** Run `aos seat start director`. If it fails with `FENCED`
   or names another session, stop and report. Never run `aos seat takeover`
   from a switch run.
2. **Controls.** Respect every pause, drain and hold on the board. Do not
   lift one. Do not use `--override`.
3. **Your listener.** If you have open work and no live wait, start one:
   `aos inbox --wait` in the background. This is the only repair the switch
   makes on its own.
4. **Other seats.** For a seat with "open work, no waiter", "stalled", "gone"
   or STRANDED, follow "Look" in this file: contact it or reassign its
   work. A busy or listening seat needs nothing, however long its wait.
   Activity after the run start is the switch's own. It proves nothing about
   the seat.
5. **Inactive lanes.** A lane with open assignments and no busy or listening
   seat: contact its coordinator, or report it.
6. **Unfinished work.** Never restart completed work. Never repeat an
   uncertain operation. Run its `--inspect` command.
7. **Report.** One short message to the requester only if you changed
   something or found a fault you cannot fix. Otherwise end the turn with
   your wait live.

### Lifecycle

| Event | Action |
|---|---|
| Board setup by a new director | List tasks. Disable any `Director switch · board:<name>` bound to your thread with another alias. Create one if none has your alias. |
| Resume after compaction or restart | Same reconcile. Exactly one enabled switch with your alias. Delete extra copies. |
| Handoff (rotation) | Predecessor disables its switch before handing over. Successor creates its own and disables any predecessor switch it can list. |
| Replacement (predecessor gone, not handed over) | Successor disables the predecessor's switch if it can list it. On Claude Code, the predecessor's session-only job ended with its session. |
| Board pause or drain of the whole board | Disable. Re-enable after the user confirms a resume. |
| Completion (final result sent) | Delete. |
| User stop | Delete as part of the stop. |

Rules:

- **Never a second switch** for the same board on the same thread. Before
  `schedule_task` or `CronCreate`, list first.
- **Never touch a switch whose alias belongs to a live seat** that is not
  yours. Report it to the user instead. A live director elsewhere means a
  duplicate director. That is a user decision.
- A switch with your alias on a thread that is not yours (T3 rows show the
  bound thread) is a leftover of an older session of your seat. Disable it.

### Fallback

When the harness has no scheduling tool:

- Say so once in the plan or the first report: `No director switch: <harness>
  has no scheduler`.
- Rely on AOS supervision: `STRANDED` and "open work, no waiter" notices
  reach the parent or the user.
- The user can add an OS timer outside AOS, for example cron running
  `codex queue --thread <session name> --message "<switch prompt>" --resume`.
  That is the user's choice. The director never creates it.
