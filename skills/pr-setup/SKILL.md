---
name: pr-setup
description: >
  Use when the owner wants to set which models fill which pr-* fleet roles in
  this repo (/pr-setup), or a setup line says to run it: writes the committed
  repo policy, .aos-pr-skills/config/config.json, and opens a docs-only PR.
  For what this machine can run, use pr-setup-machine.
---

# PR Setup (repo policy)

## Overview

You write the repo's model policy with the owner, and ship it by PR. It says which models fill each role, in order,
for the whole team (#90). It never says what one machine can run: that is `/pr-setup-machine`.

**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-setup` and read its output: your
required reads and your runbook (#75, #145). On a `PAGE|…|next=` line, run the next command. Skip it only
when you read them since your last compaction. Scripts: `../pr-protocol/scripts/`.

**Announce at start:** "I'm using the pr-setup skill."

This skill asks the owner questions. Only the owner runs it. A seat never runs it for the owner.

## The policy file

`.aos-pr-skills/config/config.json`, committed, schema 1:

```jsonc
{
  "schema": 1,
  "allowProxy": false,
  "roles": {
    "implementer":    { "models": ["claude-opus-5-5"], "need": "first", "effort": "medium", "via": ["claude"] },
    "review-reader":  { "models": ["claude-opus-5-5"], "need": "first", "effort": "high",
                        "differFrom": "implementer" },
    "security-slice": { "models": ["claude-opus-5-5", "<other vendor's model id>"], "need": "all", "effort": "high" },
    "merger":         { "models": ["claude-sonnet-5-5"], "need": "first", "effort": "medium" }
  },
  "catalog": { "<other vendor's model id>": { "vendor": "<vendor>", "tier": "top", "contextWindow": "1M" } },
  "compaction": {
    "*":           { "compactAt": "150k", "autoCompact": false },
    "coordinator": { "autoCompact": true },
    "implementer": { "autoCompact": true }
  },
  "tools": {
    "test-reds": { "run": "scripts/fleet/test-reds.sh", "use": "List failing tests by class" }
  }
}
```

- Role keys: `coordinator`, `designer`, `implementer`, `review-owner`, `security-lead`, `merger`, `director`,
  `work-on-issue`, `ruler` (seats);
  `review-reader`, `security-reader`, `security-slice`, `council`, `reader` (reads). `"*"` sets every role with no
  entry. `security-reader` is a security review read (per-PR security reads, the arc security round), so a repo can
  give it a higher effort than `review-reader` (#113); with no entry it takes `review-reader`'s entry, else `"*"`. `ruler` is
  a seat that rules on asks from other seats (#119).
- `models`: the models the team accepts, in order. `@top` is the top-tier models the seat's own harness can run.
- `need`: `first` (the first model this machine can run) or `all` (every model runs; reads only).
- `effort`: `minimal`, `low`, `medium`, `high`, `xhigh` or `max`.
- `via`: a preference for a harness (billing, quota). It never makes a gap.
- `differFrom`: prefer a vendor other than the one that filled the named role on the same PR.
- `allowProxy`: `false` drops routes that reuse one vendor's subscription in another vendor's harness.
- `catalog`: team-wide model entries (`vendor`, `tier` `top`, `mid` or `fast`, `aliases`, `contextWindow`) for a
  model the shipped catalog does not know yet, or to give a model its context window.
- `compaction` (#115): the seat hook's limits per role key, with `"*"` as the fallback. `compactAt`: the notice;
  `compactMax`: past it, a notice at every stop (default 1.2 × `compactAt`); `autoCompact`: `true` makes the hook
  queue `/compact` past the max (default `false`). It merges key by key over the built-in values (`"*"` `150k`,
  `review-owner` `250k`, `review-reader` `150k`). It is not in the role hashes. A compact point at or above a
  role model's `contextWindow` is a lint error.
- `tools` (#117): tools the seats use for repeated multi-turn tasks, `{ "run": <command from the repo root>, "use":
  <one line> }` each. The runbook's TOOLS section lists them, with the built-in `read-files`. An entry with a built-in
  name replaces it (another command, or the same one with other flags); `null` turns it off. Not in the role hashes.
  `aos-setup.py check` notes a repo tool whose `run` names no file.
- No file, or a role with no entry and no `"*"`: the built-in policy. Every role: `{"models": ["@top"], "need":
  "first", "effort": "medium"}`. `council` and `security-slice`: `{"models": ["@top"], "need": "all", "effort":
  "medium"}`, so their reads run on every top-tier model the harness can run. To raise one to `high`, give it an
  entry (#114). The council size comes from the design
  gate, not the policy (pr-director `references/seats.md`, "Designs"); the policy sets its models.

## Steps

1. Show the owner the current `config.json` from `main`, or the built-in policy when there is none.
2. Offer a preset, then edit role by role with the owner: models in order, `need`, `effort`, `via`, `differFrom`,
   and `allowProxy`. Then each role entry's `compaction` (the compact point and `autoCompact`) and `requiredReads`
   (`../pr-protocol/references/install.md`, "Set the required reads"). Then `tools`: ask the owner which repeated
   tasks take seats several turns, and add a tool for each the repo has a script for. Then `nudges`: keep the
   built-in `read-batch` nudge, tune it, or turn it off (#148). Propose one line for {{AOS_DOC_AGENTS}}; the owner
   picks the wording: "Batch independent reads: one call for several files or ranges (`read-files`), or parallel
   tool calls. Do not read one file per turn." Presets:
   - **One vendor:** every role on that vendor's top model; the merger on its mid model.
   - **Mixed:** seats on one vendor; `review-reader` on another vendor first, with `differFrom: "implementer"`.
   - **Two vendors for security:** `security-slice` with one model per vendor and `need: all`.
3. Make a worktree ({{AOS_DOC_WORKTREES}}). Never edit the primary checkout. Write the draft there at
   `.aos-pr-skills/config/config.json`.
4. Run `../pr-protocol/scripts/aos-models.py lint <the draft path>`. Fix each `LINT|error|` line with the owner and
   run it again (exit 1 until all are fixed). `need: all` on a seat role is an error. `LINT|unknown-model|` names a
   model in no catalog and on no instance here: add a `catalog` entry with the owner, or fix the name.
5. `LINT|unmet|<role>|GAP|…` lines name roles this machine cannot meet. Show them to the owner. They inform only:
   another machine may meet them.
6. Commit the file (and the instructions line, if the owner wants it), push, and open a docs-only PR. Link it: `OP|link-pr` (UNSUPPORTED: skip it). The policy
   is live only once the PR merges: tools read `config.json` from the primary checkout.
7. Wait for the PR to merge. Before that, `/pr-setup-machine` would stamp the role hashes from the old `config.json`,
   and the next check would drop its approvals. Once it merges, run `../pr-protocol/scripts/aos-setup.py check`. If
   it prints `missing-machine`, `stale` or `policy-changed`, go on into `/pr-setup-machine`.

## Never

- Write `config.local.json`, or approve a model: those are `/pr-setup-machine` and the owner's answer to a gap.
- Ship a policy that `lint` refuses.
