# pr-skills

Use the `pr-*` skills and the AOS command line to coordinate GitHub work across
agents. Each repository selects its own policies, model routes and optional
[commands and hooks](docs/extensions.md). Agents work from separate checkouts
and share one local fleet.

## Install or upgrade

Use a [published release](https://github.com/airstack/pr-skills/releases).
Until v0.9.0 ships, follow the instructions **at the installed tag**.
The 0.9 runtime targets one Linux machine. It uses Git, Python, uv and GitHub CLI.
One owner can implement and merge. Use a [shared board](skills/pr-protocol/board.md) for parallel work and a designated merger when order matters.

- [Install a tagged release](skills/pr-protocol/setup/install.md). Try a
  candidate such as `v0.9.0-rc.12` only in a fresh test repository.
- [Upgrade from v0.8.5](migrations/v0.9.0/README.md) with a full pause, backup
  and tested rollback. Only v0.8.5 has an upgrade path. It needs no fleet import.
  [Importing a stopped fleet](docs/migration.md) is optional.
- [Configure roles and policy](docs/configuration.md)
- [Check changes](CHANGELOG.md) and [required actions](MIGRATION.md)

Keep shared settings in `.aos/config/config.jsonc` and machine preferences in
`.aos/config/config.local.jsonc`. See the [configuration guide](docs/configuration.md)
for overrides. To change the default directory, set `AOS_DIR` in the process or
in the checkout root’s `.aos.env` before installation. AOS never loads `.env`.

The default launcher is `.aos/aos`. Run it from the checkout.
Issue and PR work needs no enrollment. See the [scoped commands](docs/commands.md) and use an unbound shell for operator actions.

```sh
.aos/aos --help
.aos/aos pr --help
.aos/aos --operator setup doctor
.aos/aos --operator setup check
```

## Find a procedure

| Task | Guide |
| --- | --- |
| Direct a fleet | [Director](skills/pr-director/SKILL.md), [board](skills/pr-protocol/board.md) |
| Handle one assignment | [Owner](skills/pr-owner/SKILL.md), [review](skills/pr-protocol/review/reviewer.md) |
| Schedule a merge | [Landing](skills/pr-protocol/landing.md), [test evidence](docs/test-broker.md) |
| Configure workflows | [Review policy](docs/scoped-policy.md), [native commands](docs/native.md) |
| Diagnose a problem | [History](docs/history.md), [reporting](docs/reports.md), [telemetry](docs/telemetry.md) |
| Develop AOS | [Architecture](ARCHITECTURE.md), [contracts](docs/contracts.md), [development](docs/DEVELOPMENT.md), [cutover evidence](docs/cutover.md) |

Keep the fleet state, local model inventory and diagnostics private. The runtime
and shared skill files belong in Git. Review repository plugins as executable code.
