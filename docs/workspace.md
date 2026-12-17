# Local artifacts and temporary checkouts

The `workspace.access` operation resolves the active caller, handoff freezes,
holds and scope membership. The machine that owns the checkout resolves the
path and performs Git operations. Fleet records contain no checkout paths.

| Command | Result |
| --- | --- |
| `aos workspace scratch` | A private directory for this logical seat. |
| `aos workspace scratch --pr 7` | A shared PR directory. Select one of `--pr`, `--issue`, `--lane` or `--fleet`. |
| `aos workspace create check --base origin/main` | A clean detached worktree at the locally resolved commit. Default base is the primary checkout's HEAD. |
| `aos workspace inspect` | Primary checkout path, branch, commit and dirty status. Add a name to inspect a managed worktree, including ignored files. |
| `aos workspace cleanup check` | Check removal safety. Repeat with `--yes` after stopping all users of the checkout. |

The primary checkout holds the self-ignoring, owner-only `.aos-work/`
directory. Scratch data survives removal of a linked worktree. Unenrolled
lab workspaces use their own artifacts directory and cannot create worktrees.
Directory permissions separate OS users. Seats sharing an OS account cooperate
on access. The CLI cannot isolate another process under that account.

Names are single identifiers scoped to the calling seat. Creation resolves
the base once, disables Git hooks and rejects tracked symlinks named
`node_modules`, `.venv`, `venv` or `vendor`. Dependencies remain uninstalled.
No checkout receives files from the primary worktree. Install dependencies
separately inside each tree using the project's lockfile. Never share a
writable `node_modules` directory with the primary checkout. A package
manager can follow the link and replace the primary checkout's tool links.

## Separate Git directories

For a non-bare clone created with `--separate-git-dir`, use the same
`pr-skills-primary` file as 0.8.5. Git's worktree listing can identify
the external metadata location instead of the primary checkout. From the
trusted primary checkout, record its absolute path once and again after
any move.

```sh
(
  set -eu
  root=$(git rev-parse --show-toplevel)
  common=$(git rev-parse --path-format=absolute --git-common-dir)
  test -f "$root/.git"
  test "$(git rev-parse --absolute-git-dir)" = "$common"
  tmp=$(mktemp "$common/pr-skills-primary.XXXXXX")
  printf '%s\n' "$root" > "$tmp"
  mv -f "$tmp" "$common/pr-skills-primary"
)
```

AOS verifies the primary checkout's Git file points directly back to the
common directory. A missing or incorrect marker in a separate non-bare
directory stops primary lookup. Always record the marker, including when
the external directory itself is called `.git`, since that name alone is
indistinguishable from a conventional checkout. A bare clone keeps its
shared files in the Git directory's parent and has no primary working tree.

## Cleanup

Cleanup never forces Git removal. It checks the recorded directory identity,
original commit, common repository, detached status, index, untracked and
ignored files, active Git operations, locks and the calling process's current
directory. A process killed during creation can leave a worktree without a
matching marker. Inspect it manually. An unrecognized tree stays in place.
Cleanup cannot prove that another shell or task has stopped using a checkout.

## Worktree checks and plans

| Command | Result |
| --- | --- |
| `aos workspace size --warn-gib 50` | Count allocated bytes for managed trees across this checkout. Supply a name for just one tree owned by this seat. The default threshold is 50 GiB and zero disables warnings. |
| `aos workspace dirty --base-branch main --max 10` | Check the primary branch, changed paths and dependency links in the checkout. Exit 1 on any finding. The branch defaults to `AOS_BASE_BRANCH` from the environment or `main`. |
| `aos workspace prepare check` | Check for a clean start at the recorded detached commit. Exit 1 for edits, a branch or a different commit. Repository setup stays manual. |
| `aos workspace link check '*.local.md'` | List matching untracked top-level regular files missing in the target. Quote globs. This includes ignored files and dotfiles. Only names are returned. |
| `aos workspace prune --days 7` | Preview this seat's managed trees against the cleanup checks. Flag private scratch for review when the newest item is at least seven days old. |

All five commands leave the checkout and artifacts unchanged. Size runs on
demand. It counts hard links once, skips other devices and never follows
symlinks. It excludes Git's common object store. Dirty counts staged and
unstaged changes by path and includes untracked, nonignored files. It does
not compare the findings to a remote branch or run a package manager.
The dependency sweep checks root and nested dependency aliases, including
ignored paths. For each `node_modules`, it examines direct package links,
scoped packages and `.bin` entries for broken targets and links outside
this checkout, including managed or nested worktrees. It skips installed
package internals. Inspect any findings before pruning a checkout.
The `--max` limit applies to each list. The counts include omitted paths.

Git checkout and status disable hooks, file system monitors and external
filters. Files normally expanded by filters can remain pointer files. Check
the project's requirements before building. Prepare does not run a package
manager, execute a setup script or install dependencies. Link excludes
directories, symlinks, dependency names and existing paths in the target.
It never copies or links a file, including local configuration.

Prune leaves shared scratch, reports, unmanaged checkouts and other seats'
files alone. It makes no forge request and draws no conclusion about issue
or PR closure. The age option applies only to private scratch. Review that
directory by hand. Use `aos workspace cleanup NAME --yes` for each eligible
tree after confirming its users have stopped. Cleanup repeats its checks.
