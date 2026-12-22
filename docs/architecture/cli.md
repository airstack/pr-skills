# One dispatcher for agents and operators

[Architecture](README.md) · M1–M5

## What to type

Use the checkout launcher `.aos/aos`, abbreviated `aos` here.
Use `aos pr --help` for the noun and `aos pr merge --help` for the full
argument grammar. Unknown paths show available commands.
Give an important state change its own verb. Help for each noun points to
the relevant report, for example `Report: aos report pr:<N>`. Hard cutover.
No aliases for `aos wait`, `watch` or `message`.

Use `aos read --dirs` and `aos read --aliases` to discover guides. A bare prefix
lists a directory. Pass files, line ranges, Markdown fragments or regular
expressions together. Use `--toc` to find headings, `-C` for match context and
`--max-chars` for the output budget. Follow the printed selector or repeat the
batch with `--resume INDEX:LINE`. Reads run before seat and state setup.
See the [reader spec](../specs/2026-12-21-aos-read.md).

| Phase | Command after `aos` | Result |
|---|---|---|
| M1 | `read SELECTOR…` | Read numbered excerpts, outlines or directory listings. |
| M1 | `config` | Show project, runtime and machine settings with each value’s source. |
| M1 | `events read`, `events status` | Page retained history, show losses, gaps and coverage. |
| M1 | `events log [--seat @x] [--call ID] [--since SECONDS] [--level LEVEL] [--limit N]` | Newest diagnostics first. Use Unix seconds, an exact level and 1–256 rows (default 100). Add `--json` for all fields. |
| M1 | `inbox attachment <id>` | Print verified attachment bytes without identifying a harness or binding a seat. JSON returns `id`, `size`, `sha256` and `base64`. |
| M1 | `git …`, `gh …` | Native passthrough before managed startup. Preserve arguments, streams and exit status. |
| M2 | `seat start <role> [--assignment a81] [--return-to @parent]`, `seat start <role> --delegated` | Resume or start with the installed protocol. Omit `--assignment` if the parent named by `--return-to` holds that claim. Shared-session delegation prints protocol only. Both reviewer roles need separate sessions. |
| M2 | `seat protocol`, `seat takeover @alias`, `seat list [--refresh]`, `seat retire [@alias]` | Self-retirement requires completing or releasing claims first. Retirement by alias releases claims and names their IDs in the retired seat’s `FENCED` message. |
| M2 | `inbox [list]`, `inbox read [addr]` or `inbox read [id]`, either with `--seat @x` | Compact list or full bodies. Inspection never acknowledges or sends. |
| M2 | `inbox --wait [--timeout D] [--batch-window D] [--takeover]` | One background wait for the full compact view. |
| M2 | `inbox send ADDR SUBJECT`, `inbox ask ADDR SUBJECT`, `inbox reply ID SUBJECT` | Post with optional `--body-file` and applicable privacy choice. |
| M2 | `inbox follow ADDR --until CONDITION`, `inbox unfollow ADDR`, `ack ID…` | Subscribe, stop or acknowledge explicitly. |
| M2 | `board assign ADDR… --role ROLE [--from SEAT] [--brief TEXT]`, `board release ID`, `board complete ID` | Create, transfer, release or finish one assignment. |
| M3 | `report <address>` | Read the sections for one address, unsynced backlog size and stuck items. |
| M3 | `issue list`, `issue view`, `issue triage`, `issue claim` | Find, inspect, classify and take issue work. |
| M3–M4 | `pr create`, `pr claim`, `pr ready`, `pr link-issues` | Open a PR, claim it, record readiness and connect issue evidence. |
| M3–M4 | `pr diff`, `pr tests`, `pr tests publish`, `pr export` | Inspect changes and test evidence, publish through test-broker or export the former HTML PR report. |
| M4 | `pr review`, `pr approve`, `pr request-changes`, `pr merge` | Record review and verdicts against the observed head. Submit one pinned merge. |
| M4 | `board init`, `board plan`, `board priority`, `board defer` | Establish a board, plan, set priority or defer with a follow. |
| M4 | `board hold`, `board pause`, `board drain`, `board resume`, `board decide [--answers ID]` | Publish scoped controls, resume explicitly or record a binding decision. |

### Check local health

