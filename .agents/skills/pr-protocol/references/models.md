# Models: pick, gaps and quota

Contents: The one rule · Picks · Notes · Gaps · Quota · Setup lines. Core rules: `SKILL.md`. The script:
`scripts/aos-models.py` (#90).

## The one rule

Run `aos-models.py pick <role>`. Start one agent per `PICK|` line, with exactly its fields. Act on `NOTE|` and `GAP|`
lines as the runbook says. Never choose a model or harness yourself.

`<role>` is a role key: `coordinator`, `designer`, `implementer`, `review-owner`, `review-reader`, `security-lead`,
`security-slice`, `council`, `reader`, `merger`. Add `--pr <n>` when the agent works on one PR. `pick` reads your
own model from your signature, as a post does: under T3 the scripts read your identity from the seat record; else
run `pick` with `AOS_AGENT` and `AOS_SKILL` exported (SKILL.md, "Script lines", "Identity"). Without it,
under T3 a read never runs on your own harness (`PICK|harness`), only as a T3 child (#91). The repo's policy is
`.aos-pr-skills/config/config.json` (`/pr-setup`); what this machine can run is `config.local.json`
(`/pr-setup-machine`).

## Picks

| line | what to start |
| :--- | :--- |
| `PICK\|t3\|kind=…\|instance=<id>\|model=<id>\|opt.<key>=<value>…` | a T3 agent on that instance and model, with each `opt.` field as an option |
| `PICK\|harness\|kind=…\|model=<id>\|effort=<e>\|slug=<name>` | your harness's own subagent, with `slug` as its model name, at that effort |
| `PICK\|self\|kind=…\|effort=<e>` | your own model and harness, at that effort |

- `kind=seat` or `kind=read` says which runbook section starts it: a seat or a read.
- `pick` exits 0 in every state. Exit 2 is a usage error: fix the command. Never retry `pick` to get another answer.
- Name the model and effort in the brief, and mint the seat's signature with them.
- `aos-models.py explain <role>` shows why: the routes found, the routes dropped, avoids and approvals. Use it to
  answer the owner, never to choose.

## Notes

`NOTE|<role>: <text>`: tell the user the text once per session. Start nothing for it. A note never blocks the
`PICK|` lines beside it.

## Gaps

`GAP|<role>|wanted=<model>|candidates=<a,b>|ask=owner`: this machine cannot run the model the policy wants. Start
nothing for that model.

1. **The owner is in this chat** (you are a top-level seat, and the last message came from the owner): ask. For
   example: "Policy wants gemini-4-neon for security slices. This machine cannot run it. Use gpt-6.2-sol,
   claude-fable-5-2, or hold?"
2. **The owner is not in this chat** (you are a launched seat, or no owner message came this sitting): hold that
   dispatch. Write the `GAP|` line to your handoff and, in board mode, your next `lane-report`, as `needs-owner`. Go
   on with other work. A director that is up asks the owner when the owner comes back.
3. **Record the answer:** `aos-models.py approve <role> <model> --quote "<owner's words>"`, then run `pick` again.
   Add `--until <time>` for a time limit (default `AOS_APPROVAL_UNTIL`, 24h), or `--machine` to keep it in
   `config.local.json`. "Hold" is no approval: keep holding.
4. **Never** run `approve` without an owner answer in this chat. The `--quote` is the proof. `approve` refuses a
   model this machine cannot reach or has no usable route to, a role with no gap, and a past `--until` (exit 1).
5. With `need: all`, the reads that have a `PICK|` line run; the gap ones wait. The work is done only when all have
   run, or the owner approves a change.

## Quota

The owner says a harness is low on quota ("Claude quota is low until 9am"). The top-level seat the owner talks to
runs `aos-models.py avoid <harness> --until <time> --quote "<owner's words>"`. Every role resolves again at its next
`pick`: a model with another route moves there. A running seat keeps its model. Never switch a seat's model in the
middle of its session: that rewrites its whole prompt cache.

A dispatch that fails on a usage or plan limit ("not included in your weekly usage", "buy credits"): run
`aos-models.py mark-failed <instance> <model> --class quota --reason "<the failure text>"`, then `pick` again. Other
classes: `bad-id` (the model id or slug was refused), `disabled` (the instance is off or gone), `not-in-plan` (the
owner says the plan never covers it). Without T3, `<instance>` is the harness name.

## Setup lines

The loader prints `SETUP|<state>|…` after `RUNTIME|` (`scripts/aos-setup.py` lists the states).

- `SETUP|<state>|stop|<what>` (exit 1): the owner started this session, and the setup is missing or broken. Tell
  the owner the line, and that `/pr-setup-machine` (or `/pr-setup` for a broken `config.json`) fixes it. Then stop.
- `SETUP|<state>|go|…`: a launched seat goes on. `pick` gives `PICK|self` or the built-in policy.
- `SETUP|<state>|note|<what>`: tell the user once, and go on.
- A director may suggest `/pr-setup` or `/pr-setup-machine` after a note. It never runs them: both ask the owner
  questions.
