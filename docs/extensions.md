# Repository commands and hooks

Use `aos --help` for the task groups and `aos --help-all` for the raw operation API and offline tools. Global flags come first. Run `aos setup explain pr.landing.run` to see the active provider, hooks and child commands. Help and explanation do not import repository modules.

## Try an extension

In a disposable Git checkout create `.aos-pr-skills/config/pr-skills.json` with this content.

```json
{"schema":1,"aos":{"path":"runtime"},"plugins":["plugins/example/tools"]}
```

Create `.aos-pr-skills/plugins/example/tools/plugin.json` with this content.

```json
{
  "name":"example/tools",
  "version":"1.0.0",
  "api":1,
  "commands":{"demo":"commands/"},
  "hooks":[{"command":"pr.landing.run","after":"hooks/landing.py"}]
}
```

In that package create `commands/version/status.py`.

```python
from aos.sdk import command, option


@command(write=False)
@option("--target", required=True)
def command(ctx, target):
    """Report pending version intents for a branch."""
    return {"target": target, "count": 0}
```

Create `hooks/landing.py` beside the commands directory.

```python
from aos.sdk import after_hook


@after_hook(write=False)
def after(ctx, result):
    if (
        result.execution == "executed"
        and result.code == "merged_pending_reconciliation"
    ):
        report = ctx.run("demo.version.status", target=result.data.target)
        if report.ok:
            ctx.note(f"Pending version intents: {report.data.count}")
```

Inspect `aos --repo-root . --operator setup check`. Review the package and use its `extensions.digest` in `aos --repo-root . --operator setup activate DIGEST` in the primary checkout. Check also reports unrelated harness readiness gaps. Then try `aos --repo-root . --operator --trace demo version status --target development`. This example works without fleet enrollment. A command that uses the fleet API needs an enrolled checkout and an authorized actor.

## What runs

The order in the configuration selects the first compatible provider. Explicitly approve duplicate leaves using the exact ordered `replace` list in the [registration contract](specs/0.9-cli/plugins.md). The package name sets the directory. The commands map sets the namespaces. Both must be explicit. No bundled command currently opts into replacement.

The operator approves trusted Python. Activation imports code to validate the interface. All worktrees use the selected private snapshot until another activation. Editing a file does not activate it. After a damaged selection, use the bundled setup commands to check and activate a reviewed digest again. Fleet holds, releases and the independent overdue check remain accessible.

Hooks run in list order. The before hook receives `ctx`. It can change declared editable options and declared environment keys, give guidance or explicitly refuse. An after hook receives `ctx, result`. Use `ctx.run` for another command, `ctx.api` for a typed operation and `ctx.script` for an approved package executable. Both hook phases may write. Mark reads with `write=False`. Journal external effects and make each follow-up safe to repeat independently. A merge receipt does not authorize a release.

Use `--trace` for normal execution with step information. Use `--dry-run` for a preview. Unsupported writes are skipped, and a skipped prerequisite defers its dependent command. A command declaring `dry_run=True` must honor `ctx.dry_run` for all direct I/O. Trusted Python is not sandboxed. Use `--json` for the result envelope and inspect the retry rule and follow-ups before deciding whether to try again. Use `--raw-json` for scripts that require the earlier unwrapped output.
