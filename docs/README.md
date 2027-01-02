# Documentation

In these pages, `aos` means the checkout launcher `.aos/aos`.

## Use pr-skills

| Guide | Read it to |
|---|---|
| [Concepts](concepts.md) | Learn the words: seat, board, lane, assignment, inbox, wait. |
| [Install](../guides/install.md) | Install a release, add a machine or move to a newer 0.10 release. |
| [Set up a repository](../guides/setup.md) | Connect the repository, accounts, roles and policy documents. |
| [Upgrade from 0.8](../migrations/README.md) | Replace an 0.8 installation. |
| [Configuration](configuration.md) | Look up a setting and its default. |
| [Commands](commands.md) | Look up a command, its arguments and its exit codes. |
| [Seats and assignments](seats.md) | See how sessions start, resume, retire and take over. |
| [Inbox and waits](inbox.md) | See how messages open, close, expire and wake an agent. |
| [Test evidence](test-broker.md) | Publish test-broker results to a PR. |

## Operate it

| Guide | Read it to |
|---|---|
| [GitHub polling and delivery](github.md) | Understand polling, rate limits, queued comments and uncertain writes. |
| [Memory](memory.md) | Keep notes per seat in place of the harness's automatic memory. Off by default. |
| [Logs, history and telemetry](telemetry.md) | Find a failed call, summarize commands or export data. |
| [Several machines](multi-machine.md) | Let agents on a second machine join the fleet. |
| [T3 Code](t3.md) | Wake agents in T3 threads and turn on the faster MCP transport. |
| [Storage, backup and restore](operations.md) | Find files, set retention and recover a project. |
| [Troubleshooting](troubleshooting.md) | Fix a problem or check a known limit. |

## Change pr-skills

| Guide | Read it to |
|---|---|
| [Development](DEVELOPMENT.md) | Test, review and release this repository. |
| [Architecture](architecture.md) | Learn the package layout, the commit path and the delivery rules. |
| [Spec: one fleet on several machines](specs/aos-serve.md) | Read the design and the guarantees of a hub and its spokes. |
| [Proposal: one background worker for all waits](specs/aos-serve-duties.md) | Read how `aos serve` could reduce CPU use. It is not built. |
| [Extensions](extensions.md) | Add a command, a harness integration or an adapter. |
