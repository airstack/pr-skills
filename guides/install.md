# Install pr-skills 0.10

Use this page for a repository with no earlier pr-skills installation. To upgrade from 0.8, follow
`migrations/v0.10.0/README.md` in the release checkout. The 0.9 release candidates were abandoned.
They have no upgrade path.

Install only from a published `v0.10.*` tag. You need Linux, Git, Python 3.15 and `gh` signed in
to each GitHub account the configuration names.

## Install

Run these commands in the primary checkout. Set `TAG` to the approved release.

```sh
git clone --branch "$TAG" --single-branch https://github.com/airstack/pr-skills.git ../aos-release
../aos-release/scripts/install.sh "$PWD" "$TAG"
.aos/aos --version
.aos/aos project init --id <project id> --name "<display name>" --alias <machine alias>
.aos/aos config
```

The installer precompiles one runtime per version in `~/.airstack/aos/cli/<version>/`.
Set `AIRSTACK_AOS_HOME` before installation to use another private local directory.
The machine launcher records Python 3.15. The installer checks `python3.15`, then `python3`.
Set `AOS_PYTHON` to an absolute path to select the interpreter.

The local `.aos/aos` reads the exact `aos` pin from `.aos/config/project.jsonc`.
Git ignores this launcher. Linked worktrees use the primary checkout’s launcher.
`project init` registers the project and creates missing settings.
The project ID is permanent. The machine alias appears in public markers.
On another machine, bootstrap the pinned tag and run `.aos/aos project init` without `--id`.

Commit the following files together.

- `.gitignore`, `.aos/config/project.jsonc` and `.aos/config/runtime.jsonc`
- `.agents/skills/`, including the source version and file hashes in `.aos-skills`
- The `docs.pr` directory if installed outside `.agents/skills/`
- The `.claude/skills` link to `../.agents/skills`

Ignore `.aos/config/runtime.local.jsonc`. Run `aos read aos:setup.md` for repository, account and adapter settings.

## Upgrade

Check the release’s migration notes. Back up state and settings.
For compatible releases, set `TAG` to the new release.

```sh
.aos/aos setup update "$TAG"
.aos/aos setup skills update
.aos/aos config
```

The first command installs the machine version if missing and changes the pin.
The second updates the primary checkout’s skills to that pin.
A customized `protocol.md` stays in place. When the shipped rules change, compare
the pristine file in the notice with `aos read pr:protocol.md` and apply changes by hand.
A conflict lists other edited files before any skill changes. Save edits elsewhere and reconcile them.
Commit the pin and skills together. Revert that commit to select the previous version.
A state schema cutover requires a separate migration.
