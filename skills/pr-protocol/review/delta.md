# Review a delta

Use a full clone with Git 2.38 or later. Call `review_delta <pr> <reviewed> <new> <branch>`.
Use the verdict's full SHA, the full head from `aos report pr:<n>` and the base branch.
If the head moved, refresh the report. Stop on a Git error.

```sh
review_delta() (
    pr=$1 reviewed=$2 new=$3 branch=$4
    root=$(git rev-parse --show-toplevel) && cd "$root" || return 2
    git fetch origin "+refs/pull/$pr/head:refs/aos-review/$pr" \
        "+refs/heads/${branch}:refs/remotes/origin/$branch" || return 2
    base=$(git rev-parse "origin/$branch") || return 2
    [ "$(git rev-parse "refs/aos-review/$pr")" = "$new" ] || { echo "Head moved: not $new"; return 1; }
    echo "Reviewed $reviewed · new $new · base $base"
    git cat-file -e "$reviewed^{commit}" || return 2
    if ! git merge-base --is-ancestor "$reviewed" "$new"; then
        echo "History rewritten. Compare the two patches:"
        old_base=$(git merge-base "$base" "$reviewed") || return 2
        new_base=$(git merge-base "$base" "$new") || return 2
        git range-diff "$old_base..$reviewed" "$new_base..$new" || return 2
        stats=$(git diff --no-renames --numstat "$reviewed" "$new") || return 2
        binary=$(printf '%s\n' "$stats" | grep '^-') || [ "$?" = 1 ] || return 2
        [ -z "$binary" ] || printf 'Binary files that differ from the reviewed head:\n%s\n' "$binary"
        return 0
    fi
    echo "Authored commits:"
    git log --no-merges --reverse -p "$reviewed..$new" "^$base" || return 2
    merges=$(git rev-list --merges --reverse "$reviewed..$new" "^$base") || return 2
    for merge in $(printf '%s\n' "$merges"); do
        echo "Resolution in $merge (no diff and no conflicts means a clean merge):"
        conflict=0
        result=$(git merge-tree --write-tree --name-only "$merge^1" "$merge^2") || conflict=$?
        [ "$conflict" -le 1 ] || return 2
        tree=$(printf '%s\n' "$result" | head -n 1)
        git diff "$tree" "$merge" || return 2
        [ "$conflict" = 0 ] || { echo "Conflicts in this merge:"; printf '%s\n' "$result" | sed 1d; }
    done
    behind=$(git rev-list --count "$new..$base") || return 2
    echo "Behind base: $behind commits"
)
```

- **Authored commits** are the changes the author made since the review.
  Read them in full.
- **Resolution** shows how each merge differs from Git's automatic merge.
  No diff and no conflicts means a clean merge. A diff is the conflict
  resolution plus any hand edit. Read it in full. Conflict markers on the
  left side are expected.
- **Conflicts** lists the files that Git could not merge, then its messages.
  For a binary file, or a file that one side deleted, Git keeps one side and
  leaves no markers. A resolution that keeps the same side shows no diff.
  Compare each listed file without a diff with both parents:
  `git diff <merge>^1 <merge> -- <file>` and `git diff <merge>^2 <merge> -- <file>`.
  If no file is listed, read the messages.
- **History rewritten** means a rebase or force push. Read the range-diff.
  A change in the patch needs a full read of that part. Range-diff does not
  compare the content of binary files, so the files that differ are listed
  after it. A change on the base branch can also list a file.
- **Behind base** is advice. Tests on an older base do not cover the
  current base. See `aos read pr:landing.md` (Check generated files).
- A recheck covers the delta. It needs no new cold read unless the brief, a
  ruling or the security rules ask for one.
- Base changes that came in through a merge are not the author's work.
  They were reviewed in their own PRs.
