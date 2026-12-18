# Implement scoped work in the installed AOS runtime

**Status:** Accepted

**Issues:** #326 (tracking).

**Tag:** v0.9.0-rc.12

## Summary

Implement the [accepted workflow](2026-12-17-scoped-work.md) on main at
`6257fe9`. Its sections and design tests are normative throughout this plan.
Keep one distribution. Give ordinary issue and PR work an entry point independent
of fleet enrollment. Build the fleet view from the same observations and decisions
an individual owner sees. The earlier 92 versus 23 tool calls on small tasks are
a warning about supervision overhead, not a matched benchmark.

RC12 is the first candidate target. Use successive immutable candidates for fixes.
Keep #326 open through the measured rollout. This plan leaves the accepted design
intact and replaces only the implementation of the default agent workflow.
No stable tag or production cutover follows automatically.

## 1. Dispatch before workspace admission

Keep package preparation, runtime selection and integrity checks, the installed
shim, Python isolation, SDK, setup and diagnostic tools. Change both
`scripts/launcher.py` and the runtime entry point. Today the launcher scans
arguments for identity options and the CLI selects extensions and inspects
enrollment before invoking most handlers. Wrapping those handlers in a shorter
script would retain their refusals and often their repeated forge reads.

Extend the route table in `aos/routes.py` and `aos/catalog.py` for launcher classification, runtime dispatch,
help and installed command tests. Generate the launcher subset at packaging and
check it against the runtime during rehearsal. Apply seat checks and `--as` injection only on legacy routes. Route by command tokens, respecting
global option values and the native argument boundary. No import of the full
legacy catalog on the native path.

| Input | Destination |
| --- | --- |
| `git`, `gh` | Fast native path. Pass everything after the verb unchanged, including help, separators and flags named like AOS options. |
| Design §2 actions, scoped protocol, report, message and watch | New commands under `aos/plugins/scoped`, with optional context. Ignore partial or stale seat hints with advice. |
| Setup, administration and existing unambiguous granular operations | Existing catalog and caller checks. Preserve explicit operator inspection. |
| Old overlapping forms | Recognize `pr review classify` and other registered subcommands before parsing a PR number. Keep `pr report` for the existing artifact. Preserve watch subcommands. Provide `aos legacy ...` for the old bare watch and other collisions, retaining old identity checks. |

Default bare watch to scoped work on fresh installs. On an RC11 upgrade,
preserve legacy bare watch via an explicit install compatibility setting until
the director switches the checkout to scoped mode. Show the mode and exact
switch instruction in update preview, result and watch help. Provide explicit
`aos watch --scoped` during transition. Keep legacy syntax in migration help only. Do not infer legacy mode from inherited seat
variables. Show both paths in help and document the change for scripts. Preserve
legacy setup, recovery, export and stopped-store rehearsal. Never synthesize an
operator to get a scoped command through the old engine. Keep one action owner
per route. The new handlers call shared functions directly, without reentering
the CLI or invoking old write operations behind the user's back.

Use a small context with checkout, selected repository, optional participant,
trusted settings revision, clock, adapter, local observations and output sink.
Load services lazily. Carry dry-run and trace through each effect, including hooks.
Dry-run skips writes and unclassified scripts. Reuse invocation framing, redaction
and history primitives where independent of managed state. Give approved repo
extensions the same parsed arguments, hook order and trace for new routes.
A damaged selection leaves bundled work usable with a diagnostic. Distinguish
a repository's explicitly installed enforcement from advisory hook failures.

## 2. Native execution and forge facts

Add a small internal `aos/forge` package. Extract reusable transport, pagination,
repository resolution, merge observation and check parsing from board, scheduler,
rounds and landing. Keep old callers compatible via thin imports or conversions.
New domain code consumes typed facts and outcomes. A boundary test locates GitHub
API routes, CLI argument construction and response decoding in the GitHub adapter
only for the new path. Existing legacy callers can migrate incrementally.

