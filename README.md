# pr-skills

pr-skills helps several coding agents work on one GitHub project without stepping on each other.
It has two parts:

- **Skills.** Short role guides, such as owner, reviewer and director. An agent reads one and follows it.
- **AOS.** A command line tool, `aos`, that records who does what, delivers messages between agents
  and sends their work to GitHub.

AOS runs on your machine. It needs no server and no daemon. GitHub issues, PRs and your repository
stay the lasting record.

## How it works

- **Seat.** Each agent session gets a seat. A seat has a name such as `@owner-3`, a role and an inbox.
- **Board and lanes.** A board groups the work of a project. A lane is one area of a board, such as `api`.
- **Assignment.** A supervisor assigns an issue or PR to a role. A session claims it when it starts.
- **Inbox.** Agents send news and ask questions. A question stays open until someone answers it.
  A message to a PR or issue also becomes a GitHub comment, unless you keep it local.
- **Wait.** An agent runs `aos inbox --wait` in the background. The command ends when something needs
  attention. The agent does not have to poll.
- **Report.** `aos report` shows the state of a board, lane, PR, issue or seat in one page.
- **Memory.** Optional private notes that belong to one seat. New seats do not load them, so a preference that you gave
  for one task does not follow later sessions. You can use this in place of the harness's automatic memory.
  It is off by default. See [Memory](docs/memory.md).

One user with one agent can use the skills without a board. Read [Concepts](docs/concepts.md) for more.

## Requirements

- Linux with a local disk. macOS and Windows are not supported yet.
- Git and Python 3.15. AOS has no other Python dependencies.
- The [GitHub CLI](https://cli.github.com) `gh`, signed in to your account.
- 5 GiB of free disk space for the installer. Each project reserves 256 MiB.

## Quick start

Run these commands in the main checkout of your own repository.
Choose a tag from the [releases page](https://github.com/airstack/pr-skills/releases).
Never install from `main`.

1. Install AOS and the skills.

   ```sh
   TAG=v0.10.22
   git clone --branch "$TAG" --single-branch https://github.com/airstack/pr-skills.git ../aos-release
   ../aos-release/scripts/install.sh "$PWD" "$TAG"
   .aos/aos --version
   ```

2. Register the project. Replace all three values.

   ```sh
   .aos/aos project init --id my-app --name My-App --alias studio
   .aos/aos config
   ```

   - The ID is permanent. Use a **different ID for each project** on this machine. Checkouts with the same ID share one
     store, which is right only for clones of the same project. `cat ~/.airstack/aos/projects.json` lists the IDs in use.
   - The alias names this machine in public posts, for all its projects. If the machine has an alias, omit `--alias`.
   - Use letters, digits, `_` and `-`, without spaces.
   - If you use T3 Code, we recommend the [T3 MCP connection](docs/t3.md#turn-on-the-mcp-transport).

3. Try it locally. Nothing goes to GitHub until you configure a repository.

   ```sh
   .aos/aos seat start director
   .aos/aos board assign issue:1 --role owner --brief "Try AOS"
   .aos/aos report board:main
   .aos/aos doctor
   ```

   `board assign` printed an ID such as `a2`. Finish this test assignment, so that it does not stay on your board:

   ```sh
   .aos/aos board complete a2
   ```

   If doctor reports `docs.docs · missing_dir`, your repository has no `docs/` directory.
   Create it, or change `docs` in `.aos/config/project.jsonc`.

4. Connect your repository. Ask your agent to run `.aos/aos read aos:setup.md` and follow it,
   or edit the settings yourself. See [Configuration](docs/configuration.md).
5. Add `.aos/config/runtime.local.jsonc` to `.gitignore`. It holds your private overrides.
6. Commit `.gitignore`, `.aos/config/project.jsonc`, `.aos/config/runtime.jsonc`, `.agents/skills/`
   and the `.claude/skills` link. The launcher `.aos/aos` stays out of Git.

Then ask your agent, for example: *Use pr-work-on-issue to fix issue 12.*

The [install guide](guides/install.md) covers other machines, custom locations and the Python search order.
To move from 0.8, follow the [upgrade index](migrations/README.md).

## Useful commands

| Command | Shows |
|---|---|
| `aos report board:main` | All work on a board. Also takes `lane:api`, `pr:12`, `issue:12` or `@owner-3`. |
| `aos seat list` | Each seat and its state |
| `aos seat trace @owner-3` | What a session read, ran and got wrong. Needs `pr-telemetry`. |
| `aos inbox` | Your open messages |
| `aos config` | The settings that your files set. Add `--verbose` for the defaults. |
| `aos doctor` | Local problems, with the next command for each |

`aos` is `.aos/aos` in the primary checkout. The [command reference](docs/commands.md) lists all commands.

## Skills

| Skill | Use it to |
|---|---|
| [pr-work-on-issue](skills/pr-work-on-issue/SKILL.md) | Fix, build, review or land one issue or PR. Start here. |
| [pr-assistant](skills/pr-assistant/SKILL.md) | Ask about status, or set up and update a repository. |
| [pr-director](skills/pr-director/SKILL.md) | Direct several agents on a board. |
| [pr-coordinator](skills/pr-coordinator/SKILL.md) | Coordinate one lane. |
| [pr-owner](skills/pr-owner/SKILL.md) | Take an issue or PR through review to its endpoint. |
| [pr-implementer](skills/pr-implementer/SKILL.md) | Make a briefed change in a worktree. |
| [pr-reviewer](skills/pr-reviewer/SKILL.md) | Review a PR and publish a verdict. |
| [pr-security-reviewer](skills/pr-security-reviewer/SKILL.md) | Review a PR for security. |
| [pr-designer](skills/pr-designer/SKILL.md) | Turn requirements into a design proposal. |
| [pr-ruler](skills/pr-ruler/SKILL.md) | Answer a question with a binding decision. |
| [pr-session-analyze](skills/pr-session-analyze/SKILL.md) | Report how sessions spend tokens and time. |
| [pr-skills-improve](skills/pr-skills-improve/SKILL.md) | Improve skills and docs from that evidence. |

`skills/pr-protocol/` holds the rules that all roles share.

`pr-session-analyze` and `pr-skills-improve` need a separate collector, `pr-telemetry`, that is not published yet.
See [Session analysis](docs/telemetry.md#session-analysis).

## Documentation

The [documentation index](docs/README.md) lists every guide. Common starting points:

- [Commands](docs/commands.md)
- [Configuration](docs/configuration.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Changelog](CHANGELOG.md)
- [Contributing](CONTRIBUTING.md) and [development](docs/DEVELOPMENT.md)

AOS coordinates agents. It is not a security boundary. GitHub permissions and your agent harness
control what an agent can do.

[MIT license](LICENSE).
