# pr-skills for agents

This repository publishes the pr-* skills and the AOS command line tool. Other repositories install and run them.

## Install or update a consumer

Start with the [README](README.md). Follow the [install guide](guides/install.md) for the full procedure
and the [upgrade index](migrations/README.md) for required transitions.
Install and update only from a released `v*` tag. Never install from `main`.

A release puts the skills under `.agents/skills/`, settings under `.aos/config/` and a launcher at `.aos/aos`.
The runtime and all state are outside the repository, in `~/.airstack/aos/`. This file stays upstream.

## Change pr-skills itself

Read [Development](docs/DEVELOPMENT.md) before editing, testing, reviewing or releasing here.
Do not run the fleet against this repository. Use `scripts/test.sh` for tests.
Get explicit user approval before any live harness test or review through a different provider.
