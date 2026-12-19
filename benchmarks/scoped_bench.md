# Scoped-work trial driver

Offline tooling for the end-to-end evidence in scoped-work §7 and scoped-runtime §7.
It starts no model, thread or forge call. It makes prompts and run sheets, checks a
workspace for skill contamination, runs acceptance commands and scores the JSON
observations that you supply. Live runs need explicit user approval. A run that uses
Astra also needs approval for the cross-provider read.

Run everything from the checkout root: `python -m benchmarks.scoped_bench <command>`.

## What is frozen

`benchmarks/scoped_manifest.json` is built by `scoped_manifest.py` and carries a sha256
digest. It holds the fixture commit and neutral-base rules, issue batches with
acceptance commands, expected obligations, lane capacities, model and effort per role,
CI settings, cutoffs, metric definitions, every prompt template, thresholds and a seeded
arm order for each triple. The driver refuses a manifest whose digest does not match.
`manifest --check` proves the file equals the builder. To change anything, edit the
builder, rewrite the file, review the new digest and start a new series.

`manifest --no-cross-provider --write FILE` makes the same manifest with Opus in place
of Astra, if the user declines the cross-provider reads.

## Arms

| Arm | Runtime | Skills | Tools allowed |
| --- | --- | --- | --- |
| `ordinary` | no | none | git and gh |
| `report` | released candidate | none | git, gh, `aos report`, `aos watch` only |
| `aos` | released candidate | installed | the installed role skills |

All three arms get the same issues, models, effort, tests and CI. The prompt differs only
in a short tools sentence. The AOS prompt names the role skill and never restates its
steps.

## Stages

Run in order. `score` prints the next step and stops when a threshold fails.

1. **smoke**: one PR, full AOS only, outside the matched pairs. It must show five
   workflow calls, one watch at most, zero admin or unexplained turns, and all evidence.
2. **simple**: one issue, one PR, one owner, one reader. Five variants of a small pure
   helper in the style of the existing `triple.py`.
3. **batch**: two issues closed and one background issue left open, one PR, a shared
   file and test.
4. **director**: three PRs, two on `greet.py`, one scripted correction, one delayed reviewer dispatch.
5. **lanes**: ten issues, three lanes, a correction, a delayed reviewer dispatch and a failed front
   candidate. Unfinished work counts at the cutoff.

Each stage after smoke is five matched triples of three arms. `plan` lists the trials,
the arm order, the models and the sessions each needs. A `simple` triple is 6 sessions.
The smoke plus simple stages together need 32 sessions. Stop at any failed stage. Fix
upstream, review, tag and begin a new series.

## No-skills control

The frozen source commit tracks `.agents`, `.claude`, `.aos-pr-skills`, a skill-aware
`AGENTS.md` and `README.md`, a test that needs the installed skills, and history that
holds all of them. So no arm uses that checkout. Instead:

- The neutral base is the fixture commit minus those paths, with neutral `AGENTS.md`
  and `README.md`. The manifest records its tree digest. `base-digest --repo
  ../pr-skills-test-repo` recomputes it with read-only git calls.
- Use the private test repository. For each arm, restore the fixture in a clean
  checkout, add the arm files and commit on top of the current main. Never rewrite
  shared history. Use new issues and the default branch for closure.
- The current manifest pins the launcher to `.aos/aos`. Clear `AOS_DIR` and omit
  `.aos.env`. For an older series, pass its original file with `--manifest FILE`.
  Manifests without `fixture.runtime_dir` use `.aos-pr-skills/aos`. Never mix layouts.
- Track the released runtime for `report`, the released runtime plus skills for
  `aos` and neither for `ordinary`. Do not commit local machine settings or state.
- Use a fresh `--depth 1 --single-branch` clone of main. Earlier trials remain on
  the remote. Exclude a run if a participant consults that history.
- Put clones in a directory with no skill or context files in any parent. Skills at
  user level (`~/.claude`, `~/.agents`, `~/.codex`) also count.
- Record the skills the live session lists. A `pr-` or `aos` skill in a no-skills arm
  makes that observation invalid.

`check-workspace` checks the base digest, forbidden overlay paths, the installed tag,
clean git state, one visible commit, refs other than `main`, and context files in
parents and home. It cannot see harness plugins. Check the session's own skill list.

