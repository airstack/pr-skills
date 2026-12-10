# Readers

Contents: Why · The profiles · Keep or fresh · The brief · Changing them.

## Why

A reader is a subagent that reads for you and answers in a few lines. A read of more than a few thousand
tokens goes to a reader: settled threads, a design record, a long PR body or thread, board history. You act
on the answer. A reader never posts, labels, launches, links, or messages a seat.

Design councils are subagents too, but not readers, and designers are seats: `references/seats.md`, "Designs".

Do routine acts yourself (labels, directives, wakes, launches). Use a subagent only for a read.

## The profiles

A profile says what a reader is for, and whether you keep it. The state file's `readers:` line holds the current
choice. Defaults:

```
readers: summary=fresh; check=fresh; design=fresh
```

| profile | for | answers |
| :--- | :--- | :--- |
| `summary` | settled threads and seat liveness (`references/wake.md`, "Settled threads"), a long PR body or thread, board history | five lines or fewer per item |
| `check` | a design record against `references/seats.md`, "Designs"; a lane report's follow-ups against the open issues | pass, or what is missing, in five lines or fewer |
| `design` | a second opinion on a judgment you are unsure of | a recommendation and its reason |

You may add a profile in the same `name=keep|fresh` shape. An older line names a model and effort
(`summary=<model>:<effort>:fresh`): keep only the `keep|fresh` part (#91).

**Model and harness.** Run `../pr-protocol/scripts/aos-models.py pick reader`. Start one read per `PICK|` line,
with exactly its fields. Act on `NOTE|` and `GAP|` lines as the runbook says (`../pr-protocol/references/models.md`).
Never choose a model or harness yourself. Several `PICK|` lines: join their answers, and act once.

## Keep or fresh

- **Fresh** (default): a read (`OP|start-read`) on the route `pick reader` prints.
- **Keep**: the first use is a fresh read. Record `kept: <profile> <id> <ISO time of last use> <uses>; …`. A later
  use resumes that read, as `OP|start-read` says; its answer arrives as a new wake.
- Keep a reader only when all hold:
  - `OP|start-read` says this runtime can keep one, and its cache lasts an hour;
  - its last use was under 50 minutes ago;
  - its work builds on what it read before;
  - it is not a review.
- Start fresh when one fails, when you lost its id, or after about ten uses.

## The brief

Name:

1. The profile, and: "Read-only: change no files, post nothing. Do not label, launch, link or message anyone."
2. What to read: thread ids, `settled-seen:`, the T3 `projectId` from the state file (a subagent's default
   project can differ), issue or PR numbers, the spec path.
3. What to skip: your own thread id; any child thread (one with a parent thread).
4. The answer's shape, line by line, and its length limit.

## Changing them

The owner can change a profile by chat: quote it under **Owner instructions**, then rewrite `readers:`. You
may change one yourself when answers are poor or cost too much; log the change and its reason.
A reader's model is the repo's policy (`/pr-setup`, role key `reader`), not a profile: never change it here.
