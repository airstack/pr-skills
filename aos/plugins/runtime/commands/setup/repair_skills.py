import click

from aos.core.context import emit
from aos.distribution.discovery import create, inspect
from aos.distribution.release import skill_files


@click.command("repair-skills")
@click.option("--apply", is_flag=True, help="Create only the missing relative link.")
@click.pass_context
def repair_skills(ctx, apply):
    """Preview or restore Claude discovery of this checkout's installed skills.

    Example
      aos --operator setup repair-skills --apply
    """
    args = ctx.find_root().params
    root = args.get("repo_root")
    if not root or not args["operator"]:
        raise click.UsageError("use --repo-root PATH --operator")
    root = root.resolve()
    if (
        not skill_files(root)[0]
        or (ctx.obj.root.parent / "aos-install/pending").exists()
    ):
        raise click.ClickException("Finish installing the paired skills first.")
    writing = apply and not args["dry_run"]
    report = create(root) if writing else inspect(root)
    emit(report)
    if report["state"] != "ok" and (writing or report["state"] != "missing"):
        ctx.exit(1)


repair_skills.aos_dry_run = True
