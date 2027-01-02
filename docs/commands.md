# Commands

Use the launcher `.aos/aos` in the primary checkout. This page writes `aos`.
From a linked worktree, use the launcher of the primary checkout.

- `aos --help` lists the commands. `aos pr --help` lists one group. `aos pr merge --help` lists all arguments.
- Output is short text. Add `--json` for one JSON object with `result` and `warnings`.

## Global flags

Put these flags before the command: `aos --dry-run pr merge 41`.

| Flag | Meaning |
|---|---|
| `--dry-run` | Preview changes and blockers. Send nothing. |
| `--override` | Pass a pause or merge lock for this one action. AOS records it. |
| `--operator` | Record that a human operator ran the command. It gives no extra rights. |
| `--json` | Print structured output. |

## Documents and settings

| Command | Result |
|---|---|
| `aos read SELECTOR…` | Print a file, line range, section or search result. |
| `aos read --dirs`, `--aliases`, `--references` | List document directories, aliases and a role's references. |
| `aos docs list [--verbose]` | List the repo files and headings that the settings, roles and installed skills point to, and who uses them. |
| `aos docs check` | Show only the missing and invalid ones. Exit 1 if there is one, 2 if the list is not complete. For CI. |
| `aos config` | Show the settings that this project or machine sets, below the file that sets them. It always shows where new messages are public. The last line counts the other defaults. |
| `aos config --verbose` | Show every setting, also the defaults, below its source. |
| `aos config PREFIX…` | Show every setting under a path, also the defaults. |
| `aos doctor` | Check local health. Exit 1 means at least one problem. A suggestion does not change the exit code. |

For example, `aos config runtime.roles.reviewer` shows one role and `aos config project.docs` shows the document directories.
A prefix matches whole path parts, so `runtime.roles.rev` is an error that names the nearest valid parent.
`aos config --json` always holds every setting. With a prefix, it has the same shape but holds only the selected settings
and their `sources`.

`aos read` accepts these selectors. You can pass several at once.

| Selector | Example |
|---|---|
| File from the checkout root | `docs/testing.md` |
| Lines | `docs/testing.md:10-40`, `docs/testing.md:10-` |
| Markdown section | `docs/testing.md#local-tests` |
| Search | `docs/testing.md:/timeout/` |
| Document directory | `aos:setup.md`, `pr:protocol.md`, `docs:testing.md` |
| Alias from the project settings | `@testing` |

Use `--toc` for headings, `-C N` for context lines and `--max-chars N` for the output limit (default 25000).
If the result is too long, AOS stops between documents when possible. The first line says
`Cut: more to read. The last 3 lines show the command.`
The last lines name the unread selectors and mark a partial one with `(rest)`. Run the printed
`aos read --resume` command until the notice disappears. It keeps the original selectors and options,
including `--json`. If the resume line is past the end of a shorter document, AOS tells you how to read
it again and continues with the next selector.
The `TRUNCATED` line still gives the machine cursor. JSON adds `truncated.remaining` and `truncated.command`.

## Seats

See [Seats and assignments](seats.md).

```text
seat start ROLE [--assignment ID] [--return-to @PARENT | --delegated] [--board BOARD] [--lane LANE]
seat protocol [ROLE]
seat list [--refresh] [--verbose]
seat takeover @ALIAS
seat retire [@ALIAS]
seat trace [@ALIAS | --session ID] [--from N] [--limit N] [--output]
```

### Trace a session

`aos seat trace @owner-3` shows how the newest session of a seat loaded its context and used its tools. Without an
argument it shows your own session. `--session ID` takes any Claude Code or Codex session or subagent ID, with or without a seat.

The page has three parts:

1. A header: seat, model, duration, calls by tool, output size and context size at the end.
2. Notes with call numbers: repeated reads of a file, outputs over the harness limit, `sleep` before a wait and failed calls.
3. One line per call: number, time since the start, tool, output size and command. `--output` adds one line of output.

A page has at most 12,000 characters. Its last line gives the command for the next page. `--json` returns 100 calls by default.