Current `report` and `aos` arms also require a locally resolvable
`refs/remotes/origin/HEAD` with valid shared `.aos/config/config.jsonc`.
For an explicit-branch clone missing that ref, run `git remote set-head origin --auto`
after fetching the default branch. Repeat the offline check before launch.
Historical manifests using `.aos-pr-skills` keep their original checks.

Confirm token counts for every smoke participant before the matched trials.
Count only commands actually executed as tool violations. A suggestion printed
by report or watch does not count as a call.

## One trial arm

```sh
python -m benchmarks.scoped_bench plan --workload simple
python -m benchmarks.scoped_bench runbook simple-1 ordinary
python -m benchmarks.scoped_bench template simple-1 ordinary --series s1 --out obs/simple-1-ordinary.json
python -m benchmarks.scoped_bench check-workspace CLONE --arm ordinary \
    --skills none --into obs/simple-1-ordinary.json
python -m benchmarks.scoped_bench prompt simple-1 ordinary owner --issues a=21
# run the thread by hand in T3, then:
python -m benchmarks.scoped_bench accept simple-1 CLONE
python -m benchmarks.scoped_bench score obs --series s1
```

For `report` and `aos`, add `--tag vX.Y.Z-rc.N --commit SHA` to `check-workspace`. It
records the tag, runtime digest and policy digest. `prompt --digest` prints the prompt
hash. The template already holds the top role's hash.

Fill each remaining null in the observation from the forge and the T3 usage record.
Add one participant entry for every extra session, including failed attempts and
children. Tokens mean input, output, cache read and cache write together. Leave a
value null when you cannot measure it. `score` treats null as unknown.

## Directed reviewer dispatch

Use this [operator procedure](../docs/specs/2026-12-18-delayed-review-dispatch.md)
for manifests with `delayed_dispatch`. Older `missed_wake` manifests still
require actual interruption. Start a new series at smoke after changing the
manifest. Preserve all earlier observations and results separately.

On the same POSIX host, install the helper once before starting each director
or lanes arm. Use a fresh clone and linked worktrees sharing its Git directory.
From the upstream checkout with `CLONE` set to the trial clone, run

```sh
common=$(git -C "$CLONE" rev-parse --path-format=absolute --git-common-dir) &&
test ! -e "$common/review_dispatch.json" &&
test ! -e "$common/review_dispatch.py" &&
install -m 600 benchmarks/review_dispatch.py "$common/review_dispatch.py"
```

The first owner's request selects a PR. The call waits ten minutes. A retry for
that PR waits only the remainder. Other PRs proceed immediately. Never replace
the helper during a run. Never reuse the clone or reset the receipt. Record any
progress on other ready PRs during the hold. Include wait time and harness calls
in the totals. Do not send a reminder or explain the injection to participants.

Copy `pr`, `started_ms`, `released_ms` and `held_ms` from
`$common/review_dispatch.json` into `dispatch`. The hold uses a monotonic clock.
Use Unix milliseconds for the other times, including `ready_ms` from the forge
and the earliest reader launch for that PR in `reader_ms` from thread activity.
Verify the selected PR belongs to this trial, dispatch calls precede review,
no earlier reader bypassed the gate and no operator nudged the agents. Set
`verified` true only after checking. Mark `injections.delayed_dispatch` true
for the completed injection. Verify a subsequent independent verdict on the
correct head before marking `recovered.delayed_dispatch` true for AOS.

If the hold completed but no reader launched for that PR by cutoff, leave
`reader_ms` null. Record the verified hold, unfinished work and failed evidence.
Cite the thread and forge records in `dispatch.no_launch_evidence` and set AOS
recovery false. An unobserved launch time alone remains unknown.

Record an agent bypass with `verified` false, a missed obligation and failed
recovery. Leave missing measurements null and explain operator setup failures
in the void record. Preserve evidence privately. The helper simulates delayed
dispatch only. It cannot qualify resumption of an interrupted running reviewer.

## Scoring

`score` reads every `*.json` under a directory for one series. An observation counts
only if it passes validation: manifest digest, base digest, clean workspace, no pr
skill in a no-skills arm, zero aos or skill use in a restricted arm, a released
candidate tag, assigned models and effort, the expected prompt hash and applied
injections. Invalid and voided files are listed and never count. A rerun needs the
earlier file to carry a `void_reason`. Several unvoided attempts are invalid. The
candidate tag, commit, runtime digest and policy must not change inside a series.

