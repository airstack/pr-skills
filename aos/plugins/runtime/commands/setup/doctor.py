import click

from aos.core import layout
from aos.core.context import emit


@click.command()
@click.pass_context
def doctor(ctx):
    """Verify installed bytes and the prepared cache. Do not run a migration.

    Exit 1 on damage or interrupted publication. This check neither needs a
    running watcher nor opens the fleet database.

    Example
      aos --operator setup doctor
    """
    import importlib.metadata
    import subprocess

    from aos.distribution.packaging import cache, validate_cache
    from aos.distribution.release import release
    from aos.plugins.scoped.policy import trusted_warning

    from .repair_adapter import permissions

    repo = ctx.find_root().params.get("repo_root")
    if not repo:
        raise click.UsageError("select the installed checkout with --repo-root")
    repo = repo.resolve()
    interrupted = (ctx.obj.root.parent / "aos-install/pending").exists()
    result = {"interrupted": interrupted, "ready": False}
    try:
        bundle = release(repo)
        result.update(bundle.summary)
        validate_cache(
            cache() / bundle.runtime,
            repo / layout.directory(repo) / "runtime",
            bundle.runtime,
            smoke_test=False,
        )
        result["ready"] = not interrupted
        if warning := trusted_warning(repo, layout.directory(repo)):
            result["policy_warning"] = warning
        try:
            if permissions(repo):
                result["telemetry_warning"] = (
                    "Group or other write access prevents registration. Run aos --operator setup repair-adapter."
                )
        except (ValueError, OSError) as exc:
            result["telemetry_warning"] = str(exc)
    except (
        ValueError,
        OSError,
        subprocess.SubprocessError,
        importlib.metadata.PackageNotFoundError,
    ) as exc:
        result["problem"] = str(exc)
    if interrupted:
        result["next"] = (
            "Inspect the pending installation. Resume a 0.8.5 transition with scripts/transition.py. For 0.9 updates repeat the original preview or use aos --operator setup update --rollback."
        )
    emit(result)
    if not result["ready"]:
        ctx.exit(1)


doctor.aos_write = False
