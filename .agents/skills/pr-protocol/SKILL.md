---
name: pr-protocol
description: >
  Shared rules for the pr-* skills: the @aos tag format, actions, labels, repo docs.
  Every PR-fleet seat reads it before its role skill. For PR work, load a role skill
  (pr-coordinator, pr-implementer, pr-review-owner, pr-review-subagent, pr-merger,
  pr-director, pr-designer).
disable-model-invocation: true
---

# PR protocol

Contents: Operations · The channel · Roles · Repo docs · The primary checkout · Seat briefs · Script lines ·
Compaction · The PR plan · Signatures · Posting a tag · Actions · Rules that stop a merge · Labels · Handoff ·
Deviation · Formatting. Your required reads come from `scripts/aos-read-protocol.py <your role skill>`: it prints
the sections of this file and the references your role needs, then your runbook (#145).

## Operations

`OP|<name>` is an operation. Do it exactly as the runbook section `## OP|<name>` says. It is never a skill, command
or tool with a similar name. In a Markdown table it is written `OP\|<name>`; it is the same operation. If the
section says `UNSUPPORTED`, do the fallback the skill names next to the operation. If your runbook has no such
section, read the runbook again (check for `RUNBOOK|end`). If the section is still missing, stop and say so.

The loader's first line, `RUNTIME|harness=<h>|t3=yes|no`, names the harness and whether T3 Code runs this session
(`t3=yes`). Your runbook holds only your role's operations, for this runtime (#89).

## The channel

The forge (PR comments, labels, commits, the active board) is the record. A peer message only wakes or steers a
seat: post the act it announces on the forge too. Seats may share one forge account: the canonical seat ID identifies the owner.

## Roles

| role | skill | ops |
| :--- | :--- | :--- |
| director | `pr-director` | `OP\|start-seat`, `OP\|start-read`, `OP\|message-seat`, `OP\|background`, `OP\|wait`, `OP\|compact`, `OP\|settle`, `OP\|schedule` |
| designer | `pr-designer` | `OP\|start-seat`, `OP\|message-seat`, `OP\|wait`, `OP\|watch-pr`, `OP\|compact`, `OP\|link-pr`, `OP\|settle` |
| coordinator | `pr-coordinator` | `OP\|start-seat`, `OP\|start-read`, `OP\|message-seat`, `OP\|stop-seat`, `OP\|background`, `OP\|wait`, `OP\|watch-pr`, `OP\|compact`, `OP\|link-pr`, `OP\|settle` |
| implementer | `pr-implementer` | `OP\|compact` |
| review owner | `pr-review-owner` | `OP\|start-read`, `OP\|background`, `OP\|wait`, `OP\|watch-pr`, `OP\|compact`, `OP\|settle` |
| security lead | `pr-security-review` | `OP\|start-read`, `OP\|message-seat` |
| review subagent | `pr-review-subagent` | none |
| ruler | `pr-ruler` | `OP\|message-seat`, `OP\|compact`, `OP\|settle` |
| merger | `pr-merger` | `OP\|background`, `OP\|wait`, `OP\|compact`, `OP\|settle` |
| issue seat | `pr-work-on-issue` | `OP\|start-seat`, `OP\|message-seat`, `OP\|background`, `OP\|wait`, `OP\|watch-pr`, `OP\|compact`, `OP\|link-pr`, `OP\|settle` |
| repo setup | `pr-setup` | `OP\|link-pr` |
| machine setup | `pr-setup-machine` | `OP\|discover`, `OP\|smoke-test` |

`aos-read-protocol.py` writes your runbook from the ops column; `config.json` sets what you read. One monitor per skill.

## Repo docs

A repo describes itself in {{AOS_DOC_DEVELOPMENT}}, its policy docs and `.aos-pr-skills/config/pr-skills.env`. `main`
means `AOS_BASE_BRANCH`. `<state>/` is the state dir `AOS_DIR` (default `.aos-pr-skills/state/`, #86). A cite reads
`<file>`, "<heading>". Skip a step whose section says "None: skip this step." `references/install.md` lists every cite.
`{{AOS_DOC_<X>}}` means the path set for `AOS_DOC_<X>` in `.aos-pr-skills/config/pr-skills.env`. If the key is not
set, the path is `.aos-pr-skills/policy/<x>.md`. `<x>` is the key's suffix in lower case with dashes
(`AOS_DOC_ISSUE_TRACKER` → `issue-tracker.md`). One exception: `AOS_DOC_AGENTS` defaults to `AGENTS.md` (#87).
A token is never in a code block with a language (shell, Python, JSON…); a plain fence that holds a prose template
may hold tokens.

## The primary checkout

**No session writes to the primary checkout; work goes in a worktree.** It owns the repo's `.git` (`git worktree
list | head -1`). Every seat reads the skills, the scripts and `<state>/` there.

1. There, never edit or add a file, never check out a branch or a commit, and never run `git checkout`, `restore`,
   `reset`, `merge`, `pull`, `stash` or `apply`. Work goes in a worktree ({{AOS_DOC_WORKTREES}}).
2. Allowed there: reads, `git fetch`, `git worktree add|remove`, and gitignored files (`<state>/`, `CLAUDE.local.md`).
   To read a file at another commit, use `git show <sha>:<path>`, never `git checkout <sha> -- <path>`.
3. `scripts/primary-dirty.sh` names each uncommitted file there, or a branch other than `main`. `pr-sweep.sh` prints
   its `PRIMARY|DIRTY|` line before the PR lines. `matches=origin/main` means the files are already on main. With
   `AOS_PRIMARY_LINK_CHECK` set (#62), a `PRIMARY|NODE_MODULES|` line says the primary's `node_modules` links point
   into a worktree, which `git status` does not show; the links break when that tree goes. Its `fix=` names the repair.
4. On either line, tell the director once (or the owner, with no director). Never clean it yourself: a file can be
   another seat's work.
5. With T3's auto-pull on (`defaultAutoPull`), T3 runs `git pull --ff-only` there when the tree is clean, on the
   default branch and behind its upstream: after each merge. A pull can fail after it writes the files and before it
   moves `HEAD`: the files then show as uncommitted (`matches=origin/main`), T3 stops its pulls, and seats read old
   skills and scripts there.

## Seat briefs

Every seat brief, and every brief file it points to, opens with `Use the <role> skill.` (for example `Use the
pr-merger skill.`), a probe or one-off seat too (#72). The seat loads it with the harness's skill loader, not by
reading `SKILL.md` as a file. Read the file only where the harness has no skill loader. A seat with no role skill (a
probe, a one-off run, a release): its first line names the repo policy doc to read first ({{AOS_DOC_TESTING}} for a
suite run). Your runbook's section for starting a seat adds the loader line.

## Script lines

- Never start a command with `sleep` (`sleep 60; gh pr checks`): the harness can block it, and each failed wait costs
  a turn at full context (#72). To wait for a condition, loop on the check: `until <check>; do sleep 5; done`.
- **Identity** (#168). The loader's BINDING line gives your seat, execution, skill, lane, parent and mode.
  Export `AOS_AGENT=<seat>`, `AOS_EXECUTION=<execution>` and `AOS_SKILL=<skill>` together for every write
  and every board call. Read-only lookup without a seat requires a unique binding. Never copy a parent's exports.
- Before every dispatch, including readers, run `aos_seats.py assign <skill> --parent <seat> --request <unique-id>
  --model <picked-model> --effort <effort>`. Reuse the request ID only to retry that dispatch. Give board
  coordinators `--lane <lane> --board <number>`. Add `--pr <number>` for adopters. Children inherit the lane.
  Pass the ASSIGNED ID to the child as `--seat <id>`. For a council or security slice use pr-review-subagent.
- Add later work with `aos_seats.py track --issue <n> --pr <p>`. Read history privately with
  `aos_seats.py show --execution <id>`. After the final report run `aos_seats.py end --seat <id>` when retiring.
- On any wake verify `aos_seats.py whoami --seat <id>` with your execution. If refused, stop owned tasks,
  alert the owner directly and do not rearm. Keep native runtime IDs out of public comments (#166).
- A wrapper on `PATH` (a `uv` shim, a spinner) can print a carriage return on stderr ahead of a script's first line.
  Trim each line before you match it, and decide by the exit code where the script gives one.
- `T3|…` lines print only under T3: do each, in order, as your runbook's opening part says.

## Compaction

A seat compacts at a safe point after a seat notice (end of a wake, between steps; never mid-merge, mid-dispatch or
mid-test-run), as your runbook says (#75). Repo rules: {{AOS_DOC_PR_SEATS}}, "Compaction". Write your handoff
first; your skill's "Context" step may say to hand off instead. After it, do not load your skill again (#81): run
`scripts/aos-read-protocol.py <role> --seat <id> --recover` and read its output. Tools stay loaded after a compaction. Do not search for
or load them again (#103). No seat compacts another.

## The PR plan

The coordinator writes two lines in each draft PR body when it cuts the PR:

```
Test plan: <the checks to run on the final head>
Review depth: <the review class, and its row in the depth table>
```

1. The coordinator sets both from the batch's review class and the highest priority of its issues.
   {{AOS_DOC_TESTING}}, "Test economy", gives the test plan. {{AOS_DOC_PR_REVIEW}}, "Review depth", gives the row.
2. The implementer runs the test plan. The review owner reviews to the depth. Neither needs a per-PR instruction.
3. When the batch changes (an issue added, a new class of file), the coordinator writes the lines again.
4. A higher class or priority in the PR always wins over the lines. The seat that finds it says so on the
   PR, and uses the higher plan.
5. A PR body with no plan lines uses each skill's default.

## Signatures

`AOS_AGENT` is your stable seat ID. The tag writer appends the configured human footer (#168).
Never add a signature yourself. Do not put thread, environment or session IDs in public text.

## Posting a tag

A protocol comment is a top-level PR comment opening with one tag at line
start (scripts miss body edits and review-thread replies).

```
<!-- @aos action=<action> skill=<skill> agent=<seat> v=2 [head=<sha>] [ids=<id>,<id>] -->
```

1. Post with `scripts/aos-tag.sh <pr> <action> --body-file <f>` (plus `--head`, `--ids`, `--for`, `--lane`),
   never by hand. One action per comment. The script appends your signature: do not write it in the body.
2. Read the raw body back by comment id.
3. Use `--body-file` for any comment with backticks or a tag.

A `head=` that is not the PR head is stale. Fields and recovery: `references/tags.md`.

## Actions

| action | posted by | fields | means |
| :--- | :--- | :--- | :--- |
| `assign` | coordinator | — | names implementer and review owner |
| `review-claim` | review owner | — | owns the review; body = prescope |
| `review-release` | review owner, or coordinator for a dead one | `for` (optional) | releases the claim |
| `round-start` | review owner | `head` | a review round is in flight |
| `verdict` | any reviewer | `head` | first line **BLOCKS**, **NON-BLOCKING** or **LGTM** + one sentence |
| `finding` | any reviewer | `head` | merge-blocking findings, numbered |
| `finding-ack` | any agent but the finder | `ids`, `head` | one ack clears the named findings |
| `hold` | implementer | — | fix round in flight: do not merge |
| `hold-clear` | the hold's poster, or coordinator for a dead one | `head`, `for` (optional) | round over; `head` final |
| `signoff` | review owner | `head` | landable, head final |
| `reopen` | anyone | — | cancels the standing signoff, with why |
| `split-request` | implementer or reviewer | — | coordinator re-triages |
| `issue-claim` | `scripts/aos-claim-issue.py`, on the issue | `pr`, `for` (optional) | the open PR linking the issue (`references/tags.md`, "Issue claims") |

Board actions: `references/active-board.md`.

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
| `ci-signoff` | review owner at signoff, when {{AOS_DOC_PR_MERGE}} says so; else the merger | starts a CI run on the PR's head, so CI runs while the PR waits. The merger adds it on a `--bring-forward` landing. To reopen, remove it and post a `reopen`; the merger does that itself on a landing red |
| the repo's CI labels | the owner only | {{AOS_DOC_TESTING}}, "Full suite and merge gates". No seat touches one |
| `ready`, `held`, `lane:<x>`, `active-board`, `design-wanted`, `off-board` | see the board | `references/active-board.md`, "Labels" |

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
