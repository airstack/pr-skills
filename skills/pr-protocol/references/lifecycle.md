# Lifecycle, watching and the sweep

Contents: Watching · Lifecycle · Coordinator sweep. Core rules: `SKILL.md`.

## Watching

- One PR: `OP|watch-pr`. Its scripts: `scripts/pr-thread-watch.sh --poll 60 <pr>`. The coordinator's queue:
  `scripts/pr-sweep.sh`.
- No event-stream monitor: run the thread watch with `OP|background` and `--until-change --state <file>`; it exits on
  its first new line. Restart it after each wake with the same state file.
- The sweep exits only on `WATCH-END|rearm` (`OP|background`, long watches). Pair it with a background command that
  exits on the watch file's first new line.

## Lifecycle

```
scheduler:   reserve scope and assign PR owner
PR owner:    verify issue → draft PR → bind PR → assign implementer
implementer: verify premise → build → push → mark ready
PR owner: read thread once → PRESCOPE in claim (docs-only → 1 round;
             code → N rounds, a fresh read if owner or subagent edited;
             complex code → a cold-read round last) → subagent per round
finding:     reader attests, PR owner posts finding + BLOCKS verdict; implementer: hold →
             fix → ack by id → clear
signoff:     owner posts verdict + signoff (head=), releases. Label and CI
             only when {{AOS_DOC_PR_MERGE}} says so: the PR goes
             SILENT, queued for a batch
batchable:   signoff on current head, no open finding, no hold, no activity
             since signoff (release and a finding-ack at the signed head
             exempt, #45), suites not known-red
             ← aos-status READY
PR owner:    enqueue authorized head with dependencies
root:        claim current offer → one merger. Lanes never grant a merge
merger/PR:   as is (default): no conflict → merge the signoff head; no CI
             unless {{AOS_DOC_PR_MERGE}} says so;
             main gated after the wave ({{AOS_DOC_PR_MERGE}}, "Merge
             economy")
             --bring-forward (per repo policy and dependencies):
             `gh pr update-branch` → merger checks the shape itself
             (aos-status refuses the merged head): signoff head = FIRST
             parent, second parent on `origin/<base>` → verify → add
             ci-signoff (the ONE CI run) → green → merge
conflict:    the sweep's CONFLICT on a signed-off PR → PR owner posts
             action=reopen. At landing: CONFLICTING or update-branch
             refuses → the script names the paths → action=reopen.
             Both → implementer merges `origin/<base>` onto
             the signoff head (one merge commit, conflicted paths only),
             posts hold-clear → RESOLUTION VERIFY, never a fresh round
resolution   `resolution-verify.sh <signoff head> <merged head> --base
verify:      origin/<base>` (exits 2 without `--base`). CLEAN: owner
             gets plan and fresh reads at the merged head. READ: a
             reader over those hunks only (the last owner with its reviewer;
             preserve all required reader slots)
CI red:      (--bring-forward only) a non-suite step failure is re-run once
             by the script. A suite red: label removed, action=reopen,
             batch stops; PR owner routes the fix and re-signoff
reopen:      anyone (removing ci-signoff where present); sweep shows
             REOPENED on a label drop, REVIEW once unsigned
split:       action=split-request → scheduler re-triages the issues
```

## Coordinator sweep

Each tick is all script; limits are coordinator config. One flag per PR. What each flag means: the
`scripts/pr-sweep.sh` header. PR owner recovery uses pr-owner `references/fixes.md`. The scheduler handles only its queue.
