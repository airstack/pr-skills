# Managed repository mode

The installed launcher selects the checkout through its Git common directory.
An offline development workspace under `local/` is separate. Enroll only
a fresh repository. For existing fleets follow [migration](migration.md).

## Enrollment

Run these commands from the primary consumer checkout with an unbound
operator. Set the local inventory first. Enrollment creates a host ID
and verifies the repository through GitHub.

```sh
.aos-pr-skills/aos --operator machine enroll
.aos-pr-skills/aos --operator fleet init --repo example/project
.aos-pr-skills/aos --operator state describe
```

The host ID defaults to the user's account home under
`.local/state/aos/host`. Set `AOS_HOST_FILE` to the same absolute machine-local
file for callers with sandboxed homes. Keep it outside the repository and
fleet backups. Store copies and home directory clones need operator review.
The CLI rejects a different host ID, a moved store, a missing database or a
changed registry pin. The host check cannot distinguish a clone of both
the host identity and the store at the same path.

Git worktrees share `<git-common-dir>/aos/`. The database records the
GitHub node ID and repository name. Supported forge adapters compare the
observed identity with enrollment. A renamed repository needs explicit
operator intervention. Use `--operator` for administrative tasks or
`--as SEAT EXECUTION` for a bound actor. The OS account is trusted.
A local user who can access the private directory can act as operator.
Seat binding requires verified route evidence in managed mode.

## Waits

Set these literal settings in the primary checkout's
`.aos-pr-skills/config/pr-skills.env` or the machine-local
`<git-common-dir>/aos/watch.env`. Local settings override the checkout.

```sh
AOS_UNIFIED_WATCH=yes
AOS_WATCH_TIMEOUT=1800
```

With the opt-in off, a managed wait returns the current hint and manual
checks. With it on, `aos watch` starts one shared service as needed. The
caller waits for its own work and a coordinator also receives its lane's
work. Use the delivery scope and ID to acknowledge a hint. A timeout
suggests an independent check. The service reads decision deadlines and
GitHub PR changes on separate schedules. It uses the user's local GitHub
CLI configuration. Check `aos service watcher status` for source health.
An operator can stop it with `aos service watcher stop`. Stop the service
after changing settings to reload them.

## External actions

`board directive`, `tag signoff` and `landing merge` require an enrolled
workspace and explicit `--publish` to write to GitHub. Their current tests
use offline adapters. A timeout is an unknown outcome. Reconcile the
original intent against its destination before a retry. Changing the
intent creates different work and can duplicate a public action.

The [seat rules](seats.md) and [scheduler](scheduler.md) cover assignment
and handoff. Use `aos schema` to inspect operation inputs, outputs, role
checks and provider-only operations. Private evidence never belongs in
public diagnostics or test fixtures.

## Recovery

A managed watcher keeps running between waits so missed deliveries can
reach supervisors. Run `aos switch` for an independent read-only check.
Use `aos watch-mode manual` to leave automatic waiting for this execution,
or `aos watch-mode manual --fleet` as a supervisor to release all waiters.
Use `auto` with the same scope to return to configured behavior. A pause
retains ordinary hints and still delivers control notices. Follow the
[supervision guide](supervision.md) for timing and alarm handling.

See [board rotation](board.md), [issue work](issues.md), [review and landing](review.md),
[model routing](runtime.md), [private workspaces](workspace.md) and
[packaging](packaging.md) for the corresponding operations.

## Reset a local fleet

Use reset for a deliberate clean start, for example between isolated trials.
It replaces the local authority for **all linked worktrees** with a new fleet
ID, no seats, no assignments and no holds. It does not stop agents, undo
external actions, close a board, or change GitHub, installed files, branches
or worktrees. Old receivers must stay stopped. For history alone use
`aos events clear`.

1. From an unbound shell in the primary checkout, run
   `.aos-pr-skills/aos --operator fleet reset`. Check the repository, fleet
   ID, current records and pending wakes. Reconcile all external work,
   especially publication attempts and merger grants.
2. Stop receivers, background waits, scheduled jobs and writers, including older clients.
   Run `.aos-pr-skills/aos --operator service watcher stop` if running.
   Preview again after changes. A paused fleet alone is insufficient.
3. Only when ready, run the printed confirmation with the full digest.
   Replace `DIGEST` below with the value you reviewed.

   ```sh
   .aos-pr-skills/aos --operator fleet reset --apply DIGEST --stopped
   .aos-pr-skills/aos --operator seat inventory
   ```

The command preserves the enrolled repository, host, provider configuration
and local watcher settings. It requires Linux atomic directory exchange.
A changed plan requires a new preview. If busy, finish other calls and stop
the watcher before retrying. The command cannot detect idle sessions or
other tools that may write later.

The private backup contains the entire previous fleet directory including
diagnostics. Keep it local. Backups are never automatically pruned.
If the result is lost, run the preview again and compare fleet IDs. Under
the Git common directory, `aos/managed` identifies the current fleet.
Only an `aos-backup-OLD_ID-*/aos` directory whose `managed` file contains
the old ID is a completed backup. A failed attempt before the swap may
leave unpublished staging files there. If the old ID is still current,
the reset did not take effect. If it changed, do not reset again.

For recovery before any new work, stop all writers, verify both IDs and
move the entire new `aos` directory aside before moving the verified backup's
`aos` directory back to its original location. Never combine SQLite files
from different directories. Reconcile external work and old bindings before
resuming. Restoring an old authority can revive grants and seats.
