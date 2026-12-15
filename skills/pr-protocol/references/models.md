# Models: pick, gaps and quota

## The one rule

`pick` gives the default. Run `aos-models.py pick <role>`. On exit 0, start one agent per `PICK|` line with its fields.
Deviate only for an owner request (direct or relayed verbatim) or a reason you can state in one line.
Apply [Deviations](#deviations) to model, effort and harness changes.
For a deviation, run `pick` again with `--use` and use its new line.
Handle `NOTE|` and `GAP|` per [Notes](#notes) and [Gaps](#gaps). For weak results, fix the brief first.

`<role>` is a role key: `coordinator`, `designer`, `implementer`, `review-owner`, `review-reader`, `security-reader`,
`security-lead`, `security-slice`, `council`, `reader`, `merger`, `ruler`, `director`, `work-on-issue`. Add `--pr <n>`
when the agent works on one PR. Run `pick` with
`AOS_AGENT` and `AOS_SKILL` exported, or under T3 with them recorded ([Script lines](../SKILL.md#script-lines), "Identity"): it reads
your own model from your active execution. The repo's policy is
`.aos-pr-skills/config/config.json` (`/pr-setup`); what this machine can run is `config.local.json`
(`/pr-setup-machine`).

`pick` and `explain` also accept a skill name with exactly one role. For example, `pr-implementer`
uses `implementer` for policy, overrides and records. For `pr-reviewer`, specify `review-reader` or
`security-reader`. On an unknown or ambiguous name, correct the role before dispatch.

## Picks

| line | what it names |
| :--- | :--- |
| `PICK\|t3\|kind=…\|instance=<id>\|model=<id>\|opt.<key>=<value>…` | that T3 instance and model, with each `opt.` field as an option |
| `PICK\|harness\|kind=…\|model=<id>\|effort=<e>\|slug=<name>` | a model your own harness runs, with `slug` as its model name, at that effort |
| `PICK\|self\|kind=…\|effort=<e>` | your own model and harness, at that effort |

A line names where the model runs. Your runtime picks the tool that starts it. Under T3, a seat always gets
`PICK|t3`. A read on your own T3 instance gets `PICK|harness` when its model is your own, or is in `harnessModels`
for your harness with no T3 option but `effort`.

- `kind=seat` or `kind=read` says which runbook section starts it: a seat or a read.
- Exit 1 with `PICK|refused|<why>` means stop. Start no agent. Exit 2 means fix the command.
  Never retry `pick` to get another answer.
- Name the model and effort in the brief, and record them on the assignment.
- `aos-models.py explain <role>` shows why: the routes found, the routes dropped, avoids and approvals. Use it to
  answer the owner, never to choose.

## Deviations

Duration and scope are separate. For one assignment use `--for dispatch` (default).
A sitting or timed override defaults to your lane. Without a lane, including as director,
ask before widening scope. Only for an explicit owner request covering every lane for this role:

`aos-models.py pick reader --use effort=low --why "Use low for all fleet readers this sitting" --source owner --for sitting --scope fleet`

For a single owner-requested read use `aos-models.py pick reader --use effort=low --why "Use low for this read" --source owner --for dispatch`.

```
aos-models.py pick <role> [--pr N] --use model=<id>,effort=<e>,harness=<h> --why "<the owner's words or your reason>"
    --source owner|owner-relayed|seat [--from <signature>] [--for dispatch|sitting|until=<time>] [--scope lane|fleet]
```

- `--use`: one or more fields. A field you leave out keeps the default. `pick` resolves the route as usual: a model
  this machine cannot run still gives a `GAP|`. It prints the `PICK|` lines and
  `NOTE|deviation|role=…|default=<model>:<effort>|used=<model>:<effort>|source=…`. Start the agent from those lines.
- `--source owner`: the owner asked you, in this chat. `owner-relayed`: another seat passed on the owner's words;
  `--from` names that seat. `seat`: your own reason.
- **Limits for `--source seat`:** lower the effort, or raise it one step, for one dispatch. A model or harness change,
  a larger raise, `--for sitting`, `until=` or `--scope fleet` needs the owner: `pick` refuses it (`PICK|refused|…`,
  exit 1).
- `--for dispatch` (default) is this one pick. `sitting` (24 h, `AOS_APPROVAL_UNTIL`) and `until=<time>` keep the
  override for later picks of the role, in your lane (`--scope lane`, default) or every lane (`--scope fleet`). A
  policy change for the role ends it. Later picks print the same `NOTE|deviation|` line.
- **`need: all`** (`council`, `security-slice`): an effort-only change applies to every line. A model change names
  the line it replaces: `--use model=<new>,replace=<old>`. Fewer distinct models than the policy lines gives a
  `NOTE|`: the independent reads are the point of `need: all`.
- **`differFrom`:** an owner's change that puts a read on the vendor the role must differ from gives
  `NOTE|differ-broken|…`. `pick --pr N` records the used route, so the next `differFrom` compares with the model
  that ran.
- Every `pick` appends to the pick log, `<state>/models/picks.jsonl`: `kind=policy`, `fallback`, `approval` or
  `deviation`. A fallback (`need: first` took a later model) is not a deviation. The digest and pr-report show the
  deviations.
- Your lane: `aos_seats.py whoami --seat <id>`, or `AOS_LANE`. Your seat ID: the active binding or
  `AOS_AGENT`. With none, `--source seat` is refused.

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