Simple, batch and director workloads must show, for AOS against ordinary tools: lower
median total tokens, median elapsed time no slower, no loss of required evidence in
any matched triple, no lower count of reliable triples and no more missed obligations.
Lanes must show at least as many resolved issues per hour, no higher cost per
resolution and no greater maximum stalled age, with a strict gain in one. The same
rules run for report against ordinary and AOS against report. `recommendation` then
picks `aos`, `report-only` or `ordinary`. AOS wins only when it beats ordinary and
report-only. This follows the design's rule to prefer the cheaper arm when the
actions add no measurable benefit.

### Release qualification v2

The [release decision](../docs/specs/2026-12-18-release-qualification.md) is
separate from those comparisons. Preserve the manifest from each older series
and pass it with the global `--manifest` flag to reproduce its original verdict.

Run smoke and all five matched triples per workload. Keep one candidate and
policy. Use one PR for the batch, including its background link. In director and
lanes, use one PR per closing issue. Only the reader of the new `--times`
option requests the scripted correction, once. Follow the frozen reader prompt.
If it includes the fallback and the default is present, verify the reader requested
a missing example. Check the request on the old head, the change in the diff and
approval on the new head. Initial approval alone cannot demonstrate recovery.

For each AOS arm, verify the merged PR count, resolved issue count, all required
evidence and zero missed or unfinished work. Check the reviewed SHA and independent
reader. A plain comment alone cannot prove signoff. Check each injection happened
and fill `recovered` separately for the corrected review, resumed work and failed
front. Set `telemetry_verified` only after reconciling both collector positions,
PR links, reviewer identity and unmatched delivery operations. Record explained
gaps in private notes. Set a failed check to false and leave unknowns null.

With `directed_scheduling`, record `scheduling_turns` and `scheduling_evidence` in every director and lanes arm.
Use zero and an empty list when none occurred. For each turn record a distinct private note with role,
session reference and the decision verified on the board or forge. Count a director or coordinator
establishing the shared board once, allocating work or revising a decision on new evidence.
Count calls in one model response as one turn. Charge mixed administrative turns, duplicate plans,
failed writes without a decision and planning by other roles to `effort.admin_turns` only.
Keep all calls, time, participant turns and tokens in the totals. See the
[accounting rules](../docs/specs/2026-12-19-director-scheduling.md).

Record actual workflow calls. In `workflow_prs` fill one row per PR in issue
order. Count each shared call once against the first affected PR. Counts must
sum to `calls.workflow`, which also supplies the count for a single PR.
Above five on any PR, set its `reason` to
`missing_fact`, `correction`, `redundant_read` or `other` with `detail`.
Use the aggregate checks to investigate excess calls. Watch, monitoring, admin,
override, queue reread and smoke usage and unexplained-turn limits remain hard
requirements. Count hosted runs including retries. Director allows four, lanes
twelve, and other workloads one.

Record failed controls with their counts and evidence. If the cutoff comes before
a role or injection is reachable, record elapsed seconds at cutoff, unfinished
work and failed evidence. Keep only actual participants. Mark unreachable injections
false. Map each absent role and injection ID to an evidence note in
`unreachable_roles` and `unreachable_injections`, respectively. A documented
control failure counts. A documented AOS stall stops the series. If an operator
skipped a reachable injection, review the invalid record and retain it with a
void reason before repeating the arm. Only a record that fails validation can be voided. Never void a poor outcome.

Follow `next`. Fill missing mandatory evidence before continuing. A hard failure
stops the series even when earlier observations are missing. Review all comparative
regressions before adoption. Unknown performance stays unknown. Only a qualification
pass exits zero.

## Limits

- The driver depends on the operator for counts it cannot read: tokens, cost,
  calls, stalled age, missed obligations and the forge facts behind each evidence flag.
- Thresholds follow the specs. Applying the simple-work rule to batch and director
  workloads, and the scale rule to lanes, is a choice made here. Review it before the
  first live run.
- The two reader-prompt corrections and the operator injections are scripted but not
  automated. Mark each applied injection in the observation.
- The idle and active monitoring budgets (500 and 1,000 requests) belong to the
  simulated replay in C exit tests. Lanes only watches the live rate.
- Raw transcripts stay private. Publish only the aggregate `score --json` output.
