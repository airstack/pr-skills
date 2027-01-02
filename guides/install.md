# Install pr-skills

Use this guide for a repository without pr-skills. To upgrade from 0.8, follow
`migrations/v0.10.0/README.md` in the release checkout. The 0.9 release candidates were abandoned.
Never install one. They have no upgrade path.

Install only from a published `v*` tag. Never install from `main`.

You need:

- Linux and a local disk with at least 5 GiB free
- Git
- Python 3.15, with no extra packages
- The GitHub CLI `gh`, signed in to each account that the configuration names

## Install

Run these commands in the primary checkout of your repository. This is the main clone, not a linked worktree.
Set `TAG` to the release you want. If `../aos-release` exists from an earlier install, get the new tag there
instead of the clone: `git -C ../aos-release fetch origin tag "$TAG"`, then `git -C ../aos-release checkout "$TAG"`.

```sh
TAG=v0.10.48
git clone --branch "$TAG" --single-branch https://github.com/airstack/pr-skills.git ../aos-release
../aos-release/scripts/install.sh "$PWD" "$TAG"
.aos/aos --version
```

A new install pins the series (`"aos": "0.10"`). The installer selects the named release for every checkout on
this machine that uses the series. Append `--exact` to the install command to pin only this checkout to `0.10.10`.

Then register the project.

```sh
.aos/aos project init --id <project id> --name <display name> --alias <machine alias>
.aos/aos config
```

- **ID, name and alias** use letters, digits, `_` and `-`. They start with a letter or digit and have at most
  64 characters. Spaces are not allowed.
- The project ID is permanent. Use a different ID for each project. Checkouts with the same ID on one machine share one
  store. That is right only for clones of the same project. `~/.airstack/aos/projects.json` lists the IDs in use.
- The alias names this machine in public markers, for all projects on it. Never use the hostname. Without `--alias`, AOS
  keeps the existing alias, or asks for one on a new machine. A new `--alias` changes it for every project.

You can delete `../aos-release` afterward.

### If you use T3 Code

We recommend the T3 MCP connection. It is faster than the `t3` command and reads threads in pages. Without it, a project
with many threads can time out. It is off by default. Turn it on once per machine:

```sh
.aos/aos t3 mcp enable
```

- It creates a sign-in with full access to T3 and stores it in `~/.airstack/aos/t3/`, readable only by you.
- It covers all projects on this machine.
- `.aos/aos t3 mcp disable` revokes the sign-in. If it prints a cleanup warning, follow it. The sign-in may still be active.
- To keep MCP off and hide the suggestion, set `{"t3": {"mcp": "off"}}` in `.aos/config/runtime.jsonc`.

