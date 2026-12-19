# Scoped review policy

This page describes how scoped work decides which reviews a PR needs and when
an earlier verdict still counts. It implements §4 and §6 of the
[scoped work design](specs/2026-12-17-scoped-work.md). The code is in
`aos/plugins/scoped/policy.py` and `aos/plugins/scoped/policy_hooks.py`.

Policy only advises. It never writes, launches a reader or starts CI.

## Defaults

With no configuration:

- Every PR needs one `regular` review.
- A PR with the `security` label also needs one `security` review. That review is
  the final read. It is high effort, cold (a fresh session with no earlier
  involvement) and full scope.

## Trusted configuration

Set `review.requireSignoff` to `true` to defer a merge when AOS cannot
confirm all review requirements. This includes incomplete review reads and
uncertain policy inputs. The default is `false`, which warns on incomplete
reads. Known outstanding requirements already need an explicit exception.
Test coverage is separate. A GitHub plan restriction alone does not change
review signoff.

Inspect `aos pr reviews <pr>` and retry after recovering the evidence.
For an intentional exception use
`aos pr merge <pr> --head <full-sha> --override "<reason>"`.
The private receipt stores the reason. AOS records the decision in telemetry
and posts a generic exception marker after a confirmed merge. GitHub still
checks permissions. Shared-account aliases cannot establish native approvals
or prove that review sessions were independent.


Policy comes only from `.aos/config/config.jsonc` on the trusted target
(`origin/HEAD`, read by `aos.native.accounts.trusted`). A PR cannot change its
own policy. If the trusted file cannot be read, AOS uses the defaults and marks
the result uncertain. An invalid `review` section gives a warning and the defaults.

```json
{
  "review": {
    "require": {"regular": 1},
    "rules": [
      {"paths": ["auth/**"], "require": {"security": 1},
       "reason": "auth paths", "guide": "docs/auth.md"},
      {"labels": ["gateway"], "targets": ["main"], "require": {"regular": 2}}
    ],
    "final": {"security": {"effort": "high", "phase": "cold", "scope": "full"}},
    "boundaries": {"security": ["auth/**", "rpc/**"], "*": ["**"]},
    "cold_sensitive": ["security"],
    "hook_timeout": 10
  }
}
```

| Key | Meaning |
| --- | --- |
| `require` | Base count per requirement. Default `{"regular": 1}`. |
| `rules` | Each rule matches when all of its `paths`, `labels` and `targets` match. One item in a list is enough. A match raises counts to the rule's `require`. Setting `rules` replaces the default security-label rule. |
| `final` | Effort, phase and scope for final reads. |
| `boundaries` | Paths whose target changes affect a requirement. `*` applies to all requirements. |
| `cold_sensitive` | Cold requirements that a base change inside the boundary reopens. |
| `hook_timeout` | Seconds per hook evaluation, up to 60. |

Path patterns use `*` within one directory, `**` across directories and `?` for
one character. Paths include both sides of a rename.

## Earlier verdicts

For each requirement AOS compares the reviewed revision with the current one.

| Change | Result |
| --- | --- |
| Same head and target | Carry. |
| Same patch, target moved outside the boundary | Carry. |
| Same patch, target moved inside the boundary | Delta for a returning reader. A cold verdict stays unless the requirement is cold sensitive. |
| Author commits | Delta. |
| Rebased with a different patch or a conflict resolution | Delta for the resolution. |
| Reviewed revision, base or objects missing | Unknown. The verdict does not count. |

"Same patch" means the same paths, modes and changed lines. AOS compares the
full patches. A hash alone is not proof. Without declared boundaries AOS uses
the changed top-level directories and changed root files. It labels this
boundary "inferred".

## Repository hooks

An approved plugin can refine both decisions. Hooks run only from the snapshot
approved with `aos setup activate`. Code in the PR checkout never runs.

```json
{"name": "acme/rpc", "version": "1.0.0", "api": 1,
 "hooks": [{"command": "policy.requirements", "after": "hooks/requirements.py"},
           {"command": "policy.carry", "after": "hooks/carry.py"}]}
```

```python
from aos.sdk import after_hook


@after_hook(write=False)
def after(ctx, proposal):
    if any(p.endswith(".proto") for p in ctx.facts["paths"]):
        return {
            "require": {**proposal["require"], "gateway": 1},
            "reason": "RPC contract changed",
        }
    return None
```

- `ctx.facts` holds the repository, PR number, head, base, target, labels and
  changed paths. A carry hook also gets `requirement`, `reviewed_head` and
  `reviewed_base`.
- `ctx.forge` allows only reads: `repository`, `issue`, `pull`, `comments`,
  `reviews`, `paths`, `diff` and `closing_links`.
- A requirements hook returns `None` or `{"require", "reason", "guide"}`. The
  counts replace the current counts for the named requirements.
- A carry hook returns `None` or `{"action", "reason", "scope"}`. The action is
  `carry`, `delta`, `full` or `unknown`. A hook answer replaces the built-in
  answer. When hooks disagree, the more thorough read wins and AOS shows a warning.
- Hooks must declare `write=False`.

Each hook runs in a child process. AOS stops it at the deadline. A timeout,
exception, write declaration or invalid answer marks that scope as unknown.
AOS then shows the built-in result and continues.

## Output

`describe(api, pr)` gives one result for ready, status, briefs, report, watch
and landing.

| Key | Content |
| --- | --- |
| `requirements` | Count per requirement. |
| `decisions` | Each change to a count, with source, reason and optional guide. |
| `final` | Settings for final reads. |
| `warnings`, `uncertain` | Missing inputs and failed hooks. |
| `details` | Policy revision, extension digest, path source and coverage, hook results and carry decisions for the current head. |

`carry_decision` gives the full carry decision. `carry` gives only its boolean.

## Limits

- Results are cached for one invocation only. Policy changes on the next call.
- Requests made by a hook in its child process are not in the client counters.
- Built-in rules include labels from linked issues and both sides of renames.
- The read-only hook interface guides approved plugins. It is not a sandbox.
