"""Runtime document roots. Resolving a workspace never binds a seat."""

from pathlib import Path
import subprocess

from aos.core import Failure
from aos.docs.roots import Refusal
from aos.host import config, projects
from aos.host.cli import Host
from . import files, workspaces


def resolve(roots, key):
    if key == "workspace" and roots.workspace:
        return roots.workspace
    try:
        layers = projects.resolve()
        if not layers["runtime"]["memory"]["enabled"]:
            raise Refusal("memory_disabled")
        if key == "machine":
            folder = config.primary(Path.cwd()).parents[1]
            if subprocess.run(["git", "check-ignore", "-q", "--", "AGENTS.local.md"], cwd=folder).returncode:
                raise Refusal("machine_file_must_be_ignored")
            return folder
        host = Host(layers)
        try:
            instance = host.providers[host.registry.providers["harness"]].identify(layers["machine_id"])
            token, _ = workspaces.bound(host.store, instance)
            roots.workspace = files.workspace(host.store.root, token.seat)
            return roots.workspace
        finally:
            host.close()
    except (Failure, OSError, ValueError) as exc:
        raise Refusal("workspace_unavailable", "Start a seat with memory enabled.") from exc
