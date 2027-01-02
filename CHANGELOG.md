# Changelog

What each release changes, newest first. [MIGRATION.md](MIGRATION.md) lists what you must do. The release page of a tag
is its section here.

## v0.10.48 — 2027-01-02

No repository change is required. The skills did not change.

- **An acknowledged `STRANDED … dormant` alert does not repeat for two hours.** An idle owner that AOS can wake caused the same
  alert after each of its turns, although its supervisor had just acknowledged it. Each alert started a turn of the
  supervisor. AOS repeats the alert at once if the seat gets a new assignment or question, its last turn failed, a wake
  failed, or the seat has a new supervisor. When the two hours end, AOS sends it again if the seat took a turn
  since the first alert and is idle with open work. (#578)

## v0.10.47 — 2027-01-02

No repository change is required. The guide text about several seats is in the new skills.

- **One command sends a message to several seats:** `aos inbox send @owner-417 @owner-421 "HOLD until 05:50"`. `ask` works the
  same way. Each seat gets its own direct message. Retired seats are skipped and named. Wakes run one after another, and a
  background job takes the seats for which the command has no time. Before, a lead started one process for each seat. 47 at
  the same time made the database busy and lost wakes. (#575)
- **A wake is sent only if the full time to verify it remains.** A late wake could end as `wake uncertain` for that reason alone.
- The `STRANDED … wake uncertain` notice says that AOS starts no automatic wakes for now.
- `aos events read --seat` accepts `@owner-417`. Before, a name gave an empty result without an error.

## v0.10.46 — 2027-01-02

No repository change is required. The skills did not change.

- **A lost wake no longer blocks a seat.** When AOS could not confirm a wake, it stopped all automatic wakes of that seat
  until the seat acted by itself. A settled seat never does that if the message was lost. Now AOS reads the thread again
  about two minutes later. If T3 shows a settled thread and no new run, AOS wakes the seat once more. Without this proof
  the hold stays. (#572)

## v0.10.45 — 2027-01-02

No repository change is required. The skills did not change.

- **Comments on a finished PR or issue leave the inbox after you saw them.** One hour after the end, only acknowledged
  comments left the inbox. Agents rarely acknowledge them, so a busy lead again had more than 170 items. Now a comment from
  before the end also leaves the inbox when the inbox showed it more than one hour ago. A comment that the inbox
  has not shown stays. (#570)

## v0.10.44 — 2027-01-02

No repository change is required. The skills did not change.

- **Background GitHub polls use less CPU.** A poll gets its login from `gh` once and reuses one HTTPS connection for
  its reads. It still uses `gh` for a proxy, a custom API host or a Unix socket,
  and for everything that it writes. (#569)
- **A poll can use partial GitHub summaries.** When GitHub reports an error for one topic in a batch, AOS can still
  use the summaries of the other topics. It checks the affected topic through REST. (#569)

## v0.10.43 — 2027-01-02

No repository change is required. The skills did not change.

- **Waits no longer start the same background job several times.** Each `aos inbox --wait` looks for due work and starts a
  worker for it. The worker took its lease only after its start, so other waits started the same job meanwhile. On a project
  with 12 waits, 8 of 10 workers found their job taken and ended at once. They used almost one processor core. A wait now
  reserves the job before it starts the worker. If the worker dies, the reservation ends after at most 15 seconds. (#566)
- **A long wait wakes other seats each time.** `aos inbox --wait` had one time budget for all its wakes. Some seconds after its
  first wake, it dropped every later one. Other processes often sent the wake instead, so this was hard to see. Each
  turn of a wait now has its own budget. (#568)

## v0.10.42 — 2027-01-02

No repository change is required. The skills did not change.

- **`aos docs list` shows which repo documents agents need.** One line names a file or heading and everything that points to
  it: an alias, a role or a line in an installed skill. Use it before you delete or rename documents.
  It does not follow links between repo documents and does not read the repo's own skills. (#563)
- **`aos docs check` is the same as a check for CI.** It shows only what is missing. Exit 1 means that a file or heading is
  missing or invalid, 2 that AOS could not read everything. It uses the settings of the checkout in which it runs, so one PR can
  rename a document and its alias. See `aos read 'aos:setup.md#documents-that-agents-need'`. (#563)
- **`aos doctor` names the missing document of a role.** It named only the setting. (#563)

## v0.10.41 — 2027-01-02

No repository change is required. The skills did not change.

- **A merge event names its train also when AOS reads the PR at once.** GitHub shows a PR as merged some seconds before it
  shows which PR brought it in. AOS asked only once, so an event could miss its `train`. If no train shows, AOS now waits until the merge is 20
  seconds old and asks once more. So AOS can report a merge with `gh` or on the GitHub page up to 20 seconds later. For the same reason, an inspection of a seat's own uncertain merge stays uncertain until then. (#561)

## v0.10.40 — 2027-01-02

No repository change is required. The skills did not change.

- **Comments on a finished PR or issue no longer wait for a reply.** Each GitHub comment without an AOS marker is a question
  for the seats that work on the topic. After the merge it stayed "reply required" for 30 days. A busy lead had more
  than 200 of them, and `aos inbox` began to fail with `BUDGET`. Now the duty ends when the PR or issue ended more than one
  hour ago. A comment that you acknowledged leaves the inbox. One that you did not acknowledge stays as information. A
  comment that somebody wrote or edited after the end is still a question. The maintenance sweep does this in steps of 32 every
  five minutes, so a long list takes some hours after the update. (#559)

## v0.10.39 — 2027-01-02

No repository change is required. The landing guide in the skills has a new section.

- **AOS records a merge that it did not make.** A merge train merges several PRs through one PR, and GitHub marks all of
  them as merged. AOS recorded only the PR of the train. Now each PR has one merge event, with its own head, the time from
  GitHub and the PR of the train. A merge with `gh` or on the GitHub page is recorded too. These events are marked as observed and
  belong to no seat. There are no events for older merges. See [Merges](docs/telemetry.md#merges). (#557)
- **The telemetry export has three new fields** for such a merge: `observed`, `merged_at` and `train`. (#557)
- **The landing guide says how to merge a train.** (#557)

## v0.10.38 — 2026-12-31

No repository change is required. The skills did not change.

- **A review by a coordinator no longer sends mail to the seat that started it.** AOS sends the verdict of a review to
  the seat that started the reviewer. It did the same when a coordinator reviewed a PR itself, so each of these verdicts
  ended the wait of the director. The verdict of a lane or board seat now goes only to the owner of the PR, to the seat
  that created it and to seats that follow it. Reviewers work as before. To hear about the next change or verdict of one
  PR, use `aos inbox follow pr:N --until changed`. (#554)
- **A verdict notice names the reviewer.** Two reviewers of one head gave two notices with the same text. The notice now
  ends with `by @reviewer-12`. A review that somebody wrote on GitHub without AOS has no such name. (#554)

## v0.10.37 — 2026-12-30

No repository change is required. The skills did not change. A hub without other machines needs no change and works as before.

- **One fleet on several machines.** Agents on a second machine can use the boards, seats and mail of your main machine over
  Tailscale. `aos serve` runs on the main machine and `aos link` on the other one. The main machine keeps the only database.
  During an outage, messages wait in a queue on the second machine, and no seat loses its work.
  See [Several machines](docs/multi-machine.md).
- **T3 as a second carrier.** If AOS cannot reach the other machine for 30 seconds and the machines are linked in T3 Code, T3 carries
  one copy of each new direct message. It never writes into a thread that waits for input.
- **Going back.** With another machine allowed, or with the new service enabled, `aos setup update` refuses a release
  before v0.10.37 and names the command to run first.

## v0.10.36 — 2026-12-30

No repository change is required. The skills did not change.

- **GitHub polling costs much less CPU.** Each page of a PR or issue started its own process, and a full read of a PR has
  at least four pages. A busy project started up to 11 processes each second. One process now reads the pages of a
  source one after the other. (#552)
- **AOS reads finished topics less often when they only have open mail.** An unanswered question kept a merged PR or a
  closed issue on the one-minute schedule. AOS now reads such a topic every 15 minutes. A reply that somebody writes on
  GitHub there can arrive that much later. Mail between seats is as fast as before. A follow, an open assignment or an
  active directive puts the topic back on the normal schedule. `aos report` for the topic still asks for one read. (#552)

## v0.10.35 — 2026-12-30

No repository change is required. The skills did not change.

- **An idle wait costs much less.** Each `aos inbox --wait` looked for due work in all feeds, threads and seats four times
  each second, and read the history of finished topics each time. In a project with 1,500 retired seats that took more
  than 10 % of a CPU for each wait. All waits of a project now share one look every five seconds, and one look reads less.
  Mail arrives as fast as before. Other due work, such as a GitHub read, can start up to five seconds later. A wait that
  already runs keeps the old cost until it restarts. (#546)

## v0.10.34 — 2026-12-30

No repository change is required. The skills did not change.

- **The database log shrinks on a busy project.** AOS tried to shrink the log once every five minutes and gave up when any
  other process read or wrote at that moment. With many active seats that was nearly always so, and the log grew without a
  limit. AOS now tries up to six times, and each attempt waits up to half a second for the readers. Other writes can
  continue between the attempts. (#547)
- **`aos doctor` on a busy project.** Doctor needed a moment without writes. On a busy project it found none and returned
  only `State changed during inspection`, which also hid the alert for a large log. After two attempts it now reads beside
  the writers. (#547)

## v0.10.33 — 2026-12-29

No repository change is required. The skills did not change.

- **The settings of each session.** Nothing recorded which settings a session ran with, so reports could mix sessions with
  different settings. Each `aos seat start`, restart and takeover now writes a `seat.configured` event with a hash of the
  effective settings and the names of the local overrides. A private file on this machine holds the settings behind each
  hash. Instruction text becomes a digest. Accounts, repository names and paths are left out.
  See [Settings of a session](docs/telemetry.md#settings-of-a-session). (#544)
- **Export.** While `telemetry` is on, command rows hold the hash, so a change during a session shows. The export carries the
  settings once for each hash. A start row in the command log says whether the memory context was `delivered`, `failed` or `disabled`. (#544)

## v0.10.32 — 2026-12-29

No repository change is required. The skills did not change.

- **Withdraw an assignment.** No command ended an assignment that nobody will do. `aos board complete` recorded work that
  nobody did, and without it a new seat could still claim the assignment. `aos board withdraw <id> --reason "<text>"` now
  ends a pending assignment. Reports show `withdrawn` with the reason, and the assignment cannot be claimed or completed.
  When a seat holds the assignment, the command returns `CONFLICT` and names the seat. (#542)

## v0.10.31 — 2026-12-29

One skill file changed. Run `aos setup update`, then `aos setup skills update`, and commit the result. The command line tool
did not change.

- **Changes lost in a merge.** The review delta (`aos read pr:review/delta.md`) called a merge clean when its resolution showed
  no diff. For a conflict in a binary file, or in a file that one side deleted, Git keeps one side and leaves no markers. A
  resolution that kept the same side dropped the other change, and the reviewer saw nothing. The delta now prints Git's
  conflict report for each merge that had a conflict. (#540)
- **Binary files after a rebase.** `git range-diff` shows a commit as unchanged when only the content of a binary file changed.
  The delta now lists the binary files that differ from the reviewed head. (#540)
- **Any folder, and zsh.** With Git's `diff.relative` setting, the delta left out changes outside the current folder. It now
  runs from the top folder. It also failed in zsh. (#540)

## v0.10.30 — 2026-12-28

No repository change is required. The skills did not change.

- **`BUDGET` from `aos inbox` and `aos seat start`.** Both commands list the active directives of the seat inside a write that
  is limited to 10 ms. That query read every message of the project, so the errors became more frequent as the project grew.
  It now starts at the directives. With 14,800 messages it takes 0.02 ms of processor time, not 3.8 ms. (#538)

## v0.10.29 — 2026-12-27

No repository change is required. The skills did not change.

- **Parallel reviews.** When two seats sent a review for the same head at the same time, the second one failed with
  `UNCERTAIN` and the attempt of the other seat. An open review attempt now blocks only its own seat. Other actions keep
  their rule. (#535)
- **Reviews after the merge.** An approval or a comment on a merged PR gave the finished owner a notice, so its seat could
  not retire and became `stranded`. The owner now gets a quiet inbox line. Nothing changes for followers, for the seat that
  launched the reviewer, for change requests and for closed PRs, which can reopen. (#536)

## v0.10.28 — 2026-12-27

No repository change is required. The skills did not change.

- **Reviewers that wait for a fix.** A reviewer that asked for changes shows as `parked` while an active owner works on the PR.
  AOS found that owner only through a claim on the PR. When the owner claimed only the issue, the supervisor got a false
  `STRANDED` notice. When no pending or claimed owner assignment covers the PR, the seat that last ran
  `aos pr create` or `aos pr ready` now counts, while it holds an owner assignment that is older than that. The limit of
  one hour stays. (#533)

## v0.10.27 — 2026-12-27

No repository change is required. The skills did not change.

- **Finished seats that never retired.** Each round, AOS reads at most three T3 threads one by one, and one of these reads
  is for seats without claimed work. Seats with old open mail took that read every time. A finished seat could then stay
  `unknown` for hours, with a `stale or expired wait` alert. Among active seats without claimed work, the one with the
  oldest read now goes first when that read is more than 10 minutes old. (#531)

## v0.10.26 — 2026-12-27

No repository change is required. The skills did not change.

- **Comments without a reply.** v0.10.19 closes a GitHub comment that a finished owner saw. It missed two cases, and the seat
  stayed `stranded`: an owner that read the comment with `aos inbox read` and acknowledged it, and a reviewer that got the
  comment as information only. (#529)
- **Acknowledged questions are read.** A question that you acknowledged after `aos inbox read` stayed unread until you ran
  `aos inbox`, so AOS could wake your thread for it again. It stays open until you reply. (#529)
- `aos inbox resolve` with a message number now says how to close a message. It accepts only the ID of a stuck delivery.
- `--body-file -` reads the text from stdin in `aos inbox send`, `ask`, `reply` and `edit`. A file that cannot be read is now
  a `USAGE` error that names the file. Before, it was a `CONFIG` error.

## v0.10.25 — 2026-12-27

No repository change is required. The skills did not change.

- **Reviews that AOS could not save.** `aos pr review` and `aos pr approve` could publish the review and then end with
  `UNCERTAIN`, and `--inspect` ended with `BUDGET` again and again. The write that saves the result read every confirmed
  attempt, so it became slower with each GitHub write and passed the 10 ms limit. It now reads only its own attempt. (#526)
- A decision that answers a question no longer reads every mail obligation of the project to find the seats to wake.

## v0.10.24 — 2026-12-26

No repository change is required. The skills did not change.

- **Clean-up of old message bodies.** The search for old bodies no longer runs inside a write that is limited to 10 ms. Before,
  it read every file record in that write, also when nothing was old enough. With several thousand messages, some clean-ups
  recorded `maintenance.failed` with `BUDGET`, and with more messages all of them would fail. (#524)

## v0.10.23 — 2026-12-24

No repository change is required. The skills did not change.

- **Answered questions.** When a lead answers a question on a board or lane, the other seats that got it owe no reply. Before,
  each named seat kept "reply required" for 30 days and showed as `stranded` after its thread ended. A seat that did not
  read the question still sees it as information. Questions on an issue or pull request did not change. (#522)

## v0.10.22 — 2026-12-24

No repository change is required. The skills did not change.

- **Fewer `BUDGET` and `STATE_BUSY` errors on a busy machine.** The 10 ms limit of a write now counts processor time. Before,
  it counted elapsed time, so a write failed when the machine only paused the process. A write that runs into a time limit is
  tried up to five times, and a command waits up to three seconds for the database. (#520)
- Both errors now say which limit ended the write and what to do next. After a failed memory command, the error says if the
  file already changed. If an earlier step of a command was saved, the error tells you to check it before you repeat.

## v0.10.21 — 2026-12-24

No repository change is required. The skills did not change.

- **Shorter seat list.** `aos seat list` and board reports count an automatically retired seat again after a failed read of
  its T3 thread. Before, one timeout of the T3 thread list could print every retired seat for hours. Seats with work,
  mail or a wake error still show. (#518)

## v0.10.20 — 2026-12-24

No repository change is required. The skills did not change.

- **Paused threads.** `aos doctor` and `aos report` no longer show a missing listener for a seat whose T3 thread waits
  for its own background command, waits for another thread or is snoozed. After two hours without activity the line
  returns. A failed or interrupted thread still shows at once. (#516)

## v0.10.19 — 2026-12-24

No repository change is required. The skills did not change.

- **Comments without a reply.** A GitHub comment that the inbox showed to an owner no longer keeps the owner stranded
  after it finished its work and its thread ended. AOS closes the question and tells the owner's supervisor once,
  without a wake. Comments that nobody saw, comments that name a seat and questions from other seats stay open. (#514)

## v0.10.18 — 2026-12-23

AOS no longer reads session transcripts. No repository change is required. One line in the `pr-assistant` skill changed.

- **`aos seat trace`** now needs `pr-telemetry` with the `transcript` commands on `PATH`. The options and the report stay the
  same. The `pr-telemetry` version removes more kinds of secrets from the report and handles very long commands. Do not share a
  report that an earlier AOS version printed before you check it for secrets. (#511)
- **`model` conditions** in startup documents now work when `pr-telemetry` is on `PATH`. A missing tool, an error or an answer
  that takes more than one second means unknown. It never stops `aos seat start`. (#511)

## v0.10.17 — 2026-12-23

One document can now serve several harnesses and machines. No repository change is required. The skills changed: run
`aos setup skills update` in a config PR when you want to use the markers.

- **Parts for one setup.** Text between `<!-- aos:when thread.t3 -->` and `<!-- aos:end -->` prints at `aos seat start`
  only when the condition is true. Conditions can name a harness, a T3 thread, an operating system, a machine, a trait
  or a model. `aos read` still shows the whole file. AOS cannot tell the model yet, so `model` parts always show with their
  markers. See [Parts for one setup](guides/setup.md#parts-for-one-setup). (#507)
- **`traits` and `model_groups`** are new runtime settings. Earlier versions reject them, so update each machine first. (#507)
- **`aos doctor`** reports mistakes in markers and names that it does not know. (#507)
- **Skills.** Starting a participant now points to the seat policy for where a seat runs. The director switch no longer calls
  a director healthy when it has open work and no wait. (#495)

## v0.10.16 — 2026-12-23

No repository change is required. The skills did not change.

- **Machine notes.** Roles can use `machine:AGENTS.local.md` when memory is off. If the file is missing, AOS skips it
  at startup and in the reference list. A direct read still reports the missing file. (#508)
- **Source labels.** AOS now puts a comment such as `<!-- aos:source @protocol -->` before each injected document.
  Empty documents have no label. AOS keeps your `format.source` setting. (#509)

## v0.10.15 — 2026-12-23

No repository change is required. The skills did not change.

- **Seats without a role.** A command such as `aos pr review` from a T3 thread with no active seat creates a seat without a
  role. AOS never read the state of such a thread, so the seat stayed active for good. It now retires after its thread
  settles, like other seats. An open follow still keeps it. (#505)

## v0.10.14 — 2026-12-23

The state database no longer grows without limit. No repository change is required. The skills did not change.

- **Database checkpoints.** SQLite collects changes in a log file next to the database. AOS never moved them into the
  database, so the log only grew: about 90 MB per hour in a busy project. No data was lost. While AOS is in use, it now
  moves the changes about every five minutes and makes a large log small again. (#503)
- **`aos doctor`** shows the log size as `wal_bytes` and reports a problem when the log is larger than 64 MB. It tries again
  when the state changes while it reads, before it reports that. (#503)

## v0.10.13 — 2026-12-23

Fewer GitHub calls while seats wait. No repository change is required. The skills did not change.

- **GitHub polling.** One request now checks up to 32 active topics. AOS reads a topic in detail only when its summary
  changed, and at least every five minutes. A few changes do not show in the summary, such as an edit to an older
  comment. These can take up to five minutes to arrive. [docs/github.md](docs/github.md) lists them. (#501)

## v0.10.12 — 2026-12-22

An urgent fix for projects that reach the hourly GitHub limit. No repository change is required. The skills did not change.
Run `aos setup update` on each machine, then start each `aos inbox --wait` again.

- **GitHub polling.** An unchanged issue or PR no longer uses the hourly GitHub limit. Before, about 30 active issues could
  use it up in less than an hour, and all agents on the account stopped until the reset. The 60-second interval stays. (#500)

## v0.10.11 — 2026-12-22

Clearer wait results and guide text. No repository change is required. The skills did not change. Run `aos setup update` on
each machine.

- **Timed-out waits.** A wait that reaches its limit says so. A director no longer sees a paused seat that another active
  seat supervises. (#497)
- **Where a new seat runs.** The T3 guide explains delegates and top-level threads, and shows how a repository sets its own
  rule in its seat policy. The setup guide asks the owner about it. (#495)
- **Longer waits.** The inbox guide says how to run a wait for longer than 30 minutes in Claude Code. (#497)

## v0.10.10 — 2026-12-22

A reminder for a lead that works without a background wait. No repository change is required. The skills did not change. Run
`aos setup update` on each machine.

- **Lead without a wait.** After a compaction, a director or coordinator can forget its background wait. Then AOS polls
  GitHub and checks the seats only when somebody runs a command. After 15 minutes without a wait and with open work, each
  command of the lead shows one `no_wait` line with the commands to run. (#492)
- **Report and doctor.** The board report and `aos doctor` show a paused lead that has open work and no wait. (#492)
- **Damaged poll state.** AOS no longer reads a huge damaged cursor inside a transaction. It starts a full scan at once.
- **Setting.** `no_wait_status` turns the line off, for all roles or for one. Earlier 0.10 versions reject this key, so set
  it only after all machines are updated. (#492)

## v0.10.9 — 2026-12-22

Notices that end by themselves. No repository change is required. The skills did not change. Run `aos setup update` on each
machine and update all checkouts of a project together.

- **Notices about a seat.** A STRANDED or "no waiter" notice ends when the seat is active again, finishes its work or
  retires. "State unknown" ends when the seat runs a command, finishes or retires. "Wake uncertain" ends when AOS knows the
  result of the wake or the seat retires. This wakes nobody. Notices from earlier 0.10 versions end in the same way. (#489)

## v0.10.8 — 2026-12-22

Fewer false alerts and fewer false questions. No repository change is required. The skills did not change. Run
`aos setup update` on each machine and update all checkouts of a project together.

- **Reviewers that wait for a fix.** A reviewer that requested changes shows as parked while the PR has an active owner. AOS
  no longer reports it as stranded. The wait ends when the reviewer gets work again, or after one hour. (#484)
- **Old comments.** Comments from before AOS watched an issue or PR no longer arrive as questions. The owner sees their
  number and the command to read them, once. In doubt, a comment stays a question. (#485)
- **Comments of older fleet tools.** A comment that starts with the tag of the tools before 0.10 is news, never a
  question. (#485)
- **Damaged poll state.** A damaged saved cursor no longer stops the updates of a topic. AOS starts a full scan. (#485)

## v0.10.7 — 2026-12-22

One more field for a local telemetry collector. No repository change is required. The skills did not change. Run
`aos setup update` on each machine.

- **Telemetry export.** Each seat includes the alias of its parent, so a collector can show who works for whom. The export
  stays off by default.

## v0.10.6 — 2026-12-22

More data for a local telemetry collector. No repository change is required. The skills did not change. Run
`aos setup update` on each machine.

- **Telemetry export.** The events of PR commands include the commit, so a collector can count review rounds.
  `aos pr tests publish` is exported as `tests-publish`, with the test state. The export stays off by default. (#481)

## v0.10.5 — 2026-12-22

Updated skill text and corrections to reports. Run `aos setup update` on each machine first. To get the new skill text, run
`aos setup skills update` and commit it. The old skill text still works.

### Skills

- **Waits and wakes.** The shared rules say what can wake a settled T3 thread and how to follow work that another owner
  holds. (#468)
- **Shorter lookups.** Agents read one role's settings with `aos config runtime.roles.<role>`. This needs v0.10.4 or later.
  (#468)
- **Roles.** The director acts on `open, no owner` and knows the guide for a local fix. A coordinator asks an assigned ruler
  about details inside an approved scope. An owner starts the final cold security read after the ordinary findings
  clear. (#468)

### Fixes

- **False missing reviewer.** `aos report pr:<n>` no longer prints `reviewer · missing` when the review of another role
  satisfies the requirement. This includes a comment sign-off. An assigned reviewer without a verdict stays visible. (#475)
- **Long reports.** A compact report that reaches its size limit keeps the counts and the history gaps. (#475)
- **Lost history events.** The background writer of the event history waits up to 2 seconds for a busy lock, not 10 ms.
  `aos doctor` ignores losses and gaps that are more than 24 hours old. `aos events status` still shows them. (#477)

## v0.10.4 — 2026-12-22

Shorter output for agents, and a clear next step after a lost GitHub response. No repository change is required. Run
`aos setup update` on each machine. The skills did not change.

### Compact output

These commands now print what is open or needs attention, and count the rest. Each count names the command that shows it.
Add `--verbose` for the full text. `--json` does not change.

- **Settings.** `aos config` prints the settings that your files set, below each file, and always shows where new messages
  are public. `aos config <prefix>`, for example `aos config runtime.roles.reviewer`, prints one part in full. (#434)
- **Board and lane reports.** `aos report board:<name>` and `lane:<name>` count healthy sources, retired seats without open
  work, settled writes and assignments that ended more than four hours ago. An open PR or issue whose owner is done stays
  visible as `open, no owner`. An old failed write no longer disappears behind 100 newer writes. (#470)
- **Seats.** `aos seat list` counts retired seats that have no open work and need no attention. (#470)

### GitHub

- **Lost responses.** For `aos pr create` and a manual `aos pr tests publish`, AOS now checks when GitHub created a matching
  result and who made it. An older equal result no longer confirms a write that failed. (#459)
- **Uncertain writes.** The message gives the command that inspects the attempt. If GitHub shows no result, it says what to
  check and how to close the attempt. (#459)

### Local fixes

- **Fork check.** The check of a new fork starts no background work. Its errors are short, and a syntax error names the file
  and line. The recovery command always names an installed release. (#467)

## v0.10.3 — 2026-12-22

A fast path for local fixes. No repository change is required. Run `aos setup update` on each machine. The skills did not
change.

- **Local fixes.** When a bug in AOS blocks a project, an agent can fix it without waiting for a release or stopping the
  fleet. `aos setup fork` clones the running version. `aos setup fork apply` installs a commit of that clone for this
  project only. `aos setup fork drop` returns to the release. See the
  [fork guide](https://github.com/airstack/pr-skills/blob/v0.10.3/guides/fork.md) or run `aos read aos:fork.md`. (#464)
- **Safe switch.** AOS starts the fork before it switches the project. If the start fails, the project keeps its version.
  Each apply prints a command that removes the fork even if the fork is broken. (#464)
- **Updates keep local fixes.** In a project with a fork, `aos setup update` keeps it and lists the local commits that the
  release does not contain. (#464)

## v0.10.2 — 2026-12-22

Fixes for agents that sleep or restart in T3, and clearer output for reviews and reading. No repository change is required.
Run `aos setup update` on each machine and update all checkouts of a project together. The skills did not change.

### Sleeping and restarted agents

- **Parked owners.** `aos seat list` and `aos report` show a dormant T3 owner as parked while it follows work that another
  active owner holds. AOS no longer reports it as stranded. (#453)
- **Wakes.** AOS wakes a dormant T3 seat when a follow ends, a question or urgent message arrives, or its claimed PR gets
  a review decision, a check result or a merge conflict. Plain mail to a topic that the seat claims wakes it too. (#453)
- **Finished seats.** A seat can retire again after a follow-up. An informational message that it already saw no longer
  causes a STRANDED alert. (#453)
- **Fresh session in the same T3 thread.** `aos seat start` says when another seat still holds the thread link and how to
  take it over. `aos seat retire` of that seat gives the link to your seat. `aos seat list`, `aos report` and
  the "no waiter" notice name the seat that holds the thread. (#461)
- **Send receipts.** The receipt of `aos inbox send`, `ask` and `reply` names the result for each local recipient: woken,
  listening, busy, or not woken with the reason. It says so if the thread state is unknown. (#455)

### Reviews and merges

- **Change request after a push.** `aos pr merge`, `aos pr ready` and `aos report pr:<n>` show an open change request
  first, also at a newer head. The line stays until the same reviewer decides again, GitHub shows the review as dismissed
  or the PR closes. It is advice. The history in the report gives the outcome of each older request. (#455)
- **Lost review responses.** Every review that AOS publishes now has a hidden marker with the ID of its attempt. After a
  lost response, inspection confirms only that review, not an equal review of another seat on the same account. (#449)
- **Narrow test runs.** When `aos pr tests publish --verified` finds only narrow runs, the message names them and gives the
  command for a manual result. (#455)
- **Missing test evidence.** `aos pr ready` suggests how to publish it. Merge and report warnings stay the same. (#452)

### Reading and assigning

- **Cut output.** `aos read` warns at both ends of a cut result. It names the unread selectors, prints the command to
  continue and keeps documents together when possible. (#451)
- **Long messages.** The inbox and a wait print `aos inbox read <ids>` for items whose body they do not show.
  `aos inbox read` accepts several IDs. (#461)
- **Assignment moves.** `aos board assign … --from @alias` says when that seat holds no such assignment and prints the
  command to use. The code is now `NOT_FOUND`. With several matches it stays `AMBIGUOUS` and lists the IDs. (#461)

## v0.10.1 — 2026-12-22

Fixes from the first day of real use, and series pins. No repository change is required. To get the new skill text, run
`aos setup skills update` and commit it. Update all checkouts of a project together. See
[MIGRATION.md](https://github.com/airstack/pr-skills/blob/v0.10.1/MIGRATION.md#v0101).

- **Series pins.** New installs pin a series such as `0.10`. Existing exact pins still work. No repository change is required.
  A move to the series needs one commit. (#442)
- **Slow T3 thread lists.** When the thread list times out, AOS reads the active seats one by one. It no longer reports a busy
  seat as idle. If the state of a seat with claimed work stays unknown, AOS warns once and `aos doctor` reports it. (#440)
- **T3 MCP advice.** The guides recommend the T3 MCP connection. In T3, `aos project init` and `aos doctor` suggest
  `aos t3 mcp enable` while MCP is off. `aos doctor` reports a problem if the T3 thread list timed out in the last 24 hours.
  MCP stays off by default. Set `t3.mcp` to `off` to hide the advice. (#443)
- **Compaction.** The shared rules say how a session compacts itself under T3, and that it cannot do so elsewhere. (#444)
- **Change request on an own PR.** `aos pr request-changes` works when the reviewer's account opened the PR. It
  publishes the findings as a review comment and records `changes_requested`. GitHub does not enforce it. `--dry-run`
  names the form, and `aos pr merge` shows an open change request first. (#441)

## v0.10.0 — 2026-12-22

AOS is rewritten. It is now one command line tool with an inbox, a board and local state. It needs no daemon and no
Python packages. This release does not read 0.8 state or settings. Follow the
[upgrade guide](https://github.com/airstack/pr-skills/blob/v0.10.0/migrations/v0.10.0/README.md). It takes a full stop of the fleet.

### New

- **Seats.** `aos seat start <role>` gives a session its name, rules, role guide and inbox in one step. The same command
  resumes it after compaction or a restart. AOS finds duplicate sessions, and `aos seat takeover` moves a seat.
- **One inbox.** `aos inbox send`, `ask` and `reply` work for a board, lane, PR, issue or seat. A message to a PR or
  issue is a public GitHub comment by default. `--local` keeps it on the machine. A question stays open until a reply,
  a decision that answers it, or expiry. Messages expire after 30 days by default.
- **Waits.** `aos inbox --wait` returns when a session has something to do. It replaces watchers and receivers.
  Routine news arrives in batches. Questions, directives and direct messages arrive at once.
- **Assignments that finish by themselves.** AOS completes an assignment when its PRs and issues close, and restores
  it when one reopens.
- **Board controls.** Pause, drain, hold, defer, priority and binding decisions apply to a board, lane, PR or issue.
- **Reports.** `aos report` shows a board, lane, PR, issue or seat, with the age of the GitHub data.
- **Safe GitHub writes.** AOS records a write before it sends it. It retries only comments. It checks an uncertain
  merge or review and never repeats it.
- **Fewer GitHub requests.** One poll serves all agents on a machine. Finished PRs are read every four hours. A rate limit
  pauses all polls and shows its end time.
- **Installed versions side by side.** `aos setup install`, `update`, `list` and `prune` manage them.
  Each repository pins an exact version.
- **`aos seat trace`** shows how a session loaded its context and used its tools: repeated reads, oversized output, failed
  calls and one line per call. It reads local Claude Code and Codex transcripts.
- **`aos doctor`** checks local health and names the next command for each problem.
- **`aos read`** prints files, sections, line ranges and searches from the repository and the shipped guides.
- **T3 Code.** AOS wakes a settled thread for urgent mail. An optional MCP transport replaces slow `t3` calls.
- **Memory.** Private notes that belong to one seat. New seats do not load them. You can use them in place of the harness's
  automatic memory. Off by default.
- **Logs and history.** `aos events` shows commands, durations and state changes. `aos events export` feeds a local collector.
- **Test evidence.** `aos pr tests publish --verified` publishes test-broker results as commit statuses.
- **Backups.** AOS makes a verified local backup each day. `aos project restore` rebuilds a project from it.

### Changed since v0.8.5

- The launcher is `.aos/aos`. It was `.aos-pr-skills/aos`.
- State is in `~/.airstack/aos/`, outside the repository.
- Settings are `project.jsonc` and `runtime.jsonc` in `.aos/config/`. They replace `pr-skills.env`, `config.json` and
  `config.local.json`. The upgrade guide maps every old key.
- AOS needs Python 3.15 and Linux. It no longer needs `uv` or `jq`.
- Reviews, readiness and holds are advice. Use GitHub branch protection for rules that must hold.
- `scripts/install.sh` installs. `aos setup update` and `aos setup skills update` upgrade. `aos skills update` is gone.
- `aos --override` passes a pause or merge lock for one action and records it.

### Removed

- The skills `pr-merger`, `pr-report`, `pr-session-report`, `pr-setup`, `pr-setup-machine` and `pr-security-review`
  (now `pr-security-reviewer`).
  Owners merge their own PRs. `aos pr export` and `aos report session` replace the reports. `aos read aos:setup.md`
  replaces the setup skills.
- The merge gates `AOS_MERGE_*`, `AOS_GENERATED_*` and `AOS_VERIFY_CMD`. Use required GitHub checks.
- The scheduler, model picker, seat hooks, watchers, receivers and worktree commands. Your harness and repository
  scripts own these tasks.
- Doc tokens such as `AOS_DOC_TESTING`. Use `docAliases` and `aos read @testing`.
- The fleet adapter for telemetry. Use `aos events export`.

### Known limits

- Linux only. One machine per project.
- `pr-session-analyze` and `pr-skills-improve` need the `pr-telemetry` collector, which is not published yet.
- See [Known limits](https://github.com/airstack/pr-skills/blob/v0.10.0/docs/troubleshooting.md#known-limits).

## v0.9.0 candidates — abandoned

v0.9.0 was never released. The candidates v0.9.0-rc.1 to v0.9.0-rc.30 are abandoned and get no fixes. Never install one.
There is no upgrade path from them. Their notes are in the changelog at each tag.

## v0.8.5 — 2026-12-16

### Fixed

- A supervisor can fold an issue into its PR owner's reservation with
  `aos_seats.py reserve --seat OWNER --add-issue N` (repeat `--add-issue`). It prints
  `RESERVED|<seat>|issues=<list>`. It refuses an issue that another seat reserves or another open
  PR links, and honors pauses on the supervisor, the owner and its PRs. The owner then claims the
  issue with `aos-claim-issue.py N --pr P`. A refused claim now says why: no active owner
  reservation, an unbound PR, or the unreserved issues with the command to reserve them.
  Live children of the owner track the new issue, so its holds apply to their writes.
  A landing row queued before the fold no longer reads as queued. Once review verifies and the PR
  is ready, `aos_scheduler.py next` says `ENQUEUE` until the row carries the new issue set (#295).
- An owner seat reused for a follow-up PR on the same issue can bind it. `aos_seats.py bind-pr` confirms
  on the forge that each of the owner's PRs missing from the open list is merged or closed. It then drops
  those PRs from the reservation, keeps their issues and prints `BOUND|<seat>|pr=N|released=<list>`.
  Any other answer still refuses with `missing open PR`. A PR still in the landing queue or lease refuses
  with `landing outstanding`. `bind-pr` now refuses with `wrong repository`, as `reserve` does, before
  any forge read. On an item root, binding keeps the root's other PRs and issues. `aos_seats.py reserve`
  ignores the owner's merged or closed PRs in the same way (#298).

### Interface

- Run `.aos-pr-skills/aos help` from the checkout root. The launcher selects the installed
  command and interpreter in that checkout. Existing scripts still work. The updater installs
  and locks the executable. Its `check` reports `LAUNCHER|` with repair steps (#294, #249).
- Role skills, references, runtime overlays, briefs, wakes and recovery hints now use
  `aos <route>`. The installed protocol loader prints `AOS|launcher=<quoted absolute path>`.
  Copy the value into briefs and recovery commands. It resolves the primary checkout,
  including a recorded separate Git directory, or the loader’s worktree in a bare clone.
  The seat stays in its own worktree, including detached review heads from before the install.
  Launcher help and repair hints show absolute target and updater paths (#294).
- The inbox hook prints `INBOX|pending — run <cmd> inbox`. Codex resume says
  `Read the handoff first. Run <protocol> <skill> --seat <id> --recover`. Both use the
  launcher when available. The loader’s `ACTIVITY|capture` line now names
  `<aos> activity read --compact` (#294).
- For an approved local experiment, `AOS_CLI_SHADOW` names a private directory with a listening
  `cli.sock`. This optional channel sends bounded command and committed write metadata. It is off
  by default and independent of telemetry. Verified tags distinguish actions and hash the
  target lane. Committed review results distinguish new verdicts from identical retries.
  See [coverage and removal](https://github.com/airstack/pr-skills/blob/v0.8.5/docs/cli-shadow.md) (#294).

## v0.8.4 — 2026-12-16

### Fixed

- `aos_seats.py end` on an unfinished child seat now names the command that can close it:
  `inventory --seat ID`, then `retire` with shutdown proof or `abandon` for an unstarted
  assignment. A refused `abandon` or supervisor `end` with live children gives the same hint.
  PR owners check finished reviewer seats through inventory before they release (#274, #290).
- PR owners add the body items that the merge policy requires at Stage 1, before the first round.
  The review fingerprint now normalizes the `Review depth:` line. A spacing or case edit on that line
  no longer requires a new root classification at the same head. Other body edits already kept it (#284).
- Seats never link a worktree's dependency directory, such as `node_modules`, to the primary's.
  An install through that link rewrote the primary's packages and broke them when the tree was
  pruned. `AOS_PRIMARY_LINK_CHECK` still detects such links (#291).

## v0.8.3 — 2026-12-15

### Fixed

- PR owners, supervising coordinators and assignment roots can check `aos_review.py status --pr N --head SHA`
  for a current, missing or stale classification. A new decision prints `NEXT|wake-owner` on stderr.
  Identical retries preserve the decision and omit the reminder. A changed review minimum now
  invalidates the saved plan (#270).

## v0.8.2 — 2026-12-15

### Fixed

- After verified directives and PR-owner signoff or release, print a `NEXT|` reminder on stderr.
  Keep the comment ID on stdout. Wake lanes after posting and check landing in the same turn (#262, #263).
- Refresh an expired offer on selection by the sole eligible root. Stale claims still fail (#264).
- Let the director switch inspect `board.py watch --status` without a seat or state writes (#266).
- Clarify director model scope and name the legacy pause file in refusals (#267, #268).

## v0.8.1 — 2026-12-15

### Fixed

- Directors can distinguish a legacy pause from a fleet control with `aos-fleet.py paused --sources`
  (#250). Clarify lane-less overrides and keep model setup out of director context (#251, #252).

## v0.8.0 — 2026-12-15

### Breaking

- Drain active fleets before upgrading all writers together. Keep the handoff, controls
  and history. Disable old receivers and start fresh seats while paused. Follow
  [the cutover guide](https://github.com/airstack/pr-skills/blob/v0.8.0/docs/fleet-cutover.md) (#239).
- Replace pr-status, pr-review-owner and pr-review-subagent with pr-assistant, pr-owner
  and pr-reviewer. Add the routing block from the install guide to AGENTS.md (#237).
  The review-owner and review-reader model policy keys stay unchanged.

### Interface

- Landing honors a one-run `AOS_MERGE_ASIS_CI` override and reports its source (#236).
  `AOS_MERGE_CI_START=manual` stops before bring-forward when CI needs a human (#245).
- `AOS_REVIEW_FINDINGS_ONLY` restricts reviewer edits by class. Plans report `edits=` (#246).
- `board.py show --inspect --plan` reads the coordination issue without refreshing
  the fleet pointer. Use it during paused handoff checks (#239).
- Fleet roles (#237). Use pr-assistant for questions, pr-work-on-issue for one assignment
  and pr-director for explicit T3 fleet operations. pr-coordinator schedules a queue.
  pr-owner runs implementation and independent pr-reviewer rounds.
- `aos_scheduler.py admit` routes requests without creating seats. An explicit standalone
  merge can proceed under repository policy without starting a merger. Assigned PRs use
  `board.py landing` and one shared merger lease. See the scheduling reference for
  reservation, review evidence, intent recovery and placement. Use `--stack-pr N` per
  upper PR at work-on-issue registration and owner assignment.

- `board.py landing claim` assigns the only merger. Export `AOS_LANDING_GENERATION`
  for its land operations. `aos_review.py` computes and verifies the required independent
  reads. `aos_decisions.py` records scoped questions and replies with their revision.
- Optional local activity log (#104). `aos-activity.py start|stop|status|recover` manages capture.
  `emit` records progress. `read` and `ack` deliver pages to directors and coordinators.
  `summary`, `export`, `retire` and `prune` support analysis and retention. See the activity reference
  for flags and recovery. Default output is schema 1 JSON. Compact reads print `ACTIVITY|` and
  an optional `MARK|`. Exit 1 is refusal and 2 is instrumentation failure.
- Capture adds `ACTIVITY|capture` to applicable loader output. Failed observations can warn
  `ACTIVITY|gap` on stderr. Preserve successful actions and existing delivery.
- `aos_seats.py inventory` rows add `last=`, `ended=` and `paused=` after `execution=` (#234). They show the newest
  run, its end reason and the pause that stops the seat. Other fields keep their order.
- `aos-skills-update.py adapter` diagnoses group and other write access on the fleet adapter directory and its
  direct `*.py` files. It refreshes the upstream cache. It prints `ADAPTER|mode|<path>|<mode>` per path,
  `ADAPTER|refused|<reason>|<path>` for an unsafe set and `DONE|adapter state=<ok|unsafe|refused> paths=<n>`.
  `<reason>` is `link`, `hardlink`, `owner`, `type`, `unexpected`, `changed`, `missing`, `release` or `no-adapter`.
  Exit 0 is ok, 1 is unsafe or refused and 2 is a broken read (#220).
- `aos-skills-update.py adapter --repair` validates the whole set first. It refuses links on the path or the
  files, hard links, another owner, unexpected `*.py` files and contents that differ from the lock or the locked
  release. Failed preflight leaves modes unchanged. Otherwise it removes only group and other write bits, prints
  `ADAPTER|repaired|<path>|<old>|<new>` and `DONE|adapter state=<repaired|ok>`, and exits 0. `check`, `merge` and
  `run` never change these modes (#220).
- The default `AOS_SIGNATURE` is `– From {SKILL} | {MODEL} on {EFFORT} | {AGENT_SHORT}@{MACHINE}`. New field `{AGENT_SHORT}`
  shows a generated seat ID as `s-` plus its first eight hex characters and other IDs in full. The alias follows the seat ID without a space. Example footer:
  `– From pr-owner | gpt-6.3-astra on medium | s-f7010160@box1`. `{AGENT_ID}` keeps the full ID. Custom templates,
  the empty footer and the signature fences are unchanged. The action tag, state, telemetry and commands keep the
  full ID. No script resolves a seat from the short form (#224).

### Fixed

- `aos_seats.py retire` closes an assigned seat whose only execution is the ended `upgrade` execution
  from the v0.5.0 migration. Before, it refused with `stale takeover` (#232). The execution stays unchanged.
  The seat gets a `retired` time. It still prints `ENDED|<execution>`, though that execution ended at the upgrade.
- Linked worktrees with a separate Git directory can use the recorded primary checkout for fleet
  settings, state and the telemetry config path (#202).

## v0.7.2 — 2026-12-15

### Fixed

- Run the plain `aos-fleet.py check`, without `--action`, before an ordinary board write. Only a pause
  blocks it. A pause never blocks safe stop (#215).
- A supervisor may retire a conclusively finished child row with `aos_seats.py retire` after harness proof
  for the exact execution. A run end or settled thread alone is not proof. Other rows still need the
  operator, in one grouped list. The T3 runtime no longer reads a dead seat as disabled (#214).
- `aos_telemetry.py register` explains `TELEMETRY|warn|register|adapter_path_invalid`. It adds
  `TELEMETRY|detail|adapter_path_invalid|<reason>|<path>` on stderr. `<reason>` is `mode` or `owner` and
  `<path>` is the repo-relative adapter file, its directory or a sibling `*.py`. Otherwise the line is
  `TELEMETRY|detail|adapter_path_invalid|unknown|`. The warning line, the statuses and the exit codes are
  unchanged. The preflight no longer runs an adapter that fails the path check. Nothing changes a mode (#212).

## v0.7.1 — 2026-12-15

### Fixed

- Give the oversized telemetry test a short ID so pytest 9.1 can start subprocesses on Linux (#208).
- Isolate the inbox recovery test from the consumer’s machine setup (#209).

## v0.7.0 — 2026-12-15

### Breaking

- `aos_seats.py assign` requires `--pr` for implementers, review owners and mergers (#189).
- Telemetry settings come from `pr-skills.env` and `pr-skills.local.env` (environment first). Only
  `AOS_TELEMETRY` and `AOS_TELEMETRY_BIN` remain. `AOS_TELEMETRY_CONFIG` and `AOS_TELEMETRY_API` are removed
  and warn. Reports pass `--config <primary>/.aos-pr-skills/config/pr-telemetry.json` and need a pr-telemetry
  release with registration. Until then they exit 2. Outbox writes are unaffected (#197).

- Replace parsing of WAKE and JSON wake with VERIFY and PENDING (verify and pending).
  Verify work and receiver before delivery (#192).

### Interface

- `aos_seats.py inventory [--after ID | --seat ID]` prints RECEIVERS, RECEIVER and MORE.
  `abandon --seat ID --dispatch-disabled` closes an unused assignment with ABANDONED (#192).
- `aos-fleet.py paused` prints PAUSED|yes or PAUSED|no for the director switch (#194).

- Bound seats use `aos-message.py` for scoped messages, replacements and receipts. The loader
  includes an inbox page on binding or recovery. Follow MORE separately from protocol PAGE.
  Claude tool batches may emit an optional INBOX hint (#189).
- `aos-fleet.py` adds pause/resume, hold/release and check. A blocked write reports
  `REFUSED|blocked|ID|scope|target|slot`. Exit 1 stops work, 2 signals broken input or state.
  Assignment and commit accept repeated `--issue`.
  The landing helper calls `aos_seats.py guard` with
  `--update-pr` or `--merge-pr` before each forge write to the branch (#189).
- New `scripts/pr-telemetry-fleet.py`: the fleet adapter pr-telemetry runs, API 1 (`status`, `events`).
  It is the only pr-skills file with a stability promise to pr-telemetry (#197).
- `aos_telemetry.py register [--if-enabled]` records the repository with pr-telemetry. Lines
  `TELEMETRY|registered|<state>|<reason>`, `TELEMETRY|warn|…` and `TELEMETRY|off` go to stderr.
  `aos-skills-update.py run` and `aos_seats.py init` call it last, best effort (#197).
- New resolvers `aos_env.setting` and `aos_env.telemetry_mode`, with bash twins `aos_setting` and
  `aos_telemetry_mode` in `lib/aos-env.sh` (#197).

### Fixed

- Merge-turn take, wait, renewal and handoff respect pauses. Exit 1 REFUSED stops a wait.
  Landing checks Refs alongside closing issues (#194).
- Draft PRs stop before bring-forward or merge. Preflight prints `PREFLIGHT|N|stop|ready|draft` (#196).

## v0.6.0 — 2026-12-14

### Breaking

- Upstream skills move to `skills/`. The v0.5.x updater stops at the v0.6.0 transition. Use the target
  tag’s installer once. Consumer paths, lock keys and fleet state stay unchanged (#88, #168).

### Interface

- The updater reads schema 1 `pr-skills.json` at each tag from v0.6.0. Resolve a checkout directory
  with `python3 scripts/layout.py skills` or `python3 scripts/layout.py migrations` (#88).

- Export `AOS_TELEMETRY=shadow` to observe execution starts, ends, verified tags and confirmed merges in
  the private fleet outbox. Delivery and board cursors do not change (#104).
- Use `aos_events.py commit PR -m MESSAGE` for staged changes, `record PR SHA` to retry and
  `confirm PR METHOD` for a separate landing readback. The opt-in commit adds an opaque execution trailer (#164).
- Set `AOS_TELEMETRY_BIN`, `AOS_TELEMETRY_CONFIG` and `AOS_TELEMETRY_API=1` for explicit
  `aos_telemetry.py` reports. Exit 1 means disabled. Exit 2 means unavailable (#165).

### Fixed

- `aos-models.py pick` and `explain` resolve unique skill names to role keys. Unknown or ambiguous names
  return `PICK|refused` and exit 1 before model selection (#172).

## v0.5.1 — 2026-12-13

### Interface

- `aos_seats.py guard --monitor` stops with `REFUSED|director paused` or `REFUSED|duplicate live receiver` (#166).
- Imported lane inboxes return `RECONCILE` and `REVIEW-MARK` before new work. Review before ack (#168).
- Run consumer tests with `test-skills.sh <tracked docs> -- <pytest command>` in an isolated checkout (#168).

### Fixed

- Check the pause before rearming a director watch or lane poll. Refuse a competing live receiver on restart
  and wake (#166). Reuse imported seats in launch briefs (#168).

## v0.5.0 — 2026-12-13

### Breaking

- Remove the migrate step from run. Retire bootstrap and the installed aos-skills-migrate.py migration runner. The v0.5.0 bridge only validates preparation. (#168)
- Require a prepared v0.4.0 baseline for upgrades. Replace identity set and --as with seat assignment and an explicit execution for writes. (#168)
- Move top-level `compaction` entries into `roles.<key>.compaction` by hand during the upgrade. (#145)

### Interface

- Plan prints TRANSITION|required for tagged instructions. MIGRATE|pending names prepare or verify. (#168)
- Use aos_seats.py init, assign, show, track, whoami, continue, retire and end. Use --new --request ID for root retries. Load a skill with --seat, --new or --recover. (#168)
- Configure AOS_DIR, AOS_MACHINE_ALIAS, AOS_FLEET_ID, AOS_REPOSITORY and AOS_SIGNATURE. Emit v2 actions and fenced signatures. (#168)
- Inspect tagged upstream migration instructions with plan. Enable Codex compaction notices separately. (#163, #168)

### Fixed

- Preserve lane attribution through dispatch and key session reports by execution. (#164, #165)
- Separate Codex session and thread evidence and document verified restarts. (#166, #167)

## v0.4.0 — 2026-12-11

### Breaking

- The built-in `ruler` compact point is the `"*"` one, `150k` (was `100k`). (#119)
- New hook entry for the read nudge: `PostToolBatch` → `aos-seat-hook.py --harness claude tool-batch` (`install.md`,
  "Set up the seat hook"). A repo that leaves it out gets no nudge. Claude Code 2.1.328 or later. (#148)
- `aos-read-protocol.py` prints the required reads in full, from `config.json`. It no longer prints a `READ|<path>`
  index. Every role skill's First action and every seat brief's second line changed: "read its output", and run the
  `PAGE|…|next=` command when one prints. (#145)
- The implementer's built-in required reads are eight sections of pr-protocol `SKILL.md` and the runbook (about 8.6k
  characters), not all of `SKILL.md` and `tags.md` (about 19.5k). Other roles keep their files. The Roles table in
  pr-protocol `SKILL.md` lost its references column. (#145)
- The seat hook's notices (on a skill load and after a compaction) say "read its output", not "read each file it
  lists". (#145)
- Under T3, a read on the caller's own instance with a model the native tool can run gets `PICK|harness`: the
  caller's own model, or one in `harnessModels` for its harness whose T3 options hold only `effort`. The runtime parts
  no longer say which tool starts an agent: the runtime picks it. The review owner keeps no `sleep` loop and resumes
  a reader only when its runtime can. (#144)
- `pr-implementer` no longer has the spec sweep or the build steering: no `grep -rl` over the specs, no
  domain-doc pointer, no test-tier line, no claim-check subagent, no "Turns" paragraph. The PR and its brief
  name the design. The coordinator's implementer brief gets a `Design:` line. (#147)
- The director no longer starts a fresh session at rotation: it compacts (`pr-director/references/seats.md`,
  "Rotation"). T3 sends thread messages only to the thread's own session, so a second session got none. (#140)
- A manual `/compact` less than 10 minutes after a compaction, on a context below `compactAt`, is blocked by the
  `PreCompact` hook. `AOS_COMPACT_GUARD=off` turns the block off. An automatic compaction is never blocked. (#150)
- While the hook's own `/compact` waits (up to 15 minutes), a stop past the max gets "still queued … Do not send
  another" in place of "Compact now". (#150)

### Interface

- `board.py watch`: `WATCH-EXIT|instrument|<command> not found` (exit 3); `last_error=<UTC time> <what>` (a failed
  board read) and `last_sync_error=<UTC time> <what>` (a failed sync or heartbeat) on the `--status` line. (#142)
- `config.json`: a top-level `nudges` section, `read-batch` (`off`, `after`, `gapMinutes`, `reads.kinds`,
  `reads.shell`, `text`). The seat hook's `tool-batch` event counts single read-only batches and adds the text once
  past `after`, at most once per `gapMinutes`. It needs no T3. Seat records: `readNudge`, `readRun`, `lastNudge`.
  `lint` checks the section. (#148)
- The digest's Turn waste section adds "Read chains": the share of turns in runs of 3 or more single read-only turns,
  per role. (#148)
- `aos-read-protocol.py`: `--harness`, `--t3`, `--list`, `--page`, `--max-chars`, `--as`, `--preview`, `--help`;
  the lines `SEAT|registered`, `SEAT|kept`, `SEAT|preview`, `SEAT|none`, `PAGE|`, `READ|missing`, `LIST|`,
  `MIGRATE|due`, and `READ|done|files=|chars=`. A run registers the seat (only a seat role). (#145)
- `config.json`: `requiredReads` (with `@runbook` and `@builtin`) and `compaction` in role entries. A role entry with
  no `models` takes its route from `"*"`, then the built-in entry. `role_hash()` covers the route only. The
  top-level `compaction` still works; `lint` notes it. `LINT|note|` lines. (#145)
- `aos-setup.py check`: `SETUP|reads|note|…` for a repo list that leaves out a cited section, names a missing file or
  heading, or names the agent instructions file. (#145)
- The seat hook registers a seat from its identity record at `stop` when it has no seat record. (#145)
- `aos-seat-hook.py [--harness <h>] <event>`: the core is `aos_hook.py`, the Claude Code adapter is
  `aos_hook_claude.py`, and the seat record code is `aos_seatrec.py` (standard library only). New events
  `post-compact` (`session-compact` stays as its alias), `tool-batch` (the read nudge, #148) and `tool`. (#150)
- Seat records: `pid` and `pidStart` (the harness process; Linux only for now, #153), `lastCompactAt`,
  `autoQueuedAt`. (#140, #150)
- `config.local.json`: `seatHook` (`{"run": "newest"|"primary"|"tree"|<path>}`) picks which copy of the hook runs.
  Env: `AOS_SEAT_HOOK_LOCAL`, `AOS_COMPACT_GUARD`. (#149, #150)
- `board.py sweep`: `SEAT|duplicate|thread=…|role=…|sessions=a,b[|unverified]`. `pr-sweep.sh`:
  `SKILLS|stale|<tree>|tree=<tag>|primary=<tag>`. `aos_seatrec.py stale-trees`. (#140, #149)
- `scripts/hook-bench.py` (this repo only): the median time of each hook event. (#150)

### Fixed

- With no T3, `aos-read-protocol.py` on Claude Code registers no seat (`SEAT|none|no t3: …`), and `--preview` says
  the same: a seat there may be a subagent that shares its parent's session id, and the parent's session would get
  the seat's nudges. (#148)
- `board.py watch` never runs blind. A command not found ends the watch at once, at the arm or in a poll, with exit
  3. The arm checks that `gh` and `git` resolve. A failed board read shows in `--status` until a clean poll, and the
  director's dead-man's switch treats one less than 10 minutes old as a fault. A failed sync or heartbeat shows as
  `last_sync_error`, which is no fault. Exit 3 means an instrument failed. (#142)
- A coordinator's `lane-report` is the record. A message to the director only wakes it, as one line:
  `lane-report <comment id>: <the urgent point>`. The director asks for reports on the board, not by message.
  (#141, point 1)
- The seat hook no longer gives a second `/compact` while its own waits in the thread, and no longer starts
  `aos-workspace.sh` on each event. `pre-compact` takes about half the time it took. (#150)
- A worktree runs the newer of its own and the primary checkout's copy of the hook. Notices name the worktree's own
  `aos-read-protocol.py`. (#149)
- The hook queues no `/compact` when another live session names the same thread. (#140)
- The seat record lock works on Windows (`msvcrt`); it was POSIX-only. (#150)
- Digest: a session that fits no pick record no longer takes that record from a later session that fits it. (#143)
- Digest Deviations table: each session is paired with the pick record that fits the model and effort it ran, not
  with the newest pick for its skill. A review owner's `review-reader` and `security-reader` picks no longer give a
  false unrecorded row. A deviation record fits on its `used` route. (#143)
- `analyze_fleet.py` converts `--since` and `--until` to UTC before it prints them with a `Z`: in the header, the
  front matter and the file stem. (#143)

## v0.3.0 — 2026-12-10

### Breaking

- The built-in effort for `council` and `security-slice` is `medium` (was `high`), as for every other role. A repo
  that wants `high` sets it in the role's `config.json` entry. (#114)
- Compaction moved from skill frontmatter to a top-level `compaction` section of `config.json`, per role key with
  `"*"` as the fallback (`compactAt`, `compactMax`, `autoCompact`). The role skills no longer carry
  `aos-compact-at` or `aos-compact-max`. Migration `0003-compaction-config` keeps a value a repo had changed. (#115)
- The built-in compact point is `150k` for every seat role (was `200k`); `review-owner` stays `250k`. Seats act on
  the notice, so they compact earlier. (#115)
- The default max is 1.2 × the compact point (was 1.5 ×): `180k` at the new default (was `300k`). (#115)
- A repo with `AOS_AUTO_COMPACT="on"` gets `"*": { "autoCompact": true }`. With the lower point and max, the hook
  queues `/compact` much earlier than before (at `180k`, was `300k`). (#115)
- New compact notices: a review read in its own thread that loads `pr-review-subagent` gets the `review-reader`
  point (`150k`; it had none), and the security lead (`pr-security-review`) gets the `"*"` point. The review-read
  brief now says to load the skill. (#115)
- `pick` gives the default, not an absolute rule (#125). A seat may start an agent on another model, effort or
  harness when the owner asked (directly, or relayed with the owner's words), or for a one-line reason of its own
  within the limits: lower the effort, or raise it one step, for one dispatch. It runs `pick --use` and starts the
  agent from the line it prints. The rule lives in pr-protocol `references/models.md`, "The one rule"; every other
  copy points there. "Do not raise the effort" is gone.

### Interface

- `config.json` `compaction` section (#115): keyed by role key, `"*"` fallback; keys `compactAt`, `compactMax`,
  `autoCompact`. It merges key by key: built-in `"*"`, built-in role, repo `"*"`, repo role. No `config.local.json`
  layer, not in the role hashes, `SCHEMA` stays 1 (an older tool ignores the key). The hook reads it at every stop.
- Role keys `director` and `work-on-issue` (seats, #115). An older `lint` refuses a `config.json` that names them.
- A catalog entry may carry `contextWindow`. A compact point at or above a role model's window is a `LINT|error|`
  and a new `SETUP|compaction|note|<role>: <what>: fix config.json` line from `aos-setup.py check`. (#115)
- `AOS_AUTO_COMPACT` is deprecated: it is the `"*"` default of `autoCompact` for this release only. (#115)
- Role key `security-reader` (a read) for security review reads: per-PR security reads and the arc security round.
  A repo gives it a higher effort than `review-reader` in `config.json`. The review owner and the coordinator run
  `pick security-reader` for those reads. With no entry it takes `review-reader`'s entry (models, `differFrom`), else `"*"`. (#113)
- Role key `ruler` (a seat) and a small `pr-ruler` skill, for a seat that rules on asks from other seats. It has its
  own models and effort in `roles` and its own compact point in `compaction` (built-in `100k`). The director and the
  coordinator start a ruling seat on it (`Use the pr-ruler skill.`, `pick ruler`). pr-report counts it with the
  coordinators. (#119)
- An older checkout's `lint` refuses a `config.json` that names `security-reader`, `ruler`, `director` or
  `work-on-issue`, and an older `pick` prints a note for them. Expected while worktrees update; update a worktree
  before you lint in it. (#113, #119)
- `config.json` `tools` section (#117): `{ <name>: { "run": <command from the repo root>, "use": <one line> } }`. A
  repo entry replaces a built-in one; `null` turns one off. Top-level: an older checkout ignores it. Not in the role
  hashes. `lint` checks its shape; `aos-setup.py check` gives `SETUP|tools|note|<tool>: no file <path>: …` for a
  repo tool whose `run` names no file.
- The runbook ends in a `## TOOLS` section: `TOOLS|Run `<command> --help` once before the first use of a tool.`, then
  one `TOOL|<name>|<use>|<command>` line per tool. (#117)
- `pr-protocol/tools/read-files.py` (built-in tool `read-files`): several files, line ranges (`path:N-M`, `path:N-`)
  or regex matches (`path:/re/`, `-C N`) in one call, numbered as the Read tool numbers lines. A 25k-character cap
  (`--max-chars`); a cut ends in `TRUNCATED|<path>|next=<spec>[|then=<specs>]`. `ERROR|<path>|…` for a missing or
  binary file. Exit 0 printed (a cut too), 1 a spec failed, 2 usage. (#117)
- Every role skill has a **Turns** rule: batch independent reads in one turn; do not read a file again when it has
  not changed since the last compaction; use a TOOLS tool for a repeated task. (#117)
- pr-coordinator and pr-director get a **Messages** rule: a standing rule goes in the launch brief once, and is
  repeated only when it changes; a handoff line goes in the same tool call as the action it records (or a parallel
  call in the same turn), never in its own turn. (#118)
- `aos-models.py pick <role> --use model=<id>,effort=<e>,harness=<h>[,replace=<model>] --why "<words>"
  --source owner|owner-relayed|seat [--from <signature>] [--for dispatch|sitting|until=<time>] [--scope lane|fleet]`
  (#125). Output adds `NOTE|deviation|role=…|default=<model>:<effort>|used=<model>:<effort>|source=…[|from=…]
  [|for=…|scope=…]`, `NOTE|differ-broken|role=…|differFrom=…|pr=…|vendor=…`, and `PICK|refused|<why>` (exit 1).
  A harness with no route gives `GAP|…|ask=owner|harness=<h>`. Usage errors exit 2.
- Kept overrides (`--for sitting|until=`) live in `working.json` `overrides`, bound to `role_hash()`, per lane or
  fleet. `pick --pr N --use …` records the used route in `filled.json`. (#125)
- The pick log, `<state>/models/picks.jsonl` (gitignored): one JSON line per `pick` with `kind` `policy`,
  `fallback`, `approval` or `deviation`; a deviation adds `default`, `used`, `source`, `from`, `why`, `for`, `scope`.
  `approve` stays for `GAP|` and shares no code with `--use`. (#125)
- `aos_seats.py identity set … [--lane <lane>]`; the `IDENTITY|` lines gain `lane=<lane or ->` before `agent=`.
  `pick` finds the asking seat's lane there, else in `AOS_LANE`. (#125)
- pr-session-analyze digest, "Turn waste" (#120), per role and per seat: tool calls per turn (0, 1, 2, 3+); turns
  and tokens past `compactAt` and `compactMax` (each seat's record when it has the values it ran with, else the
  current config, and the table says which); repeated reads (the 3rd and later read of a path by one seat) and their
  top paths; messages sent per seat-hour and the share that match `AOS_DIGEST_STANDING_RULE`; the share of shell
  commands that start with `export AOS_` (#118); wakes per seat-hour and turns per wake by source (message, child
  notice, background task, other); the cost split. New optional env key `AOS_DIGEST_STANDING_RULE` (a regex).
- pr-session-analyze digest, "Deviations" (#125): recorded `pick --use` deviations from the pick log (role, PR,
  default → used, source and `from`, why, the seat's tokens), and unrecorded ones (a seat whose model or effort in
  its transcript differs from the line `pick` printed for it). The digest JSON adds `calls_per_turn`, `turn_ctx`,
  `wakes`, `wake_turns`, `sent`, `standing`, `exports`, `bash_calls` and `repeat_reads` per session.
- pr-report: the role table adds "Deviated seats · tokens"; the report JSON adds `deviations` (per role:
  `[seats, millions of tokens]`). (#125)

### Fixed

- Role attribution: a signature in a launch prompt's head sets the seat's role only when it is the seat's own: right
  after "You are", "I am" or "Sign as", or the same name and role as the first `AOS_AGENT=` in the seat's own shell
  calls. A parent's signature in a brief no longer makes the seat a coordinator. Fixed phrases ("Act as the
  implementation sub-agent", "You are pr-x") rank above signatures. pr-report and the digest use the fix. (#121)
- Identity export (#118): the mint step of each seat in its own thread said "Export it as `AOS_AGENT`" with no
  "when", and no role skill told the seat to record its identity, so seats kept an `export AOS_…` in front of every
  fleet command after #103. Each such skill now says: export only in a call that posts or writes; under T3, run
  `aos_seats.py identity set` once and leave the export out of reads; with no T3, export in every fleet command.
  Posts and writes still export under T3 (#103). No brief template carries an export line.

## v0.2.0 — 2026-12-09

### Breaking

- Config moved to `.aos-pr-skills/`: `config/pr-skills.env`, `config/pr-skills.lock`, and `state/` for what the fleet
  writes (default of `AOS_DIR`, was `.aos/`). Migration `0001-config-dir` moves it. Runtime code reads only the new
  paths. (#86)
- Skills cite repo docs as `{{AOS_DOC_<NAME>}}` tokens. The update tool renders each to the path in its key, else
  to `.aos-pr-skills/policy/<name>.md`. Migration `0002-doc-tokens` pins the old paths. (#87)
- `aos-skills-update.py` takes subcommands. The flags `--tag`, `--base`, `--check`, `--render` and `--unrender` are
  gone, with no aliases. (#88)
- `pr-protocol/references/harness.md` is gone. Its tool rules moved to the runbook pieces in `pr-protocol/runtime/`.
  The rest moved to pr-protocol `SKILL.md`. (#89)
- `AOS_HEAVY_RECIPES` is a comma-separated list of whole-suite commands, each given as its leading words
  (`make test, npm run test:all`). It was a space-separated list of `just` recipes. The default is empty. (#93)
- The skills name no consumer-repo command. `worktree-size.sh` names the repo's `AOS_PRUNE_WORKTREES_CMD` and no
  longer names a repo-specific prune command. (#93)
- Seats and reads start through `aos-models.py pick`, never by a model or harness the skill text names. With no
  `config.json`, `pick` uses the built-in policy: `@top`, `need: first`, effort `medium`; `council` and
  `security-slice` get `@top`, `need: all`, effort `high`. (#90, #91)
- With no `config.local.json`, a `need: all` read on `@top` runs on the catalog's top-tier models of the harness's
  home vendor (the own model as `PICK|self`, the others as `PICK|harness`). Seats and `need: first` reads stay
  `PICK|self`. (#91)
- The read callers no longer name model families: the review owner's readers, the coordinator's readers, the
  security fan-out, the design council and the director's readers. A director's `readers:` profile keeps only its
  purpose and keep/fresh part. (#91)
- The security review is one lead seat (`pick security-lead`), started by the director or the owner. The lead fans
  out each slice on every model `pick security-slice` prints, keeps each answer in a state file, has one second read
  check the draft, joins the answers and posts once. The two-reviewer launch, the per-reviewer files and the
  `<letter>-n` ids are gone. The pr-security "Reviewers" and pr-seats "Models and effort" sections are no longer
  read. (#91)
- The design gate sets the council size again (none, one, three); `pick council` sets only its models. Members cycle
  the `PICK|` lines when there are fewer lines than the size. (#91)
- Review reads: one tree per read (`rev-<pr>-r<n>-<k>`); with several reads only the first may fix in-round. Every
  read brief says "Read-only: change no files, post nothing". (#91)
- The test-run usage section reads only test-broker's `test-broker-usage/2` schema. It needs test-broker v2. With
  v1, it prints `No data: AOS_TEST_USAGE_CMD printed schema <name>; this digest reads test-broker-usage/2 only.`
  (#110)

### Interface

- New: `aos-skills-migrate.py [--repo|--machine]`, with `MIGRATE|applied|`, `MIGRATE|none`, `MIGRATE|refused|` and
  `MIGRATE|error|` lines. Migrations live in `pr-protocol/migrations/`. (#86)
- New `check` lines: `MIGRATE|pending|<id>|repo|…` (#86); `REF|missing|`, `TOKEN|unrendered|`, `TOKEN|stale|`,
  `TOKEN|refused|`, and `CONFLICT|path=<path> state=markers line=<n>` for a file with conflict markers; `unrender`
  refuses such a file (#87).
- New: `aos-skills-update.py plan|run|check|render|unrender|bootstrap`, and `preview|merge`, the built-in steps of
  `run`. New lines: `FROM|`, `TO|`, `CHANGELOG|`, `MIGRATION|`, `RUN|`, `STEP|`, `RESULT|`, `PREVIEW|`. (#88)
- New optional keys: `AOS_SKILLS_PREVIEW_CMD`, `AOS_SKILLS_UPDATE_CMD`, `AOS_SKILLS_VERIFY_CMD`, with `{tag}`. (#88)
- New: `CHANGELOG.md` and `MIGRATION.md` in the upstream repo root. (#88)
- New: skills name operations as `OP|<name>`. `aos-read-protocol.py` writes one runbook file per role, harness and
  runtime, and prints `RUNTIME|` first, then `ROLE|unsupported|<role>|<why>` where a runtime cannot serve a role.
  It accepts `--launched-by <role>`. `AOS_RUNTIME` and `AOS_T3` override the detection. (#89)
- New optional key `AOS_PRUNE_WORKTREES_CMD`: the repo's prune command. It takes `--dry-run`, `--root <dir>` and
  `--pr <n>`, and ends with `PRUNE-WORKTREES|pruned=<n>|kept=<n>`. (#93)
- `AOS_DONE_PRUNE` (`t3-thread.py done`): unset now means `AOS_PRUNE_WORKTREES_CMD`; set empty means none. It prints
  `PRUNE|<fields>` from the `PRUNE-WORKTREES|` line, else `PRUNE|done`. (#93)
- `AOS_MERGE_REAP` (`pr-merge-land.sh`): unset now means `AOS_PRUNE_WORKTREES_CMD --pr <n>`; set empty means none.
  Its note is `reap: <fields>`, else `reap: done`. (#93)
- New optional key `AOS_TEST_USAGE_CMD`: the pr-session-analyze test-run usage section runs it as
  `<cmd> --days <n> --repo <owner/repo>` and reads one JSON object: the fields of `test-broker-usage/2` listed in
  `run_usage.py` (#110). Unset: no section; a bad reply or another schema: `No data: …`. The section no longer calls
  `test-broker` from the PATH. (#93, #110)
- New: `pr-session-analyze/scripts/test-broker-usage.py`, the test-broker adapter for that key. It passes
  `test-broker usage --runs --json` through:
  `AOS_TEST_USAGE_CMD=".agents/skills/pr-session-analyze/scripts/test-broker-usage.py --runs"`. (#93, #110)
- New: `aos-models.py pick <role> [--pr N]`, `explain`, `approve`, `avoid`, `mark-failed`, `catalog`, `lint <draft>`
  and `save-machine <draft>`. (#90)
  - `pick` prints `PICK|t3|kind=<seat|read>|instance=<id>|model=<id>|opt.<key>=<value>…`,
    `PICK|harness|kind=<seat|read>|model=<id>|effort=<effort>|slug=<name>`,
    `PICK|self|kind=<seat|read>|effort=<effort>`,
    `NOTE|<role>: <text>` and `GAP|<role>|wanted=<model>|candidates=<a,b|none>|ask=owner`. Start one agent per `PICK|`
    line, with exactly its fields. `pick` always exits 0; exit 2 is a usage error only.
  - A value of the wrong type (`via` not a list, an unknown `effort` or `need`, a `differFrom` that names no role key,
    a harness entry's `efforts` or `slug`) gives a `NOTE|` that names the field; `pick` ignores it, or uses `first`
    and `medium`. A machine-file shape error gives `PICK|self` with a note, and `SETUP|broken` in `check`.
  - The other commands exit 1 on a refusal (`<CMD>|refused|<why>`). `approve` refuses a model that is not reachable
    or has no usable route here, and a role whose `pick` has no gap (`APPROVE|refused|no gap to approve: …`).
    `approve`, `avoid` and `mark-failed` refuse a `--until` that is not in the future (`…|refused|time <t> is in the
    past`). `save-machine` refuses an `unusable` class outside `quota`, `not-in-plan`, `bad-id`, `disabled`, and
    stamps `until` on a `quota` entry with none.
- New: `aos-setup.py check [--role <skill>] [--launched-by <role>]`. It prints one `SETUP|<state>|stop|go|note|<detail>`
  line per true state, stop states first: `ok`, `missing-machine`, `broken`, `missing-policy`, `policy-changed`,
  `stale`, `degraded`, `unknown-model`. A stop state exits 1 only in a session the owner started. (#90)
- Loader order: `RUNTIME|`, then the `MIGRATE|applied|…` lines of `aos-skills-migrate.py --machine`, then `SETUP|`,
  then any `ROLE|` line. A refused machine migration is `SETUP|broken`. A stop exits 1 unless `--launched-by` is
  given. (#90)
- New skills: `/pr-setup` (repo policy, `config.json`, by PR) and `/pr-setup-machine` (this machine,
  `config.local.json`). New reference: pr-protocol `references/models.md`. (#90)
- New files: `.aos-pr-skills/config/config.json` (committed), `.aos-pr-skills/config/config.local.json` (ignored), and
  `state/models/working.json` and `filled.json`. Tools read `config.json` and `config.local.json` from the primary
  checkout only. (#90)
- New optional keys: `AOS_APPROVAL_UNTIL` (default `24h`), `AOS_MACHINE_STALE_DAYS` (default `14`) and
  `AOS_QUOTA_RETRY` (default `24h`). (#90)
- New operations: `OP|discover` and `OP|smoke-test` (#90); `OP|start-read` in `t3.md`, with the `PICK|t3`,
  `PICK|harness` and `PICK|self` mappings (#91).
- `OP|start-read` in `t3.md` ends with `<!-- then: harness -->`: the loader adds the harness's own section after the
  T3 text, so a T3 runbook keeps the harness's read rules. (#91)
- pr-security-review (the security lead) is in the Roles table, with `OP|start-read`, `OP|message-seat` and a loader
  first action. `board.py title security --issue <n>` names its thread. (#91)
- `models.md`: run `pick` with `AOS_AGENT` and `AOS_SKILL` exported, so a read on the own model gets
  `PICK|harness`. (#91)
- `pr-sweep.sh` prints `TIME|<YYYY-MM-DDTHH:MM:SSZ>` first in each tick. A `--poll` tick prints it only with a line
  after it. `board.py sweep` and `board.py inbox` print it first. The coordinator, director and issue seat read the
  newest `TIME|` line, and do not call `date`. (#103)
- New: `aos_seats.py identity` and `aos_seats.py identity set <signature> <skill> [--replace]`, with `IDENTITY|set|`,
  `IDENTITY|skill=<s>|agent=<a>`, `IDENTITY|none`, `IDENTITY|refused|` and `IDENTITY|error|` lines (exit 0, 1, 2).
  The record serves reads only. Under T3, with both `AOS_AGENT` and `AOS_SKILL` unset, `board.py sweep|inbox|show`
  and `aos-reports.py` read both from it, `aos-models.py pick` reads only `AOS_AGENT`, and `t3-thread.py done` reads
  the role for its report check. Every post or write (`aos-tag.sh`, `aos-claim-issue.py`, `pr-merge-land.sh`, the
  other `board.py` commands) still needs both exported, as before. The record holds the harness session id: a record
  of another session, or with no session id here, is ignored. The role in the signature must be the skill.
  `t3-thread.py done` deletes the record past its report check, only when it is this session's and names that role;
  else it prints `WARN|identity record kept: <why>`. Without T3, nothing changes. (#103)
- `compact_payback.py`: `TOTAL|…|no_data=<n>` counts the compactions with no turn after them in the window. (#103)
- pr-report: eight role buckets, in order: Planner, Implementer, Reviewer, Merger, Researcher, Coordinator,
  Director, Other. The JSON `roles` and each `tok` row have eight entries (were five). New JSON key `roleCost`: cost
  per role per column. Fleet overhead is Coordinator + Director. The page has a **By role** view. (#98)
- New: `aos_transcripts.pick_role()`: one pinned role per transcript (first role skill, launch prompt, title; a
  subagent's from its parent). pr-report and pr-session-analyze both use it. Utility skills never set a role. (#98)
- pr-session-analyze digest, test-run usage section: `Runs: N (remote X, local Y, advised Z[, <other where> n]); by
  provider: <id> n, …; failed …; remote runner did not start (exit 3) …; … CPU-min; … busy hours; billed: <id> <n>
  <unit>, ….` Billed units stay per provider. New "Today, by provider (machine day meters):" lines, one per
  provider: `- <id>: <n> <unit> billed of a <n> target today; <n> h busy`. "Runs by host" reads `shards[].host`.
  Local runs group by `whereReason`, with a `whereMessage` example. The "By suite" table adds `busy h` and `billed`
  columns. The digest never prints `providers[].account`, `providers[].details` or `machine.id`. (#110)
- pr-session-analyze digest: after "Whole-suite runs", the line `Sessions with no role skill that ran a whole
  suite: N, with X of the Y whole-suite runs (role other: Z).`, and a table of those top-level sessions (session,
  id, role, whole-suite runs, weighted). "No role skill" means the transcript loaded no role skill; the role column
  is the pinned role. Its JSON adds `role_skill` per session. (#77)

### Fixed

- `compact_payback.py` no longer stops with `IndexError` on a compaction with no turn after it (two compactions in a
  row). A turn after `--until` no longer counts. (#103)
- Seats no longer reload tools after a compaction: the compaction rule, the `OP|compact` runbook sections and the
  seat hook's notice after a compaction say tools stay loaded. The hook's compact notice names the tool load only
  before the session's first compaction. (#103)
- Child seats no longer send their run-end report twice; the coordinator and the director end a turn with no tool
  call on a child notice that needs no decision. (#103)
- pr-report and pr-session-analyze: a director that runs `pr-session-report` stays a director (the role no longer
  comes from `attributionSkill` turn counts). `pr-status` no longer counts as a coordinator. Seats launched with
  their role in the prompt, and subagents of a role seat, no longer fall to Other. (#98)
