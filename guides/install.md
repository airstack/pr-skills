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
Set `TAG` to the release you want.

```sh
TAG=v0.10.0
git clone --branch "$TAG" --single-branch https://github.com/airstack/pr-skills.git ../aos-release
../aos-release/scripts/install.sh "$PWD" "$TAG"
.aos/aos --version
```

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
| `.aos/config/project.jsonc`, `.aos/config/runtime.jsonc` | Settings, with the exact version pin `aos` | Yes |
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

1. Read the `aos` value in `.aos/config/project.jsonc`. Set `TAG` to it, with a `v` in front.
2. Run the install commands above.
3. Run `.aos/aos project init` without `--id`. Give the new machine its own alias.

If the machine already has this version, run `~/.airstack/aos/cli/<version>/aos project init` in the new clone.

## Upgrade

Read the [changelog](https://github.com/airstack/pr-skills/blob/main/CHANGELOG.md) first. A new minor version, such as 0.11, can need a separate
migration. The changelog says so. For a version with the same minor:

1. Install it and change the pin. Without a tag, AOS takes the latest GitHub release.

   ```sh
   .aos/aos setup update "$TAG"
   ```

2. Update the skills to the same version. Check the result.

   ```sh
   .aos/aos setup skills update
   .aos/aos config
   git diff
   ```

3. Commit the pin and the skills together.
4. On each other machine, pull the commit and run `.aos/aos setup update <version>` with the new pin.

If you edited a skill file, AOS lists the conflict and changes nothing. Save your edits elsewhere, restore the
files and repeat the command. A customized `protocol.md` stays in place. If the shipped rules changed, AOS prints
the path of the new file. Compare it with `aos read pr:protocol.md` and move the changes by hand.

### Return to the previous version

1. Revert the upgrade commit.
2. Run `.aos/aos setup update <previous version>`.
3. Check `.aos/aos --version`.

The state stays intact. `aos setup prune` removes versions that nothing uses. Keep the previous version until you
trust the new one.

## Remove pr-skills

1. Stop all sessions.
2. Remove `.aos/`, the `pr-*` directories and `.aos-skills` in `.agents/skills/`, and the `.claude/skills` link if
   nothing else needs it.
3. Remove `~/.airstack/aos/projects/<project id>` and its entry in `~/.airstack/aos/projects.json`. This deletes the
   project's messages and history.