- GitHub issue and PR methods return host and immutable repository identity,
  number, head and base identifiers, target, links, changed paths, authors,
  comments, reviews and coverage of each read. Page to completion or mark the
  affected collection partial. Batch list summaries and hydrate changed items.
  Count every transport request including pages, retries and conditional reads
  by operation and purpose. Separate monitoring from writes and user actions.
- The CI component returns attempts, expected requirements and completeness
  independently. Normalize checks, statuses and jobs once. Preserve the native
  identity and URL. Pin dispatch observations to the actual workflow and head.
- Writes accept explicit preconditions and return observed, rejected or uncertain
  outcomes. On timeout inspect the destination by stable action marker, branch,
  review, run or merge identity. No automatic second POST. Print the exact
  inspection or deliberate repeat from §2. Never let audit failure change success.
- Use the same account resolver for adapter and native calls. One ambient account
  works by default. Read mappings, plugin approvals and disclosure settings from
  trusted configuration per §2. Use the trusted default for untrusted stacked
  targets. A trusted launcher can supply an acting role out of band. Without
  that facility use single-account mode or the explicit account recovery path.
  Never select credentials from an assignment, PR text or a self-declared role.
  Use process-local credential selection, preserve Git author intent and leave
  global login state untouched.

Native execution inherits cwd, terminal, streams, status and signals. Use argv
without a shell. Treat native payloads as opaque, including commands with secrets.
Record bounded metadata per §2, never raw arguments, output, credentials or stdin.
Reuse tag signature settings through a shared attribution formatter. Add the plain
Git trailer only for eligible new commits per §5. Detect incompatible forms before
execution, preserve hooks, and never retry a commit on hook failure. Persist
round attribution on PR comments even when commits are squashed. Benchmark the
installed shim with telemetry on and off.

## 3. Projections and storage

Keep the current managed store intact for legacy operations. Add a separate,
versioned SQLite cache under the Git common directory for linked worktrees.
Use short transactions per observation or decision, never around forge calls.
Key observations by repository and object, revisions by full SHA and policy
revision, deliveries by scope and decision fingerprint. Store local timers,
private routing, pending write receipts and redacted activity separately from
public facts. No synchronous dependency on the old writer pin or watcher.

For shared planning use a dedicated scoped board issue, separate from the legacy
board. Reuse only the comment transport. Never copy legacy discovery labels,
issue markers or directive tags. Encode each decision as a leading
`<!-- scoped-work:v1 BASE64URL -->` comment containing UTF-8 JSON. This keeps
even quoted legacy markers out of substring searches. Ignore unrelated comments
and report unknown record versions. Legacy readers must never select, edit or
delete these records. Leave both issues intact on rollback.
Append decision records with unique IDs,
scope, subject, expected prior decision and public-safe fields. Rebuild from
ordered comments, deduplicate IDs, surface concurrent choices and recommend the
first valid claim. Preserve manual prose. Keep private message bodies and override
reasons local. Report any undelivered private message. A standalone owner needs
no board. An absent optional board differs from an unavailable configured board.

A pure projection joins board decisions with live PRs, issue links, verdicts,
tests and target observations. Separate ownership, implementation, review slots,
signoff, validation, integration, landing and attention. Never replace known
work with an empty set on partial reads. Preserve first-ready time across restart,
handoff and queue reorder. Rebuild from forge timestamps where possible and label
unknown ages. Losing the cache loses advisory details only. Test deletion,
read-only storage, contention, corrupt rows, missing board and outside merges.
On outage show last known pauses and origin, alert, retry and recover per §1.
Explicit work remains available. Report uncertainty without asserting delivery.

## 4. Actions and evidence

Use one result model for concise text, JSON, report and watch. Include facts,
coverage gaps, warnings and an executable next action per decision. Evaluate
known concerns together per §1. Preserve repository, PR, target and full observed
head on printed retries and queue entries. Separate accepting concerns from
requesting a new write. An exception records the public marker separately from
the private reason. Never claim a waived requirement passed.

