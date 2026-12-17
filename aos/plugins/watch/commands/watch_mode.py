import click

from aos.core.context import deliver


@click.command("watch-mode")
@click.argument("choice", type=click.Choice(("manual", "auto")))
@click.option(
    "--fleet",
    is_flag=True,
    help="Apply to every execution as an authorized supervisor.",
)
@click.pass_obj
def watch_mode(workspace, choice, fleet):
    """Opt this execution out of automatic waits or restore configured behavior.

    Example
      aos --as ops e2 watch-mode manual
    """
    with workspace.authority() as authority:
        deliver(
            authority.call("watch.mode", {"enabled": choice == "auto", "fleet": fleet})
        )
