"""Operator approval binds a fixed list of base-owned executables to one PR head."""

import re
import subprocess
from tempfile import TemporaryFile
from typing import Literal

import msgspec

from aos.core.api import Name, Refused, Wire
from aos.core.registry import digest
from aos.plugins.rounds.github import _file


class Manifest(Wire):
    aos: Literal[1]
    commands: dict[Name, str]
    required: tuple[Name, ...]


def green(output):
    """Accept a final success record, optionally followed by a runner explanation."""
    lines = output.rstrip().splitlines()
    if not lines:
        return False
    status, separator, reason = lines[-1].partition(" — ".encode())
    return status in (b"RESULT: OK", b"RESULT: PASS") and (
        not separator or bool(reason.strip())
    )


def build(forge, view, pr, plan, signoff, cfg, required, proof):
    steps = []
    verify = cfg.get("AOS_VERIFY_CMD")
    runner = cfg.get("AOS_GATE_RUNNER")
    if verify:
        # Only this two-token legacy form is supported. Never evaluate env as shell.
        recipe = re.fullmatch(r"just ([A-Za-z][A-Za-z0-9_-]*)", verify)
        argv = ["just", "--justfile", "justfile", recipe[1]] if recipe else [verify]
        steps.append([*argv, str(pr), view.evidence.head])
    if runner:
        manifest = msgspec.json.decode(
            _file(
                forge, view.tip, cfg.get("_directory", ".aos") + "/config/gates.json"
            ),
            type=Manifest,
        )
        names = list(dict.fromkeys([*manifest.required, *required]))
        if not names or any(name not in manifest.commands for name in names):
            raise Refused("landing.gate_approval_required")
        commands = [manifest.commands[name] for name in names]
        if any(
            not re.fullmatch(r"[a-zA-Z0-9_./][a-zA-Z0-9_.:/ @=-]{0,255}", cmd)
            for cmd in commands
        ):
            raise Refused("landing.invalid_gate_command")
        steps.append([runner, str(pr), view.evidence.head, *commands])
    elif required:
        raise Refused("landing.missing_gate_runner")
    if not steps and not proof:
        return {}
    for command in steps:
        if not re.fullmatch(
            r"(?:\./)?[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*", command[0]
        ) or ".." in command[0].split("/"):
            raise Refused("landing.invalid_gate_path")
    return {
        "repo": forge.repo,
        "repository_id": view.evidence.repository_id,
        "target": view.evidence.target,
        "base": view.tip,
        "head": view.evidence.head,
        "pr": pr,
        "plan": plan,
        "signoff": digest(signoff),
        "steps": steps,
        "resolutions": proof,
    }


def _git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, check=True, timeout=10
    ).stdout


def execute(root, job):
    """Check the trusted primary checkout before each explicit operator action."""
    try:
        for command, *args in job["steps"]:
            recipe = command == "just" and args[:2] == ["--justfile", "justfile"]
            path = root / ("justfile" if recipe else command)
            modes = (b"100755 blob ", b"100644 blob ") if recipe else (b"100755 blob ",)
            if (
                root.name == ".git"
                or not (root / ".git").is_dir()
                or path.resolve() != path
                or not path.is_file()
            ):
                raise Refused("landing.untrusted_gate_path")
            relative = path.relative_to(root).as_posix()
            base = job["base"]
            if (
                _git(root, "rev-parse", "HEAD").decode().strip() != base
                or _git(root, "status", "--porcelain", "--untracked-files=normal")
                or not _git(root, "ls-tree", base, "--", relative).startswith(modes)
                or _git(root, "show", f"{base}:{relative}") != path.read_bytes()
            ):
                raise Refused("landing.gate_checkout_changed")
            with TemporaryFile() as output:
                result = subprocess.run(
                    ["just", "--justfile", str(path), *args[2:]]
                    if recipe
                    else [str(path), *args],
                    cwd=root,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    timeout=1800,
                    check=False,
                )
                output.seek(max(0, output.tell() - 1024))
                passed = green(output.read())
            if result.returncode or not passed:
                raise Refused("landing.gate_not_green")
    except (subprocess.SubprocessError, OSError) as exc:
        raise Refused("landing.gate_unavailable") from exc