Use `aos doctor` to answer “Is AOS healthy here?” It checks the launcher,
pin, config, store, backups, sweeps, maintenance failures, history, outbox,
attempts, harness transport and unreachable seats. It is read-only and has
no `--fix` option. It works before seat binding, even when
project resolution fails. It reads local state and cached T3 observations.
It never refreshes threads, wakes agents, runs duties or contacts the network.
Use `aos t3 status --check` separately for a live transport check.

Exit 0 means no problems detected. Exit 1 means at least one problem.
Each problem includes a `next` command. With `--json`, read `result.problems`
and the available sections of `result`. A failed config check names its layer.
Compatible version differences are informational. Missing or incompatible
installed versions need attention.

State bytes include the WAL. Last write is Unix time. Sweep and backup ages
are seconds against the machine policy. An overdue task counts as a problem
only if state was written after its deadline. Copies are counted by inventory,
without verifying contents. History shows retained sequences, the high-water
mark, interior gaps, losses and recorded maintenance failures. A trailing
gap can reflect pending history writes and does not trigger a problem.

A queued delivery alone is normal. Stuck deliveries and
uncertain or expired attempts need inspection.

Only seat problems appear, each with a next command. These include deaf or
stranded seats, dormant seats with open work and stale or expired waits.

Use `aos report <address>` and `aos seat list` to see what the fleet is
doing. Any future `status` command belongs with those work views.

### Manage installations

An installed `aos` launcher dispatches these commands before project
registration and seat resolution. Each accepts `--dry-run` and `--json`.
Tags are released versions such as `v0.10.0`. An exact pin such as `0.10.0`
also selects that tag.

The gitignored `.aos/aos` runs one installed version. Bootstrap, project
init and setup update write the launcher and pin. After a pull or revert,
run `aos setup update X` with the new pin X, even if X is already installed.

Before validating other project settings, the CLI compares the `aos` pin
with its own version. Different versions in the same major series warn and
continue, including prereleases. For 0.x the minor must also match. Other
series stop with the update command. A missing or invalid pin needs repair.
Project init can create a missing pin.

| Command | Effect |
|---|---|
| `aos setup install [TAG]` | Precompile and publish a machine version once. Omit TAG for GitHub’s latest release. |
| `aos setup update [TAG]` | Install if needed and update the primary checkout’s pin and launcher. Omit TAG for the latest release. |
| `aos setup list` | Show versions, release commits, running versions and current pins. A path identifies a checkout awaiting a project ID. |
| `aos setup prune` | Remove versions with no pin, generated launcher or active process. Preview with `--dry-run`. |
| `aos setup skills install [TAG]`, `aos setup skills update [TAG]` | Copy tagged pr-* skills, defaulting to the checkout pin. Keep the Claude link. Report all conflicting files before writing. |

Bootstrap and explicit installation compare the tag’s commit with the
installed marker. A moved tag leaves the existing installation intact
and reports both commits. Prune also cleans up interrupted removals
and installs. If a launcher differs from the generated script, prune warns
and still protects the checkout’s valid pin.

`aos project init --id <id> [--name NAME] [--alias ALIAS]` creates missing
settings and the checkout launcher. Run it without `--id` to register an
existing clone. Setup update and seat start report a mismatch as
`skills <x> · runtime <y> · aos setup skills update`. In JSON this line
appears in `warnings`.

### T3 machine commands

- `aos t3 status` shows the transport choice, endpoint, CLI environment,
  grant, expiry and health. Add `--check` to time a live read on each path.
- `aos t3 mcp enable` pairs and verifies before enabling MCP. Options include
  `--url URL`, `--access LEVEL` and `--pairing auto|manual`. Manual pairing
  requires `--code -` and reads the code from stdin.
- `aos t3 mcp pair` replaces the sign-in using the saved settings. Use
  `--code -` for a manual sign-in.
- `aos t3 mcp disable` turns off MCP, attempts revocation and removes the
  credential. Follow the warning in T3 if revocation fails.

