# Changelog

What each tag changes, for the agent that updates a target repo. One section per tag, newest first.
`aos-skills-update.py plan` and `run` print the sections after the repo's tag, up to the new one. `MIGRATION.md` says
what the repo must do. The release page of a tag is its section here (docs/DEVELOPMENT.md, "Release").

## v0.9.0 — unreleased

### Breaking

- Move the default installation to `.aos/`. Replace the consumer manifest, both JSON settings files and both env files with shared and local JSONC. Set `AOS_DIR` for the installation location only. Review the [paused transition](migrations/v0.9.0/README.md) before upgrading (#362).

- Retired the empty `aos --operator telemetry events` probe. The companion can still negotiate API 1 directly. Use API 2 for scoped changes (#345).

- Renamed `aos read-files` to `aos read`. This also replaces the preview spelling `aos workspace read`. Update repository instructions and scripts before resuming. Existing line ranges and regex selectors still work (#347).

### Interface

- Scoped reports label `aos_signoff` in text and show recorded GitHub approvals, comment-only reviews on the head and unverified discussion links separately. JSON retains `signoff` and `native_approvals` and adds `head_review_comments` and `discussion_comments`. Review credit and override rules are unchanged (#389).

- Route scoped review publication with `forge.accounts.github.default` and `forge.accounts.github.roles`. Setup doctor warns about unavailable logins. A private `review.account` event records the verified mapped GitHub login. See [accounts](docs/native.md#accounts) (#382).

- Sign AOS issue and PR comments by default. Use `{LABEL}` in `signatures.footer` and `signatures.reference`. Optional footer facts now follow `tagFields`. Preview [board templates](docs/board-templates.md) with `aos board preview`. Native `aos gh` is unchanged (#360).

- Opt into explicit exceptions for uncertain review evidence with `review.requireSignoff` in trusted JSONC. PR briefs expose `require_signoff`. Use `aos pr reviews` to inspect or `aos pr merge --override "<reason>"` for an intentional exception (#366).

- Inspect settings with `aos config show|get|explain|defaults|validate`. Use `scripts/package.py verify --candidate PATH` and `prepare --candidate PATH` for canonical packages. Use `AOS_TELEMETRY_EVENT_TAG` and `AOS_TELEMETRY_LOG_LEVEL` for temporary overrides. The installer renders `{{AOS_CLI}}` in skill instructions (#362).

- `aos read` now reads targeted Markdown. Use `PATH#heading-slug` for a section, `PATH:N-M`, `PATH:N-` or `PATH:/regex/` for lines, and `--toc PATH` for an outline with exact fragments. Each excerpt starts with `==> PATH (lines A-B of N)` and numbers lines as `18 | text`. Paths resolve from the checkout root. Selectors keep caller order, mark overlap and report errors as `ERROR|INDEX|code|detail`. A truncated read ends with `TRUNCATED|next=PATH:N-M` or `TRUNCATED|resume=INDEX:LINE`, and `unprocessed=FIRST-LAST` replaces `then=`. Repeat the same arguments with `--resume INDEX:LINE` to continue. `--json` returns the same blocks. A read never creates a store. When the clone's events store exists, it records `read.excerpt` and `read.outline` events with a clone-local file key, content revision, ranges and counts, never text or patterns. The pr-* skills point agents at `aos read` for references (#347, #345).

- The local pr-telemetry adapter now offers API 2 for incremental state and events. Scoped mail, pending receipts and observations share one private state database per clone (#345).

- Scoped commands now return a trace alias when locally recorded. JSON includes `trace`, and enabled reports include a `telemetry` investigation hint. Set `AOS_TELEMETRY_EVENT_TAG` for comparisons and `AOS_TELEMETRY_LOG_LEVEL` for optional private diagnostics. Use `aos events status` and `aos events trace <alias>` to inspect activity. Native Git and gh streams remain unchanged. Run `aos events session` utilities without `--operator` (#345).

### Fixed

- Directors and coordinators rely on harness notifications when they cover all pending results. Assignment guidance uses the existing one-hour default (#390).

- Directors can assign several issues to one owner in a single call and skip redundant plans and closure checks (#401).

- The v0.8.5 converter keeps local `AOS_REPOSITORY` and `AOS_FLEET_ID` as private `repository` and `machine.fleetId` settings. The preview identifies retired options and generated machine metadata without printing values (#398).

- PR briefs, test reports and merge receipts label each observed suite by provider. JSON exposes `observed_tests` and `required_checks_known`. Missing branch rules still prevent confirming an overall pass (#389).

- Owners skip redundant issue reads when the brief supplies scope and acceptance criteria. They still check code and tests and resolve gaps or conflicts (#389).

- Overlap draft signature lookup with publication and hosted checks with comment reads. Keep the ordinary delivery path in the owner and reviewer skills (#326).

- `aos --operator setup doctor` warns when the local default branch or its trusted policy is unavailable. Initial setup can still finish before publication (#380).

- Recover an oversized GitHub PR diff from the pinned local merge base and head for `aos pr diff` and full reviews. Missing history or a changed candidate stops the review before publication (#374).

- Generate trace aliases that work as positional arguments. For older aliases starting with a dash, use `aos events trace -- -H123456`.

- Keep the reviewed head, publication link and signoff together after test-broker details. Inspect clipped verdicts with `aos pr reviews <pr>` (#370).

- Show observed suite results separately when GitHub cannot disclose required checks. Cache explicit plan restrictions for 15 minutes per repository and keep the combined result uncertain (#365).

- Reduce startup time for traced `aos git` and `aos gh` calls. Native output and exit behavior are unchanged (#345).

- Let a drained v0.8.5 fleet retain unqueued review history and unread deliveries to completed seats in its backup. Inventory and fence report archived counts (#356).

- Show test-broker recovery guidance during readiness. Skip redundant manual publication after automatic backfill (#326).

- Omit the managed-only `AOS_REVIEW_FINDINGS_ONLY` setting from new starter files. Scoped review ignores it. Existing consumer files are unchanged (#246).

- Record local Claude Code and Codex sessions, reviewer aliases and roles, and issue observations in PR traces (#345).

- In checkouts without extensions or with only scoped hooks, scoped commands no longer load managed enrollment, seat, mail, scheduler or authority modules. Command behavior and output are unchanged (#345).

## v0.9.0-rc.30 — 2026-12-18

### Fixed

- Directors use the one-hour assignment default and skip duplicate watches when the harness already delivers all pending results. Coordinators follow the same wait rule (#390).

## v0.9.0-rc.29 — 2026-12-18

### Fixed

- Directors now get guidance to assign related issues together and skip redundant planning and closure checks. New release trials record shared scheduling decisions separately from administrative overhead. Existing configuration and historical scores stay unchanged (#401).

## v0.9.0-rc.28 — 2026-12-18

### Fixed

- The v0.8.5 converter preserves private repository and fleet pins and identifies retired settings by name. The [upgrade guide](migrations/v0.9.0/README.md#relocate-the-paused-store) covers moving a paused store before installing in `.aos/` and restoring it during rollback (#398).

## v0.9.0-rc.27 — 2026-12-18

### Interface

- Scoped reports label `aos_signoff` in text and show recorded GitHub approvals, comment-only reviews on the head and unverified discussion links separately. JSON retains `signoff` and `native_approvals` and adds `head_review_comments` and `discussion_comments`. Review credit and override rules are unchanged (#389).

- PR briefs, test reports and merge receipts label each observed suite by provider. JSON exposes `observed_tests` and `required_checks_known`. Missing branch rules still prevent confirming an overall pass (#389).

### Fixed

- Owners skip redundant issue reads when the brief supplies scope and acceptance criteria. They still check code and tests and resolve gaps or conflicts (#389).

## v0.9.0-rc.26 — 2026-12-18

### Interface

- Set `forge.accounts.github.roles` to select GitHub reviewers and `forge.accounts.github.default` to choose the default login. Setup doctor checks local availability. Private `review.account` events identify verified mapped reviewers (#382).

### Fixed

- Warn about missing trusted policy at setup and benchmark preflight (#380).
- Overlap independent readiness operations and shorten routine owner and reviewer instructions (#326).

## v0.9.0-rc.25 — 2026-12-18

### Interface

- AOS signs new issue and PR comments by default. Control publisher and owner labels with `signatures.footer`, `signatures.reference` and `{LABEL}`. Optional details follow trusted `tagFields`. Direct `aos gh` commands stay unchanged (#360).
- Board issues and decisions now include readable Markdown. Preview [board templates](docs/board-templates.md) with `aos board preview` and check overrides with `aos config validate` (#360).

### Fixed

- When GitHub rejects an oversized PR diff, review can use the exact local base and head commits. A shallow clone, missing objects or an ambiguous merge base still stops review (#374).

## v0.9.0-rc.24 — 2026-12-18

### Breaking

- The default install moves to `.aos/`. Shared `config/config.jsonc` and ignored `config/config.local.jsonc` replace the old manifest, JSON and env files. Set the installation path with `AOS_DIR` in the process or root `.aos.env`. Archive older candidate installs and rehearse a fresh install in a disposable clone (#362).

### Interface

- Inspect configuration with `aos config show|get|explain|defaults|validate`. Use `AOS_TELEMETRY_EVENT_TAG` and `AOS_TELEMETRY_LOG_LEVEL` for runtime overrides. The installer renders `{{AOS_CLI}}` in skills (#362).
- Set `review.requireSignoff` in trusted shared JSONC to require an explicit `--override "<reason>"` for incomplete review evidence. PR briefs expose `require_signoff` (#366).

### Fixed

- Keep observed test results visible when GitHub limits required-check discovery. Cache explicit plan denials for 15 minutes (#365).
- Keep verdict details together after broker output. Recover clipped results with `aos pr reviews <pr>` (#370).
- New trace aliases no longer start with a dash. For older aliases use `aos events trace -- -H123456` (#372).

## v0.9.0-rc.23 — 2026-12-18

### Interface

- Read a Markdown section with `aos read PATH#heading`, or list heading selectors with `aos read --toc PATH`. Numbered excerpts share a character budget. Use `--resume INDEX:LINE` for regex continuation. Existing event stores record ranges and counts without the text or search patterns (#347, #345).

### Fixed

- Reduce startup time for traced `aos git` and `aos gh` calls. Native output and exit behavior are unchanged (#345).

- Let a drained v0.8.5 fleet retain unqueued review history and unread deliveries to completed seats in its backup. Inventory and fence report archived counts (#356).

- Skip loading managed commands in checkouts with no extensions or only scoped hooks. Extensions adding commands still use the complete catalog for collision checks (#345).

## v0.9.0-rc.22 — 2026-12-18

### Fixed

- Record local Claude Code and Codex sessions, reviewer aliases and roles, and issue observations in PR traces (#345).

## v0.9.0-rc.21 — 2026-12-18

### Breaking

- Retired the empty `aos --operator telemetry events` probe. The companion can still negotiate API 1 directly. Use API 2 for scoped changes (#345).

- Renamed `aos read-files` to `aos read`. This also replaces the preview spelling `aos workspace read`. Update repository instructions and scripts before resuming. Existing line ranges and regex selectors still work (#347).

### Interface

- The local pr-telemetry adapter now offers API 2 for incremental state and events. Scoped mail, pending receipts and observations share one private state database per clone (#345).

- Scoped commands now return a trace alias when locally recorded. JSON includes `trace`, and enabled reports include a `telemetry` investigation hint. Set `AOS_EVENT_TAG` for comparisons and `AOS_LOG_LEVEL` or `AOS_LOG_<COMPONENT>` for optional private diagnostics. Use `aos events status` and `aos events trace <alias>` to inspect activity. Native Git and gh streams remain unchanged. Run `aos events session` utilities without `--operator` (#345).

### Fixed

- Show test-broker recovery guidance during readiness. Skip redundant manual publication after automatic backfill (#326).

- Omit the managed-only `AOS_REVIEW_FINDINGS_ONLY` setting from new starter files. Scoped review ignores it. Existing consumer files are unchanged (#246).

## v0.9.0-rc.20 — 2026-12-18

### Fixed

- Guide owners to group related changes in one PR when they share tests and rollback. Show how to link background issues separately (#326).

## v0.9.0-rc.19 — 2026-12-18

### Fixed

- Explain that merge checks linked issue states after landing. Use the receipt for closure confirmation and inspect separately only for missing evidence or follow-ups (#326).

## v0.9.0-rc.18 — 2026-12-18

### Interface

- Use `aos pr create --ready` for tested work. It creates or reuses the draft and runs `pr ready` with the tested `--head` and `--target`. Without the flag, creation still defaults to draft. Activity records nested operations as `step` events (#326).

### Fixed

- Show the merge handoff in text after signoff. Keep the assigned worktree branch and offer a safe alternate branch when a new push collides with an existing remote branch (#326).

## v0.9.0-rc.17 — 2026-12-18

### Fixed

- Reduce repeated GitHub reads during PR creation, review and landing. Clarify the direct merge step after a signed comment verdict (#326).

## v0.9.0-rc.16 — 2026-12-18

### Fixed

- Read independent PR and CI evidence concurrently. Start ordinary work directly from a complete brief and reuse the supplied review evidence (#326).

## v0.9.0-rc.15 — 2026-12-18

### Fixed

- Distinguish the configured thread model from a declared reviewer model with `modelSource=thread`. Use separate T3 delegation for different models or effort. Honor `{RUNTIME}` in scoped signatures (#326).

## v0.9.0-rc.14 — 2026-12-18

### Fixed

- Show the full head beside the next step and group issue outcomes in create, ready and merge output. Give owners separate examples for closing and referencing issues (#326).

## v0.9.0-rc.13 — 2026-12-18

### Fixed

- Fill missing review and attributed commit fields from T3 model settings when available. Explicit public fields take precedence (#326).
- Include linked issue text in the review brief and go directly from approval to a head-pinned merge (#326).
- Clarify installed command guidance and paused migration steps (#326).

## v0.9.0-rc.12 — 2026-12-18

### Breaking

- Scoped merge ignores old AOS_GENERATED_* and AOS_MERGE_* settings. Review the paused upgrade checklist before resuming (#326).
- Pause all work before switching. The installed issue, PR, board and watch commands use scoped work immediately. Start new sessions with the updated skills. No seat binding or workflow startup is required (#326).

### Fixed

- Report assignments before a PR exists and flag overdue work. Surface incomplete evidence at merge, retry transient reads once and recheck delayed issue closures (#326).

### Interface

- Add scoped PR actions, review rules and optional test-broker backfill (#326).
- Use `aos report` and `aos watch` with `--pr`, `--lane` or `--fleet`. Use `aos board reviews` and `aos board landing` for shared work. Pin deferred landings with `aos pr merge N --queue --auto` for a named merger (#326).
- Add native `aos git` and `aos gh` with local activity records, optional commit trailers and default account selection. See [native commands](docs/native.md) (#326).

### Fixed

- Reduce routine director wakes before enqueue on direct landing assignments. Start merger clearance after readiness and return T3 results once (#319).

## v0.9.0-rc.11 — 2026-12-17

- Check both creation and closure against delayed GitHub board listings. Label fleet-wide watch totals and clarify operator recovery and grant generation (#319).

## v0.9.0-rc.10 — 2026-12-17

- Batch up to 16 non-mail hints with one exact acknowledgment command. Recheck the GitHub label index after board creation without repeating the write (#319).

## v0.9.0-rc.9 — 2026-12-17

- Preserve timeout zero and all local overrides on the public watch command (#319).
- Verify the live target branch when both PR views still name an older base. Keep policy, diff and CI checks against the live branch (#319).

## v0.9.0-rc.8 — 2026-12-17

- Batch inbox wakes by priority, show executable continuation commands and separate source failures from overdue delivery (#319).
- Restore signed public review starts and verdicts. Configure public model fields and contributors separately from the signature (#319).
- Let owners classify ordinary reviews and reuse eligible readers for verified fixes. Diagnose CI gaps and verify trusted manual workflows (#319).

## v0.9.0-rc.7 — 2026-12-17

- Show T3 settlement, run status and verified private links for root receivers in `aos fleet status --live` and for listed receivers in `aos seat inventory --live`. Leave seat registration unchanged.

## v0.9.0-rc.6 — 2026-12-17

- List protocol pages, line counts and short digests before startup results. Mark the end of the required reading.
- Narrow director discovery and show verified receiver routes in operator seat status.
- Restore Claude skill discovery on safe installs and diagnose missing or conflicting links (#314).
- Preview and retire confirmed stopped receivers in child-first order (#307).

## v0.9.0-rc.5 — 2026-12-17

- Start assigned seats with the versioned protocol command. Operator inspection stays read-only.
- Use 13 discoverable skills. Ask the assistant for setup, updates and status. Shared procedures stay with the skills.
- Dispatch security reviewers with their own model policy and protocol under the same review and attestation rules.
- Package the private report and session utilities with AOS. Check [migration steps](MIGRATION.md) for old prompts and customizations.

## v0.9.0-rc.4 — 2026-12-17

- Inspect fleet status without claiming a seat or using operator mode. Add `--live` to compare the saved snapshot with current GitHub counts.

- Preview and confirm an operator-only [fleet reset](docs/managed.md#reset-a-local-fleet). Archive the old state and history before starting fresh on the same machine (#312).

## v0.9.0-rc.3 — 2026-12-17

- Try one-command director startup in the isolated T3 test fleet. Use the binding printed with the protocol. Children still require the assigned receiver.
- Show on-demand watcher settings and omit activation guidance for an empty plugin list.
- Accept global options before, between or after command names and arguments, up to the forwarding separator (#310).

## v0.9.0-rc.2 — 2026-12-17

- Use this candidate for the isolated T3 test. Keep existing installations on their stable release.
- Route owner-published findings to an independent implementer for acknowledgment. Explain repeat signoff after a comment and how to request a receiver when nested delegation is unavailable.
- Direct stale standalone queue sessions to the queue startup page.

## v0.9.0-rc.1 — 2026-12-17

- Use this candidate only in a fresh test repository. Keep existing fleets on their current release.
- Load supplementary instructions with `aos protocol ROLE --skill-version VERSION`.
  The installer supplies the version. Existing sessions need to reread their updated role skill.

### Breaking

- Use the paired checkout launcher and skills on Linux. Retire direct fleet scripts,
  the old release updater and the legacy fleet and document-read analyzers. Read
  [migration actions](MIGRATION.md) before changing any existing fleet (#179, #249).
- Store live authority in the Git common directory and optional history separately.
  A stopped v0.8.5 import supports a limited set of recoverable seats and queued work.
  Managed landing requires verified T3 placement. Multiple machines remain out of scope.

### Interface

- Preview or file a versioned upstream issue with `aos setup report`.
  Configure the tracker with `AOS_SKILLS_UPSTREAM` and optional public
  attribution with `AOS_REPORT_PUBLIC_NAME`.

- Group owner, review, publication and landing actions under `aos pr`. Use text by
  default, `--json` for an envelope, `--dry-run` for previews and `--trace` for diagnostics.
- Add repository commands and before/after hooks by explicit, ordered registration.
  Use `setup check`, `setup activate`, `setup explain` and `setup doctor` to inspect
  approved extensions separately from release updates.
- Set `AOS_UNIFIED_WATCH="yes"` to try the shared watcher. Use `AOS_WATCH_TIMEOUT`
  for fallback. Enable disposable diagnostics with `AOS_HISTORY="yes"` (#262–264, #266).
- Configure review floors, model routes and landing checks per repository. See
  [configuration](docs/configuration.md) for the gate manifest and machine inventory.

### Fixed

- Check reviewer independence before reading, retain plans across cosmetic edits,
  resolve blockers after a body fix and expose policy drift in the queue (#301–304).
- Recover interrupted board writes during director handoff with `board pending`,
  `board reconcile` and `board abandon`. Verify the destination before retrying.
- Promote a dispatched build assignment to landing without replacing the owner or losing review attestations (#305).
- Support parent retirement, scoped issue folds, follow-up PRs and isolated worktrees
  (#274, #290, #291, #295, #298). See [coverage and limits](docs/cutover.md).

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
  See [coverage and removal](docs/cli-shadow.md) (#294).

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
  `– From pr-owner | gpt-6.3-astra on medium | s-f7010160@devops1`. `{AGENT_ID}` keeps the full ID. Custom templates,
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
