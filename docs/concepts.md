# Concepts

AOS coordinates work in flight. It keeps its own state on one machine. GitHub issues, PRs and
repository files keep the lasting record. AOS messages expire, so put lasting decisions in the repository.

## A typical flow

1. A user starts a **director**. The director reads `aos report board:main`.
2. The director assigns an issue: `aos board assign issue:12 --role owner --brief "Fix login"`.
   AOS prints an assignment ID, for example `a81`.
3. The director starts a new agent session and gives it that ID.
4. The session runs `aos seat start owner --assignment a81`. It gets a name, the shared rules,
   its role guide and its inbox. The director sees the claim.
5. The owner opens a PR and asks for a review. A separate **reviewer** session publishes a verdict.
   The verdict wakes the owner.
6. The owner merges with `aos pr merge 41 --head <sha>`. AOS checks the merge and completes the assignment.

You can stop at any size. A single owner needs no director, board or assignment.

## Words

| Word | Meaning |
|---|---|
| Project | One coordinated effort. It has a permanent ID. Several repositories, clones and worktrees can share it. |
| Board | A group of work in a project. A board can have a repository. The default board is `main`. |
| Lane | One area of a board, such as `api`. A coordinator can manage it. |
| Topic | The place where messages live: a PR, issue, board, lane or pair of seats. |
| Seat | The identity of one agent session: a permanent ID, an alias and an inbox. |
| Role | What a seat does, such as `owner`. Each role has a skill. |
| Assignment | A unit of work with a role and a brief. A seat claims it. |
| Obligation | An item that a seat must read or answer. It closes with an ack, a reply or expiry. |
| Directive | A recorded board decision or control, such as `d14`. `d14@3` is revision 3. |
| Wait | One background `aos inbox --wait` for one seat. |
| Harness | The program that runs the agent, such as Claude Code, Codex or T3 Code. |
| Attempt | One try to change GitHub. AOS never repeats an uncertain attempt by itself. |
| Sync backlog | GitHub comments that AOS saved but has not sent yet. |
| Fenced | A displaced or retired session can no longer write to the seat. AOS returns `FENCED`. |

IDs have no colon: `m91` is a message, `d14` a directive, `a81` an assignment.
Addresses have a colon or a leading `@`: `pr:12`, `lane:api`, `@owner-3`.

## What AOS does not do

- **It adds no permissions.** Missing reviews, holds and roles produce advice. GitHub rules and credentials enforce access.
  A pause or merge lock stops the matching AOS command and names its holder. `--override` passes it, and AOS records that.
- **It never queues a risky change.** Merges, reviews, PR creation and issue changes run once, in the
  command that asked. If GitHub is down, the command fails. Only comments can wait and retry.
- **It does not import history.** Expired messages do not return.
- **It does not copy state between machines.** One machine holds the state of a project. Agents on other machines can
  [use it over the network](multi-machine.md), or see the work through GitHub.

## Next

- [Seats and assignments](seats.md)
- [Inbox and waits](inbox.md)
- [Commands](commands.md)
