# pr-skills for agents

This repository publishes the pr-* skills. Other repositories install and run them.

## Install or update a consumer

Start with the [README](README.md). Follow the [install guide](skills/pr-protocol/references/install.md)
for the full procedure and the [upgrade index](migrations/README.md) for required transitions.
Install and update only from a released `v*` tag. Never install from `main`.

The release installs roles under `.agents/skills/` and a paired runtime under
`.aos-pr-skills/runtime/`. The launcher is `.aos-pr-skills/aos`. This file stays upstream.

## Change pr-skills itself

Read [Development](docs/DEVELOPMENT.md) before editing, testing, reviewing or releasing here.
Do not run the fleet against this repository. Use `scripts/test.sh` for tests.
Get explicit user approval before any live harness test or review through a different provider.
