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
