# Local session reports

Reports are private Markdown for the trusted local account. A report never
grants permission to retire a seat, publish a change or settle a thread.
The commands read no transcripts and never contact a provider.

## Configure roles and location

Set policy in the primary checkout's `.aos-pr-skills/config/pr-skills.env`.
The machine's `pr-skills.local.env` beside it takes precedence. Linked
checkouts use the same policy. An offline workspace reads the two files
in its own `config/` directory.

```sh
AOS_SESSION_REPORTS="pr-director pr-coordinator"
```

An absent or empty role list requires no reports. The default location is
`reports/` inside the workspace, normally `.git/aos/reports/` for an
enrolled fleet. If configured, `AOS_DIR` supplies the parent directory.
`AOS_REPORTS_DIR` selects the report directory directly. Environment
overrides for these paths take precedence over the corresponding file
settings. Relative paths start at the primary checkout or offline workspace.
Keep overrides private and out of Git. Report files must be regular
UTF-8 Markdown within this directory, up to 1 MiB each. Links are refused.

## Finish one execution

Run these commands with the current seat and execution bound. Use the
installed launcher in place of `aos` in a consumer.

```sh
aos reports required
report=$(aos reports new --title "Platform lane")
# Fill in the Markdown file, then check it.
aos reports check "$report"
aos reports has
aos thread done
```

- `required` prints `yes` with exit 0 or `no` with exit 1. To inspect
  the policy for another role use `--role pr-coordinator`.
- `new` creates a private skeleton tied to the verified seat. Optional
  `--role` and `--lane` must agree with the binding. The initial
  `ended` time is the creation time. Adjust it when the session ends.
  Usage starts as `unknown`. Include measured numbers only.
- Keep the five headings and a nonempty Summary. Add at least one
  `- [target] observation` under Biting, Worked or Proposals. Every
  bullet in these sections needs a target. Use Numbers for measured
  counters. Keep the body within 120 lines. Keep the single-line
  front matter and all binding fields intact.
- `check` prints each problem and exits 1 for an incomplete report.
  `has` requires a valid report. An explicit `--execution` takes
  precedence over `--thread` and `--session` lookups. New reports
  store only digests for native session and T3 thread matching.
- `thread done` requires a valid report for the exact fleet, epoch,
  seat, execution, role and lane when policy requires one. It checks
  current lifecycle blockers including children, handoff freezes,
  decisions, outstanding effects, assignments and merger leases.
  A blocked execution stays active. A successful result is a readiness
  signal for the supervisor. The command leaves the seat and thread
  active, sends no messages and makes no T3 call. The supervisor
  confirms shutdown before retirement. Recovery of a dead receiver
  remains available without a report.

## Inspect reports

```sh
aos reports dir sessions
aos reports list --role pr-director --since 24h -n 5
aos reports digest --since 7d
aos reports last --kind analyze --field until
```

`dir` creates and prints the requested directory. `list` counts all
matching reports and prints the newest N in order. `digest` groups
session notes by target, with unknown numbers shown as `?`. Both
accept a UTC date, ISO timestamp or relative hours or days. `last`
defaults to `improve` and exits 1 for an absent report or field.
The `analyze` and `improve` categories accept locally prepared Markdown.
These commands never upload their contents.