1. Implement issue list, view, triage, batch and claim and PR create, link-issues,
   issues, claim, status and diff. Resolve the checkout branch and target, push
   when needed, reuse an existing PR and maintain a delimited link section.
   Only `--refs` and `--closes` express link intent. Compare observed closing
   links with intent. Preserve prose, report surprises, check closure on merge
   and retain outstanding follow-ups. Use board plans until a real draft can exist.
2. Ready captures one head, self-review and matching test observations, updates
   draft state and computes review openings. Review claims a scope and supplies
   the diff, evidence and applicable policy in one response. Approve and
   request-changes publish the verdict and recompute signoff. Adapt existing tag
   rendering and publication recovery. Read historical v2 tags conservatively.
   Use the accepted single-account comment path and distinguish native approvals.
3. Replace the dependency on rounds' plan and bound execution with a reducer over
   head, prior review base, participant declarations, contributor trailers,
   review type, phase, scope and findings. Keep a revision round distinct from
   multiple readers. Show exact commit ranges and ambiguities. Apply §5 to minor
   self-corrections, behavioral deltas, peer verification and fresh final security
   reads. Never manufacture independence or demand a seat to publish a finding.
4. Implement the §4 requirements and carry hooks on the approved plugin snapshot.
   Pass immutable change facts, prior evidence and policy revision. Validate
   output and enforce the design's time budget. Show provider and rationale.
   Fall back to the built-in recommendation on failure. Recompute on head,
   target, label, ruling or policy change. Keep repo-specific logic in plugins.
5. Use one provider-neutral comment codec and one suite reducer shared by
   `pr tests`, status, ready, review and landing. Implement §5's ordering,
   source filters, missing requirements, incomplete reads and caller exclusion
   as table tests. Supply a test-broker plugin with explicit publish and completion
   and ready/verdict backfill using exact revision and suite. Merge updates per
   provider and publishing account, reread after writes and reconcile competing
   edits. A CI fixture reads comments with no broker access. Leave acceptance,
   optional signatures and paid workflow triggers to the repository.

## 5. One scheduler and one attention loop

Implement the §3 report as a sorted query over the projection. Watch calls that
query before waiting and after changes or deadlines. Reuse delivery batching,
priority and watcher timers where useful. Share refreshes across observers through
the cache with a bounded refresh owner and conditional reads. A missed event or
dead refresh owner cannot hide work. Reconcile periodically even on quiet scopes.
Return the printed continuation for anonymous watchers. Suppress unchanged
decisions per observer without acknowledging them globally. Surface urgent mail
ahead of truncation while retaining sequence and paging. No parallel T3 reminder
for ordinary delivery.

Route by outstanding responsibility, scope, capability and prior work. Prefer
the original implementer and qualified returning reader. Send a cold opening to
the scheduler for a fresh session. Use harness availability as a hint. Optional
monitoring runs independently of agent waits and reports missing coverage at
startup. Exercise stalls, extension on genuine liveness, absence, pause, drain,
reassignment and settlement with a fake clock. Never settle a shared specialist
because one PR completed. Keep T3 lifecycle calls behind the harness boundary.

Use the same scheduler for board review and landing views. Compute order per
repository and target, including dependencies, age, conflict risk and holds.
Only the final decision and merge are serialized by an advisory reservation.
Recheck live facts before submission. Apply the §6 carry table separately to
each review and suite. Preserve unaffected evidence. Reassess candidate evidence
after a target race. Submit with the expected head. A failed front item releases
the next independent item. Reconcile outside merges normally. Queue requests
carry their exact preconditions and a named executor. Disclose absent executors.
Never infer permission for paid CI from merge intent or an override.

## 6. Delivery and cutover

Land reviewed slices in dependency order. Keep incomplete work off the installed
default path until the switch. Each slice adds executable fixtures for its design
tests and updates the coverage map in current developer documentation.

| Slice | Deliverable | Exit evidence |
| --- | --- | --- |
| A | Dispatch seam, adapter, wrappers, observation store and plugin bridge | Native parity and privacy, ≤50 ms added p95 for light reads, request counters, legacy routing and fault injection |
| B | Issue and PR actions, review and test evidence, ordinary merge | Installed five-call flow with one account, error recovery and policy matrix |
| C | Board, scheduling, report, watch, message and optional supervised coverage | Shared fake forge, RC11 board coexistence, linked checkouts, loss, drain, parallel lanes and moving targets |
| D | Switch launcher and skills, migration, docs and candidate | Complete design test map, packaged upgrade and rollback, CI and independent code review |

