# pr-skills

Use the `pr-*` skills and the AOS command line to coordinate GitHub work across
agents. Each repository selects its own policies, model routes and optional
[commands and hooks](docs/extensions.md). Agents work from separate checkouts
and share one local fleet.

## Install or upgrade

Use a [published release](https://github.com/airstack/pr-skills/releases).
Until v0.9.0 ships, follow the instructions **at the installed tag**.
The 0.9 runtime targets one Linux machine. It uses Git, Python, uv and GitHub CLI.
Managed landing needs a verified T3 merger and supervisor. Unified watch is opt-in.

- [Install a tagged release](skills/pr-protocol/references/install.md)
- [Upgrade from v0.8.5](docs/transition.md) and [move a stopped fleet](docs/migration.md)
- [Configure roles and policy](docs/configuration.md)
- [Check changes](CHANGELOG.md) and [required actions](MIGRATION.md)

The installed launcher is `.aos-pr-skills/aos`. Run it from the checkout.
Help is available before enrollment. Use an unbound shell for operator actions.

```sh
.aos-pr-skills/aos --help
.aos-pr-skills/aos pr --help
.aos-pr-skills/aos --operator setup doctor
.aos-pr-skills/aos --operator setup check
```

## Find a procedure

| Task | Guide |
| --- | --- |
| Direct a fleet | [Director](skills/pr-director/SKILL.md), [scheduler](docs/scheduler.md), [board](docs/board.md) |
| Handle one assignment | [Owner](skills/pr-owner/SKILL.md), [workspaces](docs/workspace.md), [review](docs/review.md) |
| Supervise a merge | [Procedure](skills/pr-protocol/landing.md), [recovery](docs/review-cutover.md) |
| Recover a receiver | [Seats](docs/seats.md), [inventory](docs/seat-cutover.md), [watch](docs/supervision.md) |
| Diagnose a problem | [History](docs/history.md), [reporting](docs/reports.md), [telemetry](docs/telemetry.md) |
| Develop AOS | [Architecture](ARCHITECTURE.md), [contracts](docs/contracts.md), [development](docs/DEVELOPMENT.md), [cutover evidence](docs/cutover.md) |

Keep the fleet state, local model inventory and diagnostics private. The runtime
and shared skill files belong in Git. Review repository plugins as executable code.
