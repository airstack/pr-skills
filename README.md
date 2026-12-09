# pr-skills

Agent skills and scripts that run a fleet of AI coding agents through GitHub
PRs: triage an issue, implement it, review it, and merge it. They work with
Claude Code and Codex, and with T3 Code for multi-thread fleets.

## What is here

- `.agents/skills/pr-protocol/`: the shared protocol, scripts and references.
- `.agents/skills/pr-*/`: one skill per role (director, coordinator,
  implementer, review owner, reviewer, merger, and more).

## Install

Follow `.agents/skills/pr-protocol/references/install.md`, "Install the
skills". In short, from your repo's root:

```sh
git clone -q --depth 1 --branch <tag> https://github.com/airstack/pr-skills.git /tmp/pr-skills
uv run --script /tmp/pr-skills/.agents/skills/pr-protocol/scripts/aos-skills-update.py --tag <tag>
.agents/skills/pr-protocol/scripts/aos-skills-migrate.py
```

Then write `.aos-pr-skills/config/pr-skills.env` and the docs the skills cite
(same file). All pr-skills files sit under `.aos-pr-skills/`.

## Update

```sh
.agents/skills/pr-protocol/scripts/aos-skills-update.py          # newest tag
.agents/skills/pr-protocol/scripts/aos-skills-update.py --check  # report local edits; writes nothing
```

Local edits are allowed by default. An update merges them with upstream
changes against the tag in `.aos-pr-skills/config/pr-skills.lock`. After an
update, run `aos-skills-migrate.py` ("Run the migrations" in `install.md`).

## Contributing

Open an issue. This repo does not take pull requests from outside
contributors yet.

## License

MIT. See `LICENSE`.
