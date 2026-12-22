"""Check shared worktree settings with the primary checkout's local overrides."""

import argparse
import json
import sys
from pathlib import Path

release = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(release / "lib" if (release / "lib/aos").is_dir() else release))

from aos import VERSION
from aos.host import config, pin, projects
from aos.host.catalog import Providers


def check(worktree):
    source = worktree

    def inspecting(name):
        nonlocal source
        source = (primary if name == "runtime.local.jsonc" else candidate) / name

    try:
        layout = config.git_layout(worktree)
        candidate = layout[2] / ".aos/config"
        primary = config.primary(worktree, layout=layout)
        layers = config.read_checkout(candidate, local_dir=primary, inspecting=inspecting)
        source = candidate / "project.jsonc"
        project = layers["project"]
        proposed = pin.project_pin(project.get("aos"))
        if VERSION and pin.compatibility(proposed, VERSION) != "equal":
            verdict = pin.compatibility(proposed, VERSION)
            release_hint = f"a release in series {proposed}" if pin.SERIES.fullmatch(proposed) else proposed
            hint = (f"pin {proposed} · running {VERSION} · {verdict} · "
                    f"install {release_hint} and run its guides/check-config.py")
            if verdict == "incompatible":
                raise pin.PinError(hint)
            print(f"{source}: {hint}", file=sys.stderr)
        root = pin.home() / "projects" / project["id"]
        projects.adapter_defaults(layers)
        Providers(root, project["adapters"], layers)
        source = root / "config.jsonc"
        if source.resolve() != source:
            raise ValueError("Use a regular machine config without symlinks")
        projects.machine_settings(layers, source if source.exists() else None)
    except (ValueError, OSError, OverflowError, RecursionError) as error:
        cause = error.__cause__
        if isinstance(cause, json.JSONDecodeError):
            sys.exit(f"{source}:{cause.lineno}: {cause.msg}")
        detail = cause if isinstance(cause, ValueError) else error
        sys.exit(f"{source}: {detail}")
    print(f"Valid configuration in {candidate}")
    local = primary / "runtime.local.jsonc"
    print(f"Local overrides: {local if local.exists() else 'none'}")
    print(f"Machine: {source if source.exists() else 'defaults'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worktree", type=Path, nargs="?", default=Path.cwd())
    check(parser.parse_args().worktree)
