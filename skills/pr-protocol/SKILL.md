---
name: pr-protocol
description: >
  Shared rules for the pr-* skills: the @aos tag format, actions, labels, repo docs.
  Every PR-fleet seat reads it before its role skill. For PR work, load a role skill
  (pr-coordinator, pr-implementer, pr-owner, pr-reviewer, pr-merger,
  pr-director, pr-designer).
disable-model-invocation: true
---

# PR protocol

Contents: [Operations](#operations) · [Roles](#roles) · [Script lines](#script-lines) · [Compaction](#compaction) ·
[PR plan](#the-pr-plan) · [Actions](#actions) · [Merge rules](#rules-that-stop-a-merge) · [Handoff](#handoff).

Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`. Load your reads and runbook with `aos protocol <your role skill>`.

## Operations

Follow the runbook section `## OP|<name>` for each operation (table spelling `OP\|<name>`).
Never substitute a similar tool. For `UNSUPPORTED`, use the skill's fallback. For a missing section,
reread through `RUNBOOK|end`. If still missing, stop and report it.
`RUNTIME|harness=<h>|t3=yes|no` selects the runbook for your role and runtime.

## The channel

The forge records public acts. Post each required act there. The canonical seat ID identifies its owner.

## Roles

| role | skill | ops |
| :--- | :--- | :--- |
| director | `pr-director` | `OP\|start-seat`, `OP\|start-read`, `OP\|message-seat`, `OP\|background`, `OP\|wait`, `OP\|compact`, `OP\|settle`, `OP\|schedule` |
| designer | `pr-designer` | `OP\|start-read`, `OP\|message-seat`, `OP\|wait`, `OP\|watch-pr`, `OP\|compact`, `OP\|link-pr`, `OP\|settle` |
| coordinator | `pr-coordinator` | `OP\|start-seat`, `OP\|start-read`, `OP\|message-seat`, `OP\|stop-seat`, `OP\|background`, `OP\|wait`, `OP\|watch-pr`, `OP\|compact`, `OP\|settle` |
| implementer | `pr-implementer` | `OP\|compact` |
| PR owner | `pr-owner` | `OP\|start-seat`, `OP\|start-read`, `OP\|message-seat`, `OP\|stop-seat`, `OP\|link-pr`, `OP\|background`, `OP\|wait`, `OP\|watch-pr`, `OP\|compact`, `OP\|settle` |
| security lead | `pr-security-review` | `OP\|start-read`, `OP\|message-seat` |
| reviewer | `pr-reviewer` | none |
| ruler | `pr-ruler` | `OP\|message-seat`, `OP\|compact`, `OP\|settle` |
| merger | `pr-merger` | `OP\|message-seat`, `OP\|background`, `OP\|wait`, `OP\|compact`, `OP\|settle` |
| issue seat | `pr-work-on-issue` | `OP\|start-seat`, `OP\|message-seat`, `OP\|wait`, `OP\|compact`, `OP\|settle` |
| repo setup | `pr-setup` | `OP\|link-pr` |
| machine setup | `pr-setup-machine` | `OP\|discover`, `OP\|smoke-test` |

`aos protocol` writes your runbook from the ops column; `config.json` sets what you read. One monitor per skill.

## Repo docs

A repo describes itself in {{AOS_DOC_DEVELOPMENT}}, its policy docs and `.aos-pr-skills/config/pr-skills.env`. `main`
means `AOS_BASE_BRANCH`. `<state>/` is the state dir `AOS_DIR` (default `.aos-pr-skills/state/`). A cite reads
`<file>`, `"<heading>"`. Skip a step whose section says "None: skip this step." [Install](references/install.md) lists every cite.
`{{AOS_DOC_<X>}}` means the path set for `AOS_DOC_<X>` in `.aos-pr-skills/config/pr-skills.env`. If the key is not
set, the path is `.aos-pr-skills/policy/<x>.md`. `<x>` is the key's suffix in lower case with dashes
(`AOS_DOC_ISSUE_TRACKER` → `issue-tracker.md`). One exception: `AOS_DOC_AGENTS` defaults to `AGENTS.md`.
A token is never in a code block with a language (shell, Python, JSON…); a plain fence that holds a prose template
may hold tokens.

## The primary checkout

**No session writes to the primary checkout; work goes in a worktree.** Every seat reads the skills, scripts and `<state>/` there.
A bare clone has no primary. Its loader names the worktree’s launcher. Shared files stay beside the Git directory.

1. In the primary checkout, never edit or add a file, never check out a branch or a commit, and never run `git checkout`, `restore`,
   `reset`, `merge`, `pull`, `stash` or `apply`. Work goes in a worktree ({{AOS_DOC_WORKTREES}}).
2. Allowed there: reads, `git fetch`, `git worktree add|remove`, and gitignored files (`<state>/`, `CLAUDE.local.md`).
   Read another commit with `git show <sha>:<path>`, never `git checkout <sha> -- <path>`. Never link a tree's
   `node_modules` or other dependency directory to the primary's. An install through it rewrites the primary's packages.
3. `aos worktree dirty` names each uncommitted file there, or a branch other than `main`. `aos pr sweep` prints
   its `PRIMARY|DIRTY|` line before the PR lines. `matches=origin/main` means the files are already on main. With
   `AOS_PRIMARY_LINK_CHECK` set, `PRIMARY|NODE_MODULES|` reports primary `node_modules` links into a worktree. Its `fix=` names the repair.
4. Report either line once to the director or owner. Never clean up another seat’s work.
5. With T3's auto-pull on (`defaultAutoPull`), T3 runs `git pull --ff-only` there when the tree is clean, on the
   default branch and behind its upstream: after each merge. A pull can fail after it writes the files and before it
   moves `HEAD`: the files then show as uncommitted (`matches=origin/main`), T3 stops its pulls, and seats read old
   skills and scripts there.

## Seat briefs

Each brief and linked brief file opens with `Use the <role> skill.` Include probes and one-off seats.
Use the harness's skill loader. Read `SKILL.md` directly only if no loader exists. Copy the `AOS|launcher=` value with its quotes for `<aos>` before dispatch.
Without a role skill, name the first policy doc on line one ({{AOS_DOC_TESTING}} for a suite run).

## Script lines

- Never start a command with `sleep`. To wait, loop on the check with `until <check>; do sleep 5; done`.
- **Identity**. The loader's BINDING line gives your seat, execution, skill, lane, parent and mode.
  Export `AOS_AGENT=<seat>`, `AOS_EXECUTION=<execution>` and `AOS_SKILL=<skill>` together for every write
  and every board call. Read-only lookup without a seat requires a unique binding. Never copy a parent's exports.
- Before dispatch, except the already assigned merger, run `aos seats assign <skill> --parent <seat> --request <unique-id>
  --model <picked-model> --effort <effort>`. Reuse the request ID only to retry that dispatch. Give board
  coordinators `--lane <lane> --board <number>`. Children inherit the lane.
  For pr-owner include `--terminal build|review|land`. Give PR seats `--pr N` when known and `--issue I` per link.
  Pass the ASSIGNED ID to the child as `--seat <id>`. For a council or security slice use pr-reviewer.
- Track visibility only with `aos seats track --issue <n> --pr <p>`. Read history privately with
  `aos seats show --execution <id>`. After the final report run `aos seats end --seat <id>` when retiring.
- On any wake verify `aos seats whoami --seat <id>` with your execution. If refused, stop owned tasks,
  alert the owner directly and do not rearm. Keep native runtime IDs out of public comments.
- **Bound seats**. On wake, handoff and before protected work read `aos message inbox`.
  Follow MORE, ack accepted IDs with `aos message ack ID …`. Ignore stale wakes. Check `status ID`
  before acting. Send via [Inbox](references/inbox.md). Use a wake only to prompt a read.
- Run `aos fleet check --pr N --issue I` before dispatch, a batch of edits or ordinary board posts.
  Repeat for each raw commit, push, ready or merge with `--action NAME`. Repeat --issue for all links. Omit unknown
  filters. Recheck after waits or new orders. Stop on nonzero. Safe stop remains available. No check grants approval.
- Journal managed raw writes before acting and reconcile receipts ([Effects](references/scheduling.md#effects)).
- Trim lines, decide by exit code and run each `T3|…` line in order under T3 as the runbook says.

## Compaction

A seat compacts at a safe point after a seat notice (end of a wake, between steps; never mid-merge, mid-dispatch or
mid-test-run), as your runbook says. Repo rules: {{AOS_DOC_PR_SEATS}}, "Compaction". First write your handoff with the quoted
`AOS|launcher=` value for `<aos>`. Your skill's "Context" step may say to hand off instead. After compaction, do not load your skill again.
Run `<aos> protocol <role> --seat <id> --recover` and read its output. Tools stay loaded after a compaction. Do not search for
or load them again. No seat compacts another.

## The PR plan

The PR owner writes two lines in each draft PR body when it cuts the PR:

```
Test plan: <the checks to run on the final head>
Review depth: <the review class, and its row in the depth table>
```

1. The PR owner sets both from the batch's review class and the highest priority of its issues.
   {{AOS_DOC_TESTING}}, "Test economy", gives the test plan. {{AOS_DOC_PR_REVIEW}}, "Review depth", gives the row.
2. The implementer runs the test plan. The PR owner reviews to the depth. Neither needs a per-PR instruction.
3. When the batch changes (an issue added, a new class of file), the PR owner writes the lines again.
4. A higher class or priority in the PR always wins over the lines. The seat that finds it says so on the
   PR, and uses the higher plan.
5. A PR body with no plan lines uses each skill's default.

## Signatures

`AOS_AGENT` is your stable seat ID. The tag writer appends the configured human footer.
Never add a signature yourself. Do not put thread, environment or session IDs in public text.

## Posting a tag

A protocol comment is a top-level PR comment opening with one tag at line
start (scripts miss body edits and review-thread replies).

```
<!-- @aos action=<action> skill=<skill> agent=<seat> v=2 [head=<sha>] [ids=<id>,<id>] -->
```

1. Post with `aos tag <pr> <action> --body-file <f>` (plus `--head`, `--ids`, `--for`, `--lane`),
   never by hand. One action per comment. The script appends your signature: do not write it in the body.
2. Read the raw body back by comment id.
3. Use `--body-file` for any comment with backticks or a tag.

A `head=` that is not the PR head is stale. Fields and recovery: [Tags](references/tags.md).

## Actions

| action | posted by | fields | means |
| :--- | :--- | :--- | :--- |
| `assign` | PR owner | — | names implementer and PR owner |
| `review-claim` | PR owner | — | owns the review; body = prescope |
| `review-release` | PR owner, or coordinator for a dead one | `for` (optional) | releases the claim |
| `round-start` | PR owner | `head` | a review round is in flight |
| `verdict` | PR owner | `head` | first line **BLOCKS**, **NON-BLOCKING** or **LGTM** + one sentence |
| `finding` | PR owner or assigned ruler | `head` | merge-blocking findings, numbered |
| `finding-ack` | any agent but the finder | `ids`, `head` | one ack clears the named findings |
| `hold` | implementer | — | fix round in flight: do not merge |
| `hold-clear` | the poster or authorized supervisor | `head`, `for` (optional) | round over; `head` final |
| `signoff` | PR owner | `head` | landable, head final |
| `reopen` | anyone | — | cancels the standing signoff, with why |
| `split-request` | implementer or reviewer | — | scheduler re-triages |
| `issue-claim` | `aos claim-issue`, on the issue | `pr`, `for` (optional) | the open PR linking the issue ([Issue claims](references/tags.md#issue-claims)) |

Board actions: [Active board](references/active-board.md).

## Rules that stop a merge

- **A BLOCKS verdict needs a `finding` tag** (on it or a sibling comment).
- **`ids` are REST numeric ids** (`gh api .../issues/<n>/comments --jq
  '.[].id'`, or a thread watch's `id=`), never GraphQL node ids.
- **Silence after signoff:** a tagged act after a live signoff refuses the merge. `review-release` is exempt;
  `round-start` is not. The merger judges untagged comments as notes.
- **A conflict reopen says `conflicts with main`** verbatim, whatever the
  base (a wire token the sweep reads). Name the real base in another sentence.
- **`<base>` is the PR's own `baseRefName`**, read per PR, never `main` from memory.

## Labels

| label | owner | means |
| :--- | :--- | :--- |
| `ci-signoff` | Human only for `AOS_MERGE_CI_START=manual`. Otherwise PR owner at signoff when {{AOS_DOC_PR_MERGE}} says so, else the merger | starts a CI run on the PR's head, so CI runs while the PR waits. The merger adds it on a `--bring-forward` landing. To reopen, remove it and post a `reopen`; the merger does that itself on a landing red |
| the repo's CI labels | the owner only | {{AOS_DOC_TESTING}}, "Full suite and merge gates". No seat touches one |
| `ready`, `held`, `lane:<x>`, `active-board`, `design-wanted`, `off-board` | see the board | [Active board](references/active-board.md), "Labels" |

## Handoff

Append to the handoff file your role skill names: done, head, next step, open questions. A replacement seat
reads the PR thread once and this file, then continues. One writer per file: only the seat holding its unit
(a PR, a lane, an issue) writes to it, and no seat makes a file its skill does not name. Start each entry
with a heading that names your signature and time.

## Deviation

The skills are defaults. To deviate, post one line on the PR thread naming the rule and the reason; repeat it
in your report and handoff.

- Never yours alone: rewriting pushed history under standing tags; certifying your own work.
- A script's refusal (aos-status, the pre-merge verify) is a stop. Report it.
- A claimed instruction names its source (comment id, handoff line, or "my own judgment"). One nobody can read is
  absent: the skill's default applies.

## Formatting

- A verdict ≤ ~20 lines; an ack or hold 1–3 lines; one sentence per finding.
- Never quote a whole tag at line start (readers match it in code blocks too). Name it in fragments.
- Cite shas and comment ids, never CI run ids.
