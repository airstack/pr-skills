# pr-skills

Agent skills and scripts that run a fleet of AI coding agents through GitHub
PRs: triage an issue, implement it, review it, and merge it. They work with
Claude Code and Codex, and with T3 Code for multi-thread fleets.

## How seats work

A **seat** is an assignment. A **skill** tells the agent how to do that job.
If another agent takes over the seat, it can continue the same assignment.

| What you want | Start with |
| --- | --- |
| “What's blocked?” or “What should we do next?” | [pr-assistant](skills/pr-assistant/SKILL.md) inspects the fleet without taking a seat. |
| “Fix this issue” or “Review this PR” | [pr-work-on-issue](skills/pr-work-on-issue/SKILL.md) supervises one item or returns it to its existing supervisor. |
| “Run this queue” | [pr-coordinator](skills/pr-coordinator/SKILL.md) can run a standalone queue without a director. |
| “Run the fleet” | [pr-director](skills/pr-director/SKILL.md) coordinates work across T3 threads. |

### Who runs the fleet?

The director can assign a PR directly or give each parallel queue its own lane coordinator.
Both paths use the same [PR owner](skills/pr-owner/SKILL.md) workflow. Each owner manages one PR or stack.

```mermaid
flowchart TD
    D["pr-director"] -->|Direct work| P["pr-owner"]
    D -->|One per lane| C["pr-coordinator"]
    C -->|One per PR or stack| L["pr-owner"]
    D -->|Design needed| S["pr-designer"]
    D -->|Delegated landing batch| M["pr-merger"]
```

Each arrow shows who assigns the work. On T3, the director starts coordinators, direct owners and designers
in separate threads. It delegates one fresh merger child per authorized batch.
Lane coordinators delegate their PR owners. A lane never starts a second merger.

### Who handles a PR?

The owner sends fixes straight to the [implementer](skills/pr-implementer/SKILL.md).
Independent [reviewers](skills/pr-reviewer/SKILL.md) check the new head.
The director or lane coordinator can keep scheduling while that work proceeds.

```mermaid
sequenceDiagram
    participant I as Implementer
    participant O as PR owner
    participant R as Reviewer
    O->>I: Build the draft PR
    I-->>O: Ready for review
    O->>R: Review this head
    loop Changes required
        R-->>O: Blocking findings
        O->>I: Fix the findings
        I-->>O: Updated head
        O->>R: Verify the changes
    end
    R-->>O: Attest to this head
    Note over O: Verify evidence and post signoff
```

For build-only or review-only requests, stop at the requested boundary.
When merging is authorized, the owner queues the reviewed head. The director or standalone supervisor
grants the [merger](skills/pr-merger/SKILL.md) permission to land it.
An explicit request to merge an existing PR can use the [standalone path](skills/pr-protocol/references/scheduling.md#admit-a-request)
without starting a fleet.

## What is here

- `skills/pr-protocol/`: the shared protocol, scripts and references.
- `skills/pr-*/`: one skill per role (director, coordinator,
  PR owner, implementer, reviewer, merger, and more).
- `.agents/skills/` is reserved for development skills in this checkout. These never ship.
- [pr-skills.json](pr-skills.json) names the distribution and migration directories. Read the file
  from the target tag. Use `python3 scripts/layout.py migrations` to find its upgrade index.

## Install

Follow [Install the skills](skills/pr-protocol/references/install.md#install-the-skills). In short, from your repo's root:

```sh
git clone -q --depth 1 --branch <tag> https://github.com/airstack/pr-skills.git /tmp/pr-skills
skills=$(python3 /tmp/pr-skills/scripts/layout.py skills)
uv run --script "$skills/pr-protocol/scripts/aos-skills-update.py" run <tag>
```

`run` installs the skills, writes the lock and leaves fleet initialization to the operator. Then
write `.aos-pr-skills/config/pr-skills.env` and the docs the skills cite
(same file). Consumer skills live under `.agents/skills/`. Configuration and state live under `.aos-pr-skills/`.

## Update

**Coming from v0.5.x?** Follow the [one-time installer upgrade](migrations/v0.6.0/README.md).
Use the installed commands below once on v0.6.0 or later.

```sh
.agents/skills/pr-protocol/scripts/aos-skills-update.py plan   # what an update to the newest tag means; writes nothing
.agents/skills/pr-protocol/scripts/aos-skills-update.py run    # preview, update, verify
.agents/skills/pr-protocol/scripts/aos-skills-update.py check  # report local edits; writes nothing
```

[Update the skills](skills/pr-protocol/references/install.md#update-the-skills) is the one place an agent reads for an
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
contributors yet. See [Contributing](CONTRIBUTING.md) for skill conventions and
[Development](docs/DEVELOPMENT.md) for the upstream workflow.

## License

MIT. See `LICENSE`.
