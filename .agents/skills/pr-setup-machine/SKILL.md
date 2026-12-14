---
name: pr-setup-machine
description: >
  Use when the owner wants this machine set up for the pr-* fleet's model
  picks (/pr-setup-machine), or a SETUP line says missing-machine, broken,
  stale, policy-changed or degraded: finds what this machine can run, smoke
  tests each route, and writes the gitignored config.local.json.
---

# PR Setup Machine

## Overview

For fleet registration (#168), follow pr-protocol, "Run the migrations" in its install reference.
Verify the local filesystem, public alias and repository. Initialize only a fresh fleet. Share its absolute
AOS_DIR with other clones on the same host. Refresh discovery after changing providers. Check the actual model,
effort, council, fallback and reader picks before resuming. Keep Codex hooks off until verified in both trees.

You find which models this machine can run, and how, with the owner. You test each route, and write
`.aos-pr-skills/config/config.local.json` in the primary checkout (gitignored, never committed, #90). `pick` reads it
to start agents. Only this skill calls the runtime's tools for config, through its runbook. Normal runs never do.

**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-setup-machine` and read its output: your
required reads and your runbook (#75, #145). On a `PAGE|…|next=` line, run the next command. Skip it only
when you read them since your last compaction. Scripts: `../pr-protocol/scripts/`.

**Announce at start:** "I'm using the pr-setup-machine skill."

This skill asks the owner questions. Only the owner runs it.

## The machine file

```jsonc
{
  "schema": 1,
  "instances": {
    "<T3 instance id>": { "driver": "<driverKind>", "tag": "native", "models": ["<model id>", "..."],
                          "enabled": true,
                          "unusable": { "<model id>": { "class": "quota", "reason": "<failure text>",
                                                        "at": "<time>", "until": "<time>" } } }
  },
  "options": { "<instance>/<model id>": { "<option id>": "{effort}", "fastMode": false } },
  "harnessModels": {
    "<harness>": [{ "model": "<model id>", "slug": "<tool model name, may hold {effort}>",
                    "efforts": ["low", "medium", "high"] }]
  },
  "catalog": { "<model id>": { "vendor": "<vendor>", "tier": "top" } },
  "approvals": []
}
```

- `instances`: the T3 instances this repo may use, by `providerInstanceId`, with their `driverKind` and models.
  `tag: "proxy"` marks an instance that reuses another vendor's subscription.
- `options`: the option ids per model (they differ inside one instance). `{effort}` takes the role's effort. Keep
  cost defaults on purpose: `fastMode` off, and a context window that fits the role's compaction point.
- `harnessModels`: per harness (`claude`, `codex`, `grok`, `antigravity`), the models its own subagent tool runs
  without T3, the slug form, and the efforts the tool accepts. An entry with no `slug` uses the model id.
- `unusable` (on a T3 model, or on a `harnessModels` entry): a route that failed its smoke test. Classes: `quota` (a
  usage or plan-limit message; `until` = now + `AOS_QUOTA_RETRY`, default 24h), `not-in-plan` (the owner says the
  plan never covers it), `bad-id` (the id or slug was refused), `disabled` (the instance is off or gone). Only
  `quota` has an `until`.
- `seatHook` (optional, #149): which copy of the seat hook runs (`../pr-protocol/references/install.md`, "Set up
  the seat hook"). Keep it as it is when you write the file.
- `save-machine` stamps `schema`, `discoveredAt`, the pr-skills tag and `roleHashes`. Do not write them yourself.

## Steps

1. No `config.json` on `main` (`SETUP|missing-policy`): stop and say "Run `/pr-setup` first." The owner may answer
   "use the built-in policy"; then go on.
2. Do `OP|discover`. Under T3, the runbook's section reads the short list, then searches once per model the policy
   names. Without T3, it uses the harness's own list. Note each model with no entry in
   `../pr-protocol/scripts/aos-models.py catalog`: offer the owner a `catalog` entry for it, and ask its tier.
3. Ask the owner which instances this repo may use, and which of them go through a proxy (T3 does not show base
   URLs).
4. Write a draft of the machine file at `<state>/models/machine-draft.json`, from the old file when there is one:
   the chosen instances, their tags, models and option ids, and the harness models.
5. Smoke test, required: do `OP|smoke-test` once per chosen route, at its lowest effort, with a "Reply OK" task.
   Also once per route that `unusable` holds. A pass removes its `unusable` entry from the draft. A failure adds one,
   with its class and the failure text.
6. Run `../pr-protocol/scripts/aos-models.py save-machine <draft>`. It prints `SAVE|<path>` (exit 0), or
   `SAVE|refused|<why>` (exit 1: fix the draft, run it again).
7. Walk each gap with the owner. For each role key the policy names, run `aos-models.py explain <role>`. A model
   with no `EXPLAIN|route` and no `EXPLAIN|dropped` line is "not found on any instance"; one with only dropped lines
   has "no route" (say why). On a `GAP|` line, the owner approves a substitute
   (`aos-models.py approve <role> <model> --quote "<owner's words>" --machine`), or leaves it to ask each time.
8. Run `../pr-protocol/scripts/aos-setup.py check` and show the owner its lines. `SETUP|ok`, or only notes the owner
   accepts: done.

## Never

- Commit `config.local.json`, or write it in a worktree: it lives in the primary checkout only.
- Approve a model without the owner's answer in this chat.
- Count a model as usable because a list shows it. Only a passed smoke test shows what runs.
