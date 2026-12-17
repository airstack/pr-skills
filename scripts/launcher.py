#!/usr/bin/env -S python3 -I -S
"""Portable .aos-pr-skills/aos. No dependency resolution or script discovery here."""

import os
import pwd
import sys


def hook(args):
    return args[:1] == ["hook"]


def stop(reason):
    if hook(sys.argv[1:]):
        sys.exit(0)
    print("aos: " + reason, file=sys.stderr)
    sys.exit(2)


def cache():
    base = os.environ.get("AOS_RUNTIME_CACHE") or os.path.join(
        pwd.getpwuid(os.getuid()).pw_dir, ".cache", "aos", "runtimes"
    )
    if not os.path.isabs(base):
        stop("AOS_RUNTIME_CACHE must be absolute")
    return base


def launch(args):
    here = os.path.dirname(os.path.realpath(__file__))
    checkout = os.path.dirname(here)
    if os.path.commonpath([os.getcwd(), checkout]) != checkout:
        stop("run the launcher from its checkout")
    selector = os.path.join(here, "runtime.sha256")
    if os.path.islink(selector):
        stop("invalid runtime selector")
    with open(selector, encoding="ascii") as f:
        pin = f.read(66).strip()
    if len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
        stop("invalid runtime pin")
    root = os.path.join(cache(), pin)
    python = os.path.join(root, "bin", "python")
    if not os.path.isfile(python) or not os.path.isfile(os.path.join(root, "ready")):
        stop(
            "runtime unavailable; prepare this checkout with scripts/package.py prepare"
        )
    for directory in (os.path.dirname(root), root):
        info = os.stat(directory)
        if (
            os.path.realpath(directory) != directory
            or info.st_uid != os.getuid()
            or info.st_mode & 0o022
        ):
            stop("runtime cache must be private")
    if os.path.islink(os.path.join(root, "ready")):
        stop("invalid runtime marker")
    with open(os.path.join(root, "ready"), encoding="ascii") as f:
        if f.read(66) != pin + "\n":
            stop("incorrect runtime pin")
    own = args[: args.index("--")] if "--" in args else args
    for arg in own:
        flag = arg.partition("=")[0]
        if flag in ("--as", "--repo-root", "--workspace"):
            stop(
                f"remove {flag}. Run from your checkout with AOS_SEAT and AOS_EXECUTION, or use --operator in an unbound shell."
            )
    seat = os.environ.get("AOS_SEAT")
    execution = os.environ.get("AOS_EXECUTION")
    if bool(seat) != bool(execution):
        stop("AOS_SEAT and AOS_EXECUTION must be supplied together")
    flags = ["--repo-root", checkout]
    if seat:
        if "--operator" in own:
            stop(
                "remove --operator for a bound seat, or use an unbound shell for operator commands"
            )
        flags.extend(("--as", seat, execution))
    command = [python, "-I", "-B", "-m", "aos", *flags, *args]
    if hook(args):
        # Advisory harness observations must never prevent a user turn.
        import subprocess

        try:
            result = subprocess.run(
                command, check=False, capture_output=True, timeout=3
            )
        except subprocess.TimeoutExpired:
            return
        if result.returncode == 0:
            sys.stdout.buffer.write(result.stdout)
        return
    os.execv(python, command)


if __name__ == "__main__":
    try:
        launch(sys.argv[1:])
    except (OSError, UnicodeError) as exc:
        stop(str(exc))
