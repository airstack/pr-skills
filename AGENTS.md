# pr-skills for agents

This repository publishes the pr-* skills. Other repositories install and run them.

## Install or update a consumer

Start with the [README](README.md). Follow the [install guide](skills/pr-protocol/references/install.md)
for the full procedure and the [upgrade index](migrations/README.md) for required transitions.
Install and update only from a released `v*` tag. Never install from `main`.

The updater reads the tagged distribution and installs it under the consumer’s `.agents/skills/`.
This file stays upstream. References to `AGENTS.md` in installed skills refer to the consumer’s own file.

> `{{AOS_DOC_X}}` means the path set for `AOS_DOC_X` in `.aos-pr-skills/config/pr-skills.env`. If the key is not set,
> the path is `.aos-pr-skills/policy/<x>.md`. `<x>` is the key's suffix in lower case with dashes
> (`AOS_DOC_ISSUE_TRACKER` → `issue-tracker.md`). One exception: `AOS_DOC_AGENTS` defaults to `AGENTS.md`.

## Change pr-skills itself

Read [Development](docs/DEVELOPMENT.md) before editing, testing, reviewing or releasing here.
Do not run the fleet against this repository. Use `scripts/test.sh` for tests.
Get explicit user approval before any live harness test or review through a different provider.
