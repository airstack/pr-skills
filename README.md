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
uv run --script /tmp/pr-skills/.agents/skills/pr-protocol/scripts/aos-skills-update.py run <tag>
```

`run` installs the skills, writes the lock and leaves fleet initialization to the operator. Then
write `.aos-pr-skills/config/pr-skills.env` and the docs the skills cite
(same file). All pr-skills files sit under `.aos-pr-skills/`.

## Update

```sh
.agents/skills/pr-protocol/scripts/aos-skills-update.py plan   # what an update to the newest tag means; writes nothing
.agents/skills/pr-protocol/scripts/aos-skills-update.py run    # preview, update, verify
.agents/skills/pr-protocol/scripts/aos-skills-update.py check  # report local edits; writes nothing
```

`install.md`, "Update the skills", is the one place an agent reads for an
update. Local edits are allowed by default. An update merges them with
upstream changes against the tag in `.aos-pr-skills/config/pr-skills.lock`.
The first update from v0.1.x uses `bootstrap` from v0.4.0. Follow the [upgrade index](migrations/README.md) before updating an older client. `CHANGELOG.md` and `MIGRATION.md` say what each tag changes
and what a repo must do.

## Doc tokens

The skills cite a repo's docs as tokens, such as `{{AOS_DOC_TESTING}}`. The
update tool writes the repo's own path in place of each token when it
installs or updates the skills (#87):

> `{{AOS_DOC_X}}` means the path set for `AOS_DOC_X` in `.aos-pr-skills/config/pr-skills.env`. If the key is not set,
> the path is `.aos-pr-skills/policy/<x>.md`. `<x>` is the key's suffix in lower case with dashes
> (`AOS_DOC_ISSUE_TRACKER` → `issue-tracker.md`). One exception: `AOS_DOC_AGENTS` defaults to `AGENTS.md`.

After a change to an `AOS_DOC_*` key, run `aos-skills-update.py render`.

## Contributing

Open an issue. This repo does not take pull requests from outside
contributors yet. See `CONTRIBUTING.md` for how the skills are written.

## License

MIT. See `LICENSE`.
