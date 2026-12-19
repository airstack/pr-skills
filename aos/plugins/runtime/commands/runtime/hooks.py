import shlex
from pathlib import Path

import click

from aos.core import layout
from aos.core.context import emit


@click.command()
@click.argument("harness", type=click.Choice(["claude", "codex"]))
@click.option(
    "--launcher",
    type=click.Path(path_type=Path),
    help="Explicit launcher path. Defaults to the project launcher.",
)
def hooks(harness, launcher):
    """Print a JSON project settings fragment. Never change harness settings.

    Example
      aos machine hooks claude
      aos machine hooks codex --launcher /project/.aos/aos
    """
    base = layout.directory(Path.cwd())
    if launcher:
        command = shlex.quote(str(launcher))
    elif harness == "claude":
        command = '"${CLAUDE_PROJECT_DIR:-.}/' + base + '/aos"'
    else:
        command = "./" + base + "/aos"
    hooks = {}
    for event in (
        "SessionStart",
        "PreCompact",
        "Stop" if harness == "claude" else "PostCompact",
    ):
        action = {
            "type": "command",
            "command": f"{command} hook observe {harness} {event}",
            "timeout": 5,
        }
        group = {"hooks": [action]}
        if harness == "claude" and event == "SessionStart":
            group["matcher"] = "compact"
        hooks[event] = [group]
    emit({"hooks": hooks})