The catalog dispatches these [early commands](t3-mcp-transport.md#commands)
before starting a project host. They can read project settings when
available and work outside a checkout or with invalid project config.
They skip state access, identity, seat binding, hooks and duties. The
usual `--json` envelope applies. A dry run performs no writes or pairing.

### Refresh seat status

`aos seat list` reads cached evidence. A thread route appears as
`thread:<provider>:<thread ID>`. With `--json`, the result is an array of
seats with separate `provider` and `thread` fields. Both are null for a
seat without a thread.

Use `aos seat list --refresh` to
request one detached [thread refresh](extensions.md#harness-thread-evidence)
even during poll backoff. It prints the current roster immediately. Check
`aos seat list` again after a few seconds. Allow up to 45 seconds for a
slow batch. Repeat the request for remaining seats if no listener is running.

The request respects the listener grace period (120 seconds since the
seat’s last activity by default), live waits and a refresh already in progress.
A worker starts only if at least one eligible seat has a locally available
provider. A dry run starts no worker. Writes and `inbox --wait` also run scheduled
duties. Waiting at a shell prompt alone starts no new duty.

### Reserved commands

Reserve `aos sync` for later. Possible uses include `aos sync --dry-run` to
show the backlog and on-demand plugin sync. Neither ships in 0.10.

Native tails are opaque. Managed flags never rewrite them. AOS cannot track
intent for arbitrary native mutations. For managed calls parse once, resolve
[config](config.md), seat and selected adapters, then run advisory before and
after hooks around one handler. No network call inside a state transaction.

### Global flags · M1

| Flag | Meaning |
|---|---|
| `--operator` | Provenance label for a human operator. It grants no authority or bypass. A seat still identifies the actor. |
| `--override` | Plain flag. Proceed through applicable communication locks and pauses. Record command path and each bypassed scope, holder and generation in state as `control.overridden`. No reason argument or prompt. |
| `--dry-run` | Preview changes, conflicts and intended overrides. Write nothing except the first auto-created seat row if needed. No file publication, duty, wait, remote mutation, history, receipt or bypass. Wins over `--override`. |

## Three calls · M2–M3

**Read** `aos report lane:x`. Normalize to `lane:main/x`. Run the registered
lane contributors on one read-only snapshot, close it, run after advice and
render the sections with freshness. No refresh, ack, notification delivery,
backlog write or message send. If a backlog has no live helper, the host
replaces it separately after the snapshot closes. A missing store reports
the expected path.

**Write** `aos inbox send pr:12 "Ready for review"`. Resolve visibility and
backing caps. Publish files. Under the writer lock resolve topic, followers
and assignments. Save `m91`, obligations and a pinned mirror. Start its first
attempt if time allows. Commit and signal. Make one foreground call within
the deadline. Save proof separately. Start a detached helper if work remains.
Print `m91 · saved · GitHub #12 confirmed` and the link, or `queued` or
`uncertain` with the sync ID and next action.
Write history after commit without delaying or changing this result.

**Wait** `aos inbox --wait`. Apply caps, check the instance, acquire the
wait and rescan around hint registration. Advance due duties between counter
reads. Replace a missing helper for pending sync. Never send from a wait.
Check the page and generations at release. Print the [full view](inbox.md)
or a fenced handoff. Wait completion never acknowledges mail.

### Report sections · M3

The report plugin owns order, budget, headline and coverage. Each contributor
returns a named section for one address kind. Print named gaps on missing
or failed sections. Read-only output never consumes an alert.

| Address | Sections |
|---|---|
| Board | Priorities, lanes, assignments and claims, decisions, controls, open questions, board lock and in-flight merges on other boards |
| Lane | Scope, responsibilities, current work, blocked items, deferrals and obligations |
| PR | Destination and head, target, review and independence evidence, tests, issue links, readiness, merge attempt and risks |
| Issue | Tracker state, triage, claims, linked PRs and remaining assignments |
| Seat | Role, scope, open work, duplicate notices, wait state, latest activity and handoff |

Show the project’s **unsynced backlog** size and list stuck items with sync
ID, destination, age, attempts and reason. Include source health, history
gaps and uncertain foreground attempts separately. Optionally show the
expired count. Distinguish busy, deaf and source-down.
Show `open work, no waiter`. Stale evidence is a warning. Credentials and
destination policy still apply.

```text
Unsynced backlog  3 messages · 1 stuck
sync92ab  pr:12  2h old  5 attempts  stuck · retry limit reached
```

## From issue to merge · M4

Triage and claim the issue. Assign work if useful. Start the owner with the
assignment ID. Create a PR and link issues. Read the diff and tests. Publish
test-broker evidence against the observed head. A review or verdict wakes
the owner even when the head stays unchanged. A new head makes prior evidence
historical. Show missing review, test and independence evidence and let the
agent decide. Readiness and priority guide automation. No designated merger,
grant, queue admission, parent or role check controls an explicit request.

Pin the reviewed revision with `aos pr merge 41 --head SHA` using the full
40-character SHA or a unique local commit prefix. Without that flag the merge uses the current preflight
head. A change since recorded evidence warns and recomputes missing review,
test and readiness evidence for the observed head. A mismatch between the
expected and observed target is an event and a report warning.

### Review and merge evidence

`issue view` returns the body and up to 24 comments, each limited to 2048 characters.
The `more` field gives the command for a complete read. Reuse a claimed issue's lane
when opening or claiming its PR. Linking issues also copies known lanes on the selected board.

A follow receipt reads `local · following <topic> until <condition>`.
It confirms registration. The condition can still be pending.

The verdict notice is the reviewer's report. Only additional context needs a separate message.
Current-head verdicts go to PR and linked-issue owners, the creator, followers
and the local reviewer's parent once per seat, excluding the actor.
[Follow conditions](inbox.md#follow-a-topic) determine which verdicts wake
a follower. A confirmed conflict wakes without ending a merge follow. Native approval ends
an `approved` follow. For `green`, each observed check context must be
`success`, `skipped` or `neutral`. Cancelled and stale runs warn as failures.
A pending test publication leaves follows open and sends no notices.
Remote checks are evaluated after the last page of the bounded scan.
Retired seats receive no verdict notices. Completing the assignment ends
the creator's implicit interest unless another claim still applies.
Neither condition overwrites the PR lifecycle state.

For `pr approve`, compare the acting GitHub login with the PR author from
a poll or confirmed creation. A match returns `REJECTED` locally and suggests
`pr review --approve-comment`. If the author is unknown, check the PR during
normal preflight before creating an attempt. A role alone says nothing about authorship.

Use the latest decisive verdict per reviewer. Ordinary comments and
`--approve-comment` sign-offs do not satisfy required native approvals.
A comment sign-off from a seat that does not own the PR is independent
review evidence. A later plain comment from that seat voids its sign-off.
A reader's review verdict also reaches the seat it returns to. Check
results reach owners and followers only, not the publisher's supervisor.
Review receipts include the head, verdict and URL. A repeated approval by
the same seat on the same head reuses the receipt after GitHub confirms
the review is still active. A dismissal permits a new submission. A comment
sign-off replaces the reader's own request for changes and identifies the
reader in the warning about missing native approval.
Changes requested, failed checks, linked holds and missing evidence advise the caller.
Without an explicit head, a preview names the last locally observed head or reports it unknown.

Polling compares the base branch name against the head SHA and records
the live tip from the response. The cursor caches the comparison for an
hour or until the head, target or reported base SHA changes. The
up-to-date setting is cached separately for an hour per target. A lagging head warns when the
up-to-date rule is disabled or unknown. A matching open lower PR in the
snapshot identifies a stack ancestry break. Recheck after a base move.
A preflight GET may repeat once after HTTP 5xx within its deadline.
The final refresh shares the reservation deadline. An exhausted read returns
`UNAVAILABLE` before dispatch. After confirmation and lock release, read linked
issues immediately, then wait one and two seconds between reads of open
issues. All reads share a five-second limit. The receipt distinguishes closed, open and unknown.
A link states an association only. No issue is closed by these reads.

### Foreground actions only

Only PR and issue comment mirrors and chat posts may enter the [sync
backlog](sync.md). Run all other external changes in the requesting command.
This includes PR creation, issue changes, reviews, test publication and merges.
If GitHub is unavailable before submission, fail clearly and queue nothing.
If the response is lost, show the uncertain attempt. Inspection can establish
what happened. It can never retry the action. Use the command again with
`--inspect ATTEMPT` in place of the original arguments. A pending review
or status concerns only its original head. A matching retry shows the
inspection command. An inspection duty backs off from 30 seconds to an
hour and alternates with polling.

```text
$ aos pr merge 41
GitHub unavailable. Merge of pr:41 was not submitted. Nothing queued.
```

### Controls

| Kind | Commands that check it | Scope and behavior | `--override` |
|---|---|---|---|
| Merge lock | `pr merge` | Every caller on that board, including an unbound seat. Stop on another holder. | Yes, for a distinct attempt only |
| Pause | Bound work starts and claims, `pr` and `issue` mutations and `pr tests publish` | Only seats bound to the paused board or lane in that fleet. Stop affected work. Keep communication, reports, wait, recovery and resume available. | Yes, for that action |
| Hold | Plan, ready, merge and relevant report | Flag the named work. Automation defers. Manual action gets advice. | Unnecessary |
| Drain | Plan, assign, claims and relevant report | Recommend finishing current work and taking no new work. | Unnecessary |
| Execution fence, stale revision, expired claim, uncertain prior attempt for the same action or head mismatch | Every affected write | Correctness checks. Inspect, refresh or take over as applicable. | Never |

A pause leaves other boards, other fleets and unbound seats alone.
A lane pause also leaves other lanes on the same board alone.
Plain `seat start ROLE` remains available for recovery. Starting with
`--assignment` checks the pause. A dry run lists applicable blockers even
without `--override`. The ready command checks the pause before contacting GitHub.
AOS commits each revision with its delivery cursor, then sends
[scoped notices](inbox.md#what-stays-open--m2-m4) in pages.
Resume changes the control explicitly. Ack never changes it. An override cannot
replay a holder's attempt or clear its lock. Never infer a standing bypass
for future actions.

### Board merge lock lifecycle

1. Resolve one board and immutable forge resource, PR ID, expected target,
   full head SHA and method. Reserve one lock per `(project, board)` with
   holder, generation and expiry. A fence or expiry **before dispatch start**
   releases this reservation. Another board may proceed independently.
2. Refresh candidate facts immediately before dispatch. Abort on observed
   target, identity or head change. Recheck the reservation in the transaction
   that starts the foreground attempt. Save its ID and observed lock
   generation. With override, retain the original holder and separately
   track the bypassing attempt. If the holder has already finished by
   dispatch, the new attempt acquires the free lock.
3. Once dispatch may have started, expiry or fence permits **inspection only**
   of that attempt. Show its ID and the lock in the PR report. SQLite cannot
   cancel HTTP. Releasing or overriding another lock never authorizes a retry.
4. Release on any final outcome of the holder's attempt, including confirmed,
   rejected or proven absent. Compare lock generation and attempt so a late
   result never releases a successor. A fresh merge after absence requires
   another explicit foreground request.

**Head guarantee.** Submit the exact full SHA as an atomic destination
precondition. Unsupported if the provider cannot enforce it. Never substitute
a newer head.

**Target risk.** GitHub offers no atomic target precondition for this merge.
A preflight detects an already changed target. Retargeting or base movement
between refresh and acceptance remains possible. Report expected and observed
target, resulting commit and any discrepancy. Other boards and outside
writers can target the same branch. Rely on destination protections for
stronger ordering. Board scope is fixed for 0.10.

```text
$ aos pr merge 41
merge lock held by @merger-402 on board:main for pr:39 · uncertain merge7/1
Check aos report pr:39 or rerun the distinct merge with --override
$ aos --override pr merge 41
Override recorded. Merged pr:41.
```

With open urgent mail, seat commands append `inbox_urgent: DM m71 · run aos inbox to read`
to stderr. With `--json`, success and error envelopes carry the string as a
top-level `inbox_urgent` field. Inbox commands, inspections, `seat start ROLE --delegated`,
workers and commands without a seat skip it. See [runtime settings](config.md).

## Error contract · Proposed M1–M4

Return stable fields alongside readable stderr. All managed failures include
`code`, `exit`, `command`, `message` and `next`. Lock and pause errors also
include `kind`, `scope`, `holder`, `generation`, `subject`, `attempt`,
`status` and `override_allowed`. Use null for a missing attempt. Include
all blockers when several apply. A saved local action retains its ID even
if publication failed.

| Exit | Code | Recovery |
|---|---|---|
| 0 | `OK` | Includes a saved message explicitly marked queued for sync. |
| 1 | `UNHEALTHY` | Inspect the problems reported by `aos doctor`. |
| 2 | `USAGE`, `CONFIG`, `AMBIGUOUS` | Correct input, settings or destination. |
| 3 | `CONFLICT`, `SUPERSEDED`, `ALREADY_CLAIMED` | Show current revision, successful partial acks or claimant. |
| 4 | `FENCED`, `ALREADY_WAITING` | Handoff or explicit takeover. |
| 5 | `MERGE_LOCKED` | Inspect the holder or override a different action. |
| 6 | `PAUSED` | Show pause and scope. Resume or explicitly override. |
| 7 | `UNCERTAIN`, `REJECTED`, `UNSUPPORTED`, `UNAVAILABLE` | Show destination, attempt and evidence if present. Explain a missing capability or outage. A failed foreground action is never queued. |
| 74 | `STATE_FULL`, `STORAGE` | Report path, saved status and recoverable input. |
| 75 | `STATE_BUSY`, `BUDGET` | Report elapsed time and retry guidance. |

```json
{"code":"PAUSED","exit":6,"command":"pr ready","kind":"pause","scope":"board:main","holder":"@director-2","generation":8,"subject":"d14@3","attempt":null,"status":"active","override_allowed":true,"message":"Board paused by @director-2","next":"aos --override pr ready 41"}
```


## Setup and exact arguments

`aos --version` reads the installed tag before project startup.
`aos project init [--id ID] [--name NAME] [--alias ALIAS]` registers the
primary config. With `--id`, create missing project and runtime files.
Reuse the machine alias or prompt on first registration. See
[offline restore](storage.md#offline-operator-procedure) for
`aos project restore BUNDLE DESTINATION [--ledger STOPPED_PROJECT]`.

`aos config` prints a table of values and sources. `--json` wraps structured
output in the managed response with `result` and `warnings`. Seat start
reads the installed shared protocol and role guidance. Use a role from an
installed skill, runtime roles or project routing. Unknown names and
`pr-` skill names produce a usage error with the valid roles. `seat start ROLE --delegated` prints guidance without a new seat. The child shares the parent’s seat and must not retire it. Both reviewer roles return `USAGE` with this flag.

### PRs and issues

Each form below follows `aos` and accepts `[--board BOARD]`. PR and ISSUE
mean a decimal number or a typed address like `pr:12`, `issue:5`,
`pr:org/repo#12` or `issue:org/repo#5`. Use a qualified address when
several repos are configured. SHA accepts 40 lowercase hex digits or a unique local commit prefix of at least four digits.
An omitted head is observed during preflight.

`issue list` names the board and repository. It shows the listed and total
open issue counts. GitHub returns up to ten pages of 100 issues, oldest first.
A changed count, read limit or interrupted scan marks the list partial.
Use the printed `gh` command to check the full list. JSON includes `repo`,
`board`, `listed`, `total`, `complete`, `issues` and, for partial lists, `next`.

```text
issue list
issue view ISSUE
issue triage ISSUE --label LABEL [--label LABEL ...]
issue claim ISSUE [--lane LANE]
pr create [--draft] --branch BRANCH --title TITLE [--base BASE] [--body TEXT] [--lane LANE]
pr claim PR [--lane LANE]
pr ready PR [--head SHA]
pr link-issues PR ISSUE [ISSUE ...]
pr diff PR
pr tests PR
pr tests publish PR --state STATE [--head SHA] [--context NAME] [--description TEXT]
pr tests publish PR --verified [--head SHA] [--suite NAME]... [--days N]
pr export PR
pr review PR --body TEXT [--head SHA] [--approve-comment]
pr approve PR [--body TEXT] [--head SHA]
pr request-changes PR --body TEXT [--head SHA]
pr merge PR [--head SHA] [--target BRANCH] [--method METHOD]
```

STATE accepts `success`, `failure`, `pending` or `error`. METHOD accepts
`merge` (default), `squash` or `rebase`. Creation defaults to base `main`.
Use `pr create --draft` to defer review. `pr ready` marks the GitHub draft
ready and records readiness for the pinned head. If the head moves, check
the new head before you mark it ready.

Use `--state` for a manual status (default `aos/manual`). Only `--verified`
can publish `test-broker/` contexts. It reads completed whole-suite runs
for the head. Repeat `--suite` to select suites. The history window is
1–366 UTC days including today (default 7). Neither mode starts tests.
The runtime setting `test_broker.backfill` defaults to false. When enabled,
a fresh confirmed non-draft create, ready, approval or request for changes
triggers verified publication. Warnings preserve the primary result.

For `issue triage`, `pr create`, `pr ready`, `pr tests publish`, `pr review`,
`pr approve`, `pr request-changes` and `pr merge`, replace **all** action
arguments with `--inspect ATTEMPT` to inspect without sending. Review
count and independence are advisory for readiness and merge.

The PR report and merge preview compare local issue links with GitHub closing
references at the observed head. Check the age and target before you merge.
Only merges into the default branch trigger closure. The merge receipt lists
`closing` (null if unknown) and observed states in `issues`. Only linked issues update assignments.

### Boards

```text
board init [BOARD] [--board BOARD]
board assign ADDR [ADDR ...] --role ROLE [--from SEAT] [--brief TEXT] [--board BOARD] [--lane LANE]
board release ASSIGNMENT
board complete ASSIGNMENT
board plan [CODE] [--lane LANE] [--revise ID]
board priority ADDR [CODE] [--lane LANE] [--revise ID]
board hold ADDR [CODE] [--lane LANE] [--revise ID]
board pause [SCOPE] [CODE] [--revise ID]
board drain [SCOPE] [CODE] [--revise ID]
board resume [SCOPE] ID [CODE]
board resume SCOPE [CODE]
board decide [CODE] [--answers MESSAGE] [--lane LANE] [--revise ID]
board defer ADDR [CODE] [--until CONDITION] [--lane LANE] [--revise ID]
```

A second decision on the same question revision returns `CONFLICT`.
Use `board decide CODE --revise dN@R` to replace the decision. The wake
names the question and its revision.

SCOPE accepts `board:main`, `lane:x` or `lane:main/x`. A lane pause or
drain applies to seats bound to that lane. To resume by scope, there must
be exactly one active pause or drain there. If both exist, specify the
pinned ID. A supplied scope must match the pinned control.
`board resume dN@R` also lifts a hold, deferral or priority. Lifting a
deferral ends only its own follow. The revision is required even for
the directive's author.

Every directive from `plan` through `defer`, including `resume`, also accepts
`[--board BOARD] [--private TEXT] [--due DURATION]`. ID is a pinned
directive like `d4@1`. CONDITION accepts `changed` (default), `approved`,
`green`, `merged` or `closed`. Use an address for ADDR, such as `pr:12`.
Assign one lane with `board assign lane:x --role coordinator --brief "Cover x"`
or one or more PR and issue addresses. `--from` takes a seat alias.

### Resolve a stuck delivery

Check the report and remote object first. Use `aos --operator inbox resolve ID`
to close a stuck or quarantined message sync ID, even when it has no
attempt. This also releases an uncertain foreground attempt by its ID once
the sender has stopped. It records `sync.resolved`, preserves evidence and
makes no claim of remote success. Nothing is resent. Any further action
requires a new explicit command. The operator flag records provenance.

### Selecting a board for a PR or issue

Use `--board api` to resolve a number in that board's repository.
Without a board, qualify numbers in multi-repository projects, for example
`pr:acme/api#5`. The default board wins if it tracks that repository.
Otherwise the command uses the sole matching board or asks you to select
one. An explicit board must match every PR or issue in an assignment.

### PR diff coverage

`aos pr diff <n>` names the base and head. Read the footer for file counts,
omitted patches and the Git commands for the full diff. A change to either
commit during the read causes a conflict. Run the command again.

### Review and test evidence

The PR report groups reviews by role at the current head. It shows missing roles and
marks earlier verdicts as historical. A shared GitHub account cannot identify one role.
The Tests block lists checks and commit statuses. Compare the live base with the base
at each run. A scanning or partial feed can omit results. These facts are advisory.

### Failed jobs

`aos pr tests <n>` adds live details for up to five failed Actions jobs on
the snapshot head. Check the event coverage, run attempt and failed steps.
If details are unavailable, use the printed GitHub CLI command to read the log.
The command never reruns CI.