An agent that does the installation asks the user first. See
[T3 Code](https://github.com/airstack/pr-skills/blob/main/docs/t3.md).

### What the installer writes

| Path | Content | Commit it |
|---|---|---|
| `.aos/config/project.jsonc`, `.aos/config/runtime.jsonc` | Settings, with the version pin `aos` | Yes |
| `.agents/skills/` | The skills. `.aos-skills` records their version and hashes. | Yes |
| `.claude/skills` | A link to `../.agents/skills` | Yes |
| `.gitignore` | A line for the launcher | Yes |
| `.aos/aos` | The launcher | No |
| `~/.airstack/aos/` | The installed version and all state | No, it is outside the repository |

If you set `docs.pr` to another directory, commit that directory too.
Add `.aos/config/runtime.local.jsonc` to `.gitignore`. It holds your local overrides.

Linked worktrees use the primary checkout's launcher and settings.

Command logs are off by default (`log.level` is `off`). To record writes, waits and `--help` calls, set
`{"log": {"level": "info"}}` in `.aos/config/runtime.jsonc`. Command summaries and session analysis need these logs.
See [log levels](https://github.com/airstack/pr-skills/blob/main/docs/telemetry.md#command-logs).

Next, run `aos read aos:setup.md` to connect the repository, accounts and policy documents.

## Choose Python or another location

The installer looks for `python3.15` and then for `python3` with version 3.15. It uses the base interpreter behind
a virtual environment. To select one, set an absolute path:

```sh
export AOS_PYTHON=/absolute/path/to/python3.15
```

The installed version keeps this path. If Python moves, restore it there. Or stop all sessions of that version, remove
`~/.airstack/aos/cli/<version>` and install again.

To keep AOS data in another private local directory, set `AIRSTACK_AOS_HOME` to its absolute path before you install.
Set it for every later session too. The directory must be outside Git.

## Add another machine or clone

The repository already has the settings and skills. In the primary checkout of the new clone:

1. Read `aos` in `.aos/config/project.jsonc`. For an exact pin, use that version with a `v` in front.
2. For a series, run `~/.airstack/aos/cli/<version>/aos setup list` with any installed version. Use the version marked as selected for the series.
   If this is a new machine or the series has no selection, choose a patch that supports series pins, such as `v0.10.48`.
3. Run the install commands above with that tag. Installing an older patch downgrades every project on this machine
   that pins the series.
4. Run `.aos/aos project init` without `--id`. Give the new machine its own alias.

This gives the new machine its own state. If its agents must join the fleet of your main machine instead, stop before step 4 and follow
[Several machines](https://github.com/airstack/pr-skills/blob/main/docs/multi-machine.md).

If the machine already has the selected release, run `~/.airstack/aos/cli/<version>/aos project init` in the new clone.

## Upgrade

For a blocking bug with no workaround, use a [local fork](fork.md). An update from that checkout lists missing fixes and keeps the fork.

Read the [changelog](https://github.com/airstack/pr-skills/blob/main/CHANGELOG.md) first. A new series may need a migration.
Setup uses the primary checkout even when you run it from a linked worktree.

To move an exact 0.10.0 checkout to the series, use the v0.10.48 release checkout from the install steps above.
Run the first command once. It replaces the old launcher and changes the pin.
A running wait survives the move. On each other machine, prepare the release checkout first. Run the same
command immediately after pulling the commit. New commands fail until you replace the old launcher.
Never edit the pin back by hand.

```sh
../aos-release/scripts/install.sh "$PWD" v0.10.48 --series
.aos/aos setup skills update
```

The first command keeps the installed skills. The second one updates them. Commit both changes together.

With a series pin, run the following on each machine. The preview lists the affected projects.
AOS selects the newest stable release in the series. To select a particular patch, append its tag to the update command.

```sh
.aos/aos setup update --dry-run
.aos/aos setup update
.aos/aos --version
```

The selection changes no repository files. Running commands keep their original version. Nothing updates automatically.
With an exact pin, run `.aos/aos setup update "$TAG"` and commit the changed pin. Repeat the command after pulling
on other machines.

If the release changes skills, run `.aos/aos setup skills update`. Check `.aos/aos config` and `git diff`.
Commit the skill changes. Each repository manages its own skills. The `version` in `.agents/skills/.aos-skills`
identifies the release that supplied the skills. For a series pin, CI must compare the major and minor numbers.
The full version strings can differ.

If you edited a skill file, AOS lists the conflict and changes nothing. Save your edits elsewhere, restore the
files and repeat the command. A customized `protocol.md` stays in place. If the shipped rules changed, AOS prints
the path of the new file. Compare it with `aos read pr:protocol.md` and move the changes by hand.

### Return to the previous version

Run `.aos/aos setup update v0.10.1` to select that older patch for the series on this machine.
Check `.aos/aos --version`. Revert any related skill commit. For an exact pin, revert the pin commit too
and run `.aos/aos setup update <previous version>`.

Version 0.10.0 predates series pins. To return to it, fetch its tag into the v0.10.48 release checkout and use
that checkout's installer. Commit the restored exact pin.

```sh
git -C ../aos-release fetch origin tag v0.10.0
../aos-release/scripts/install.sh "$PWD" v0.10.0 --exact
```

The state stays intact. Both versions stay installed until you run `aos setup prune`.
Once a series is selected, never run `aos setup prune` from a 0.10.0 checkout on that machine.
It can delete the selected release. Use 0.10.1 or later to keep selected, pinned and running versions.

## Remove pr-skills

1. Stop all sessions.
2. Remove `.aos/`, the `pr-*` directories and `.aos-skills` in `.agents/skills/`, and the `.claude/skills` link if
   nothing else needs it.
3. Remove `~/.airstack/aos/projects/<project id>` and its entry in `~/.airstack/aos/projects.json`. This deletes the
   project's messages and history.
