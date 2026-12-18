# PR and fleet reads

> Historical managed workflow. The scoped CLI replaces the old `pr` routes, including `pr landing`, `pr known-red` and `pr sweep`. For current work use `aos pr status N`, `aos report` and `aos pr merge --help`. See [review policy](scoped-policy.md) and [migration](../migrations/v0.9.0/README.md).

The local views use one read-only state snapshot. They do not poll GitHub,
start the watcher or approve a merge. Global options go before the command.

```sh
aos --repo-root . --operator project status
aos --repo-root . --operator pr status 7
aos --repo-root . --operator pr sweep --lane deploy --limit 10
```

| Command | SDK operation | Evidence |
| --- | --- | --- |
| `project status` | `project.status` | Active seats and assignments, open PR count, reserved issues, landing phases, handoffs, pause, pending effects and decisions. |
| `pr status N` | `project.pr` | Recorded head, issue links, signals, assignment, review and signoff at that head, merge holds and landing phase. |
| `pr sweep` | `project.sweep` | Open PRs ordered by number, up to 40 per page. A lane filter uses the current assignment. |

Operators and supervisors can inspect these views. An owner can inspect
its assigned PR. Check `fresh`, `age_ms` and `generation`. An uninitialized
source has a null open count. A snapshot older than 120 seconds is stale.
An incomplete inventory or an individual PR gap sets `incomplete`.
Check `gap_count` for the number of PR gaps. An individual PR can still
be fresh when another PR failed. Never assume a missing PR closed on
the strength of an incomplete sweep.
Refresh explicitly with [scheduler sync](scheduler.md) when needed.
For another sweep page pass the returned `--after` and `--generation` with
the original filter. A generation mismatch requires restarting the sweep.
Reservations and local verdicts can still change between pages.

`signed_plan` means a local signoff record matches the recorded head,
owner and plan. Review activity, remote holds and landing policy need
fresh verification before acting. See [review and landing](review.md).

## Direct forge reads

Supply `--repo OWNER/REPOSITORY`. An enrolled checkout verifies its
repository identity. All forge requests are queries. Only briefs and
review packages create local artifacts in private PR scratch space.

```sh
aos pr brief 7 --repo org/repo
aos pr closing-intent 7 --repo org/repo --expect 42 --expect 43
aos pr collisions 7 8 --repo org/repo
aos pr stack 7 8 --repo org/repo
aos --repo-root . --operator pr review-package 7 --repo org/repo --head "$sha"
```

- **Brief** uses the [issue plugin's bounded PR reader](issues.md).
- **Closing intent** checks GitHub's closing references, the PR body and
  commit messages using the landing rules. Repeat `--expect` for an exact
  set or pass `--none` for an empty one. A disagreement returns `ok=false`
  and exits 1. More than 100 commits or links requires separate inspection.
- **Collisions** compares complete path sets, including a rename's old path.
  Without numbers it selects all open non-drafts from at most 100 open PRs.
  It checks at most 24 PRs and 3,000 file entries combined. The ordering
  hint puts colliding PRs first, then wider changes first.
- **Stack** takes two to 24 PRs from bottom to top. It checks each base
  branch, its tip and the common ancestor. Exit 1 and `next` identify the
  first PR missing its lower head. A moved or mismatched base stops the read.
- **Review package** needs the exact Git objects already available in the
  enrolled repository. It builds a net diff from the forge merge base or
  the reviewed ancestor supplied via `--since SHA`. A fix round containing
  a base merge includes those changes. Use the full package for cold reads.
  The tool rechecks the PR and atomically publishes a file named by its
  SHA-256 digest. Output over 16 MiB is refused after Git produces the diff.
  Supply the resulting file to `aos review plan`.

Stack, collision and review-package checks currently require open PRs from
the same repository. A failed or partial read gives no approval signal.

## Local advisory checks

These commands read local inputs. Neither records an approval, modifies
a grant, waives a landing gate or contacts GitHub. Both print JSON.
Invalid arguments and unreadable inputs exit 2.

### Resolution merges

Run in the checkout with the relevant commits already present. Specify
the PR's own base, including for a stacked PR. With `--repo-root`, the
command uses the enrolled primary checkout.

```sh
aos pr resolution --scope HEAD --base origin/main
aos pr resolution "$signed" "$resolved" --base origin/main --out read.diff
```

- Scope returns `AUTHOR` with the conflict paths or `NONE`.
- Verification requires the signed commit as first parent and a second
  parent on the specified base. A different shape returns `STOP` and
  exits 1. Other results exit 0.
- Git replays the merge in a temporary object store. `extra` names hand
  edits outside the conflicts, including whole-file reversions that a
  combined Git diff can omit. `CLEAN` means the changed lines over the
  second parent match the reviewed changes from the common ancestor.
  `READ` lists paths needing inspection. `--out` creates a new private
  file containing both diffs only for a `READ` result.

Use Git 2.38 or newer, SHA-1 repositories and built-in merge drivers.
Replay refuses custom merge normalization, non-UTF-8 or multiline paths,
more than 256 paths per list or a review report above 16 MiB. Non-text
hand edits need manual inspection. There is no automatic fetch.

### Known gate failures

```sh
aos pr known-red --log gate.log \
  --entry 'tests/test_a.py::TestCase::test_one::expected 10 items'
```

Pass one complete UTF-8 gate log, or `--log -` for stdin. The limit is
8 MiB and 100,000 lines. Repeat `--entry` up to 256 times. Each entry
needs the file path, exact test name (including a Vitest suite chain)
and at least ten characters from its failure message. The runner must
print one untagged `GATE-PARTS|py,web` plan after all test output and one
result per part, such as `GATE-PART|py|fail` and `GATE-PART|web|pass`.
Use `-` for a stream without a shard prefix.

Exit 0 means every observed failed test matched and the part results
and run summaries agree. `matched` and `not_seen` use one-based entry
positions. Exit 1 reports a discrepancy, an unmatched failure or no
verified failed tests. Only pytest and Vitest formats are recognized.
A separate non-test failure inside an already failing part can be
invisible to this parser. Keep the original log for diagnosis.