The command needs [`pr-telemetry`](telemetry.md#session-analysis) on `PATH`, which reads the local transcript. AOS adds the seat
and does not read transcripts itself. It sends nothing, wakes nobody and does not count as activity of the seat. It cannot show a session from another machine, or one that the harness deleted. `pr-telemetry` removes known
secret formats from the text. Read the text before you share it.

## Inbox

See [Inbox and waits](inbox.md).

```text
inbox [list] [--seat @ALIAS]
inbox read [ADDRESS | ID...] [--seat @ALIAS]
inbox --wait [--timeout DURATION] [--batch-window DURATION] [--takeover]
inbox send ADDRESS... SUBJECT [--body-file FILE] [--local | --public] [--verbose]
inbox ask ADDRESS... SUBJECT [--body-file FILE] [--local | --public] [--verbose]
inbox reply ID SUBJECT [--body-file FILE] [--local | --public]
inbox edit ID SUBJECT [--body-file FILE] [--local | --public]
inbox follow ADDRESS --until merged|closed|green|approved|changed
inbox unfollow ADDRESS
inbox attachment ID
inbox resolve SYNC_ID
ack ID…
```

When you have urgent mail, other commands print `inbox_urgent: …` on stderr.

## Reports

```text
report board:main [--verbose | --handoff]
report lane:api [--verbose]
report pr:12 | issue:12 | @owner-3
report session [--since TIME] [--until TIME]
```

| Address | Shows |
|---|---|
| Board | Priorities, lanes, assignments, controls, questions, merge lock and sync backlog |
| Lane | Current work, blockers and open items |
| PR | Head, base, reviews, tests, linked issues, readiness and merge attempts |
| Issue | State, claims, linked PRs and assignments |
| Seat | Role, work, wait state and latest activity |

Board and lane reports count healthy sources, quiet retired seats and settled writes.
They count each topic of an assignment separately. After four hours they summarize withdrawn work and
completed work with a known claimant. For a monitored open PR or issue with no pending or claimed owner
assignment, the latest completed owner assignment stays visible as `open, no owner`.

Reports summarize confirmed writes and successful retries. They also summarize rejected writes
once the issue or PR closes or the PR merges.
Quarantined writes and target mismatches stay visible. Use `--verbose` for the detailed report,
which lists up to the latest 100 writes.
JSON keeps the same detail as before.

`report session` needs [memory](memory.md).

## Board

```text
board init [BOARD]
board assign ADDRESS… --role ROLE [--from @ALIAS] [--brief TEXT] [--lane LANE]
board release ID
board complete ID
board withdraw ID --reason TEXT
board plan [CODE]
board priority ADDRESS [CODE]
board hold ADDRESS [CODE]
board defer ADDRESS [CODE] [--until CONDITION]
board pause [SCOPE] [CODE]
board drain [SCOPE] [CODE]
board resume [SCOPE] [ID] [CODE]
board decide [CODE] [--answers MESSAGE_ID]
```

`CODE` is a short public text. Put reasons in `--private TEXT`. They stay on this machine.
`SCOPE` is `board:main` or `lane:api`. `--due DURATION` sets a deadline for the ack, and
`--revise ID` replaces an earlier directive. All forms accept `--board BOARD`.

| Control | Effect |
|---|---|
| Pause | Stops claims, PR and issue changes and test publication for seats on that board or lane. Reads, messages and `board resume` still work. |
| Drain | Advice: finish current work and take no new work. |
| Hold | Advice: leave this PR or issue alone. |
| Defer | Advice: skip this item until its condition is met. |
| Priority, plan | Advice for the order of work. |

`board resume d14@3` lifts one directive. Use its current revision. `board resume lane:api` lifts the
only pause or drain in that scope.

## Issues and PRs

Write a number (`12`) or an address (`pr:org/repo#12`). Add `--board BOARD` to select a repository.
`SHA` is a full commit ID or a unique prefix of a local commit.

```text
issue list
issue view ISSUE
issue triage ISSUE --label LABEL…
issue claim ISSUE [--lane LANE]
pr create --branch BRANCH --title TITLE [--draft] [--base BASE] [--body TEXT] [--lane LANE]
pr claim PR [--lane LANE]
pr link-issues PR ISSUE…
pr ready PR [--head SHA]
pr diff PR
pr tests PR
pr tests publish PR --verified [--head SHA] [--suite NAME]… [--days N]
pr tests publish PR --state success|failure|pending|error [--head SHA] [--context NAME] [--description TEXT]
pr review PR --body TEXT [--head SHA] [--approve-comment]
pr approve PR [--body TEXT] [--head SHA]
pr request-changes PR --body TEXT [--head SHA]
pr merge PR [--head SHA] [--target BRANCH] [--method merge|squash|rebase]
pr export PR
```

- `--base` defaults to `main` and `--method` to `merge`.
- Always give `--head` for reviews and merges. AOS refuses if the PR has another head.
- `pr request-changes` publishes a review comment if your account opened the PR. `--dry-run` names the form it will use,
  or says that the PR author is unknown. See [Accounts](github.md#accounts).
- When the head has no test evidence and automatic publication is off, `pr ready` suggests `pr tests publish` with the PR and head.
  Add `--verified` for test-broker or `--state` with the test result for a manual report.
- `pr merge` warns about open change requests first, then about missing reviews, tests or readiness. It does not
  block. Use GitHub branch protection for rules that must hold.
- One merge at a time runs per board. A second merge returns `MERGE_LOCKED`.
- GitHub can change the target branch between the check and the merge. AOS reports a difference.
- The poll also records a merge that somebody made without AOS, and each PR that came in with a merge train. See [Merges](telemetry.md#merges).
- To check an uncertain change, replace all arguments with `--inspect ATTEMPT`. See
  [Other changes cannot wait](github.md#other-changes-cannot-wait).
- `pr tests` shows the failed jobs. It never starts CI.

## Memory

`memory list`, `memory read`, `memory write` and `memory delete` are described in [Memory](memory.md).

## History and logs

`events read`, `events status`, `events log`, `events summary` and `events export` are described in
[Logs, history and telemetry](telemetry.md).

## Setup

| Command | Effect |
|---|---|
| `aos project init [--exact] [--id ID] [--name NAME] [--alias ALIAS]` | Register this checkout. Use `--id` only for a new project. A new pin defaults to the series. Use `--exact` for one release. |
| `aos project restore BUNDLE DESTINATION [--ledger PROJECT_DIR]` | Rebuild a stopped project from a [backup](operations.md#restore). |
| `aos setup fork [DIR] [--from VERSION]` | [Clone a release](../guides/fork.md) for a local fix. |
| `aos setup fork apply [--dry-run]` | Run the clone’s committed revision in this checkout. |
| `aos setup fork drop` | Restore the project pin and keep the clone. |
| `aos setup install [TAG]` | Install a version on this machine. Change no checkout. |
| `aos setup update [TAG]` | Select a patch for every project on this machine that pins the series. For an exact pin, update the primary checkout’s pin and launcher. |
| `aos setup skills install [TAG]`, `aos setup skills update [TAG]` | Copy the skills of a version. The default is the selected patch or exact pin. |
| `aos setup list` | Show installed versions and the checkouts that use them. |
| `aos setup prune` | Remove versions that nothing uses. Try `--dry-run` first. |
| `aos setup steering` | Propose a role reading setup. Change nothing. |

Without `TAG`, a series update selects the newest stable release in that series. Install and exact pin updates
default to the latest GitHub release. Use `aos setup update --dry-run` to see which projects would change.

## T3 Code

`aos t3 status` and `aos t3 mcp enable|pair|disable` are described in [T3 Code](t3.md).

## Several machines

[Several machines](multi-machine.md) explains when and in which order to use these commands.

| Command | Where | Effect |
|---|---|---|
| `aos serve enable [--port N]`, `aos serve disable` | Hub | Install the service with the saved port unless specified. Disabling removes it, cancels waits and reads, and lets writes finish. |
| `aos serve status` | Hub | Show the address, bind error, machines, running commands and refused projects. |
| `aos serve add MACHINE [--new-token]` | Hub, in a checkout | Allow a machine for this project. Print its token the first time. |
| `aos serve remove MACHINE [--project ID]` | Hub | Stop new calls and drain writes. Remove only if no seat is active in the selected projects. |
| `aos link enable URL --token -` | Spoke, in a checkout | Connect to the hub. Read the token from standard input. |
| `aos link disable` | Spoke | Remove the service and token once the queue is empty and void copies have been reported. |
| `aos link status` | Spoke | Show the link, queue, T3 copies, void reports and results of uncertain calls. |
| `aos link drop ID` | Spoke | Delete one queued item if the link can prove it never ran. |

`--dry-run` works with `enable` and `add`.

## Git and gh

`aos git …` and `aos gh …` run the native tool with the same arguments. AOS does not record them.
They work even when AOS state is broken.

## Exit codes

A failed command prints a message, a `next` command and one JSON line on stderr.

| Exit | Code | What to do |
|---|---|---|
| 0 | `OK`, `QUEUED` | Nothing. A comment can still be `queued`. On a spoke, `QUEUED` means that the link saved your message for the hub. |
| 1 | `UNHEALTHY` | Read the problems from `aos doctor`. |
| 2 | `USAGE`, `CONFIG`, `AMBIGUOUS`, `NOT_FOUND` | Correct the arguments, settings, address or ID. |
| 3 | `CONFLICT`, `SUPERSEDED`, `ALREADY_CLAIMED` | Read the current revision or claimant. |
| 4 | `FENCED`, `ALREADY_WAITING` | Another session has the seat or the wait. See [Take over a seat](seats.md#take-over-a-seat). |
| 5 | `MERGE_LOCKED` | Wait for the other merge, or inspect its holder. |
| 6 | `PAUSED` | Read the pause. Resume it or ask the user before you override. |
| 7 | `UNCERTAIN`, `REJECTED`, `UNSUPPORTED`, `UNAVAILABLE` | Inspect the attempt or fix the cause. For `UNCERTAIN` on a spoke, do not repeat the write. Check `aos link status`. |
| 74 | `STATE_FULL`, `STORAGE` | Free disk space or repair the named path. |
| 75 | `STATE_BUSY`, `BUDGET` | Try again. The machine is busy. A `BUDGET` with a `bound` value is a size limit: make the request smaller. |

`--override` cannot pass a fence, a stale revision, a head mismatch or an uncertain earlier attempt.