Use separate worktrees and Opus review for code PRs. Update role skills and
protocol pages together. Remove startup binding and administrative calls from
ordinary briefs. Keep operator diagnostics, area instructions and direct native
fallback discoverable. Exercise every printed next command against installed help.
Run the repository test wrapper, lint, formatting, boundary checks and stopped
upgrade rehearsal. Record changelog and migration steps before tagging.

A exit tests require at most two events, zero coordination writes and no
extra prompts per native read under equivalent permissions. Measure cold startup
separately. AOS dry-run before a native verb previews without execution. After
the verb the native program receives the flag unchanged.
C exit tests replay a simulated hour over three lanes and ten open PRs. Allow
500 monitoring requests idle and 1,000 with each PR updated every five minutes.
Ten observers of identical scope must cost no more requests than one.
D rehearsal runs an RC11 wait across upgrade and rearms from the same shell.
Both use legacy delivery. Verify explicit scoped watch, then the mode switch,
bare scoped watch even with stale seat variables, and explicit legacy recovery.
An already running wait finishes on its original runtime.
In C and again after D rollback, run the RC11 board reader against a fixture
with both issues and a scoped decision quoting a legacy directive. Assert
unchanged legacy discovery, reconciliation and absence checks, and no edits
to scoped records. Repeat legacy discovery with 0.8.5.
Test fresh install, RC11 update and the tagged 0.8.5 transition. Preserve local
configuration and approved plugins. Report incompatible bindings with a remount
or reactivation path. Document old watch scripts, signature key migration to
config.json and how to select legacy commands. Migration notes mark compatibility selection and runtime replacement
`auto:`. Mark the director's switch, updating scripts and rereading skills in
existing sessions `manual:`. Keep old stores for rollback. Namespace cache files
by schema major. Ignore newer caches on downgrade and rebuild from public facts.
Use setup rollback for candidate upgrades and the transition backup for 0.8.5.
Rollback does not undo public writes. Inspect outstanding writes and queued
work before resuming any old automation. No automatic fleet reset or resume.

## 7. Release evidence

Require explicit user approval for live runs and cross-provider reviews.
Use a new T3 trial driver under `benchmarks/` for the private test repository.
Before the first live run, freeze a versioned manifest with fixture commits,
issue batches, expected obligations, lane capacities, model and effort assignments,
CI settings, cutoffs, metric definitions and a seeded rotation of the three arms.
Use equivalent isolated branches and fresh sessions for each arm. The first
single-PR trial is a smoke gate excluded from the matched pairs. Count create,
ready, review, approve and merge as five workflow calls. Count optional watch
and every native and harness call separately in totals. Install a released candidate,
record the tag, commit, policy, model, effort and fixture inputs. Start with one
owner implementing and merging with one independent reader. Verify the actual
head, links, signed review, required tests, merge, issue closure and quiet exit.
Stop on unexplained extra turns, missing evidence or stranded work. Fix upstream,
review, tag and repeat before increasing concurrency.

Then exercise a director with multiple PRs, then multiple lanes with coordinated
review and landing. Include shared paths, a correction, a missed wake and one
failed front candidate. Use Opus and Sonnet primarily, with selected Astra reads.
Compare matched ordinary tools, ordinary tools plus report/watch and full AOS.
Follow §7's five-pair minimum per workload, operating budgets and pass thresholds.
Capture every participant's calls, tokens, elapsed time, cost, checks, repeats,
manual interventions, closure and maximum stalled age, including failed attempts.
Use one immutable candidate tag across the entire qualifying series. A fix
starts a new series. Keep earlier attempts in the trial history. Unknown threshold
metrics cannot pass. Record missing measurements as unknown. Keep raw transcripts private. Publish
aggregate evidence and remaining limitations before recommending stable release.
