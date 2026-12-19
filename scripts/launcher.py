#!/bin/sh
""":"
# Prefer the platform interpreter over version-manager shims on the hot path.
if [ -x /usr/bin/python3 ]; then
    exec /usr/bin/python3 -I -S "$0" "$@"
fi
exec python3 -I -S "$0" "$@"
":"""

"""Portable AOS launcher. No dependency resolution or script discovery here."""

import os
import pwd
import sys

from aos.core.layout import directory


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
    # A package without Git metadata can still be inspected before git init.
    base = checkout
    while not os.path.lexists(os.path.join(checkout, ".git")):
        parent = os.path.dirname(checkout)
        if parent == checkout:
            checkout = base
            break
        checkout = parent
    expected = os.path.join(checkout, directory(checkout))
    if here != expected:
        stop(f"launcher at {here} disagrees with configured directory {expected}")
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
    for cache_dir in (os.path.dirname(root), root):
        info = os.stat(cache_dir)
        if (
            os.path.realpath(cache_dir) != cache_dir
            or info.st_uid != os.getuid()
            or info.st_mode & 0o022
        ):
            stop("runtime cache must be private")
    if os.path.islink(os.path.join(root, "ready")):
        stop("invalid runtime marker")
    with open(os.path.join(root, "ready"), encoding="ascii") as f:
        if f.read(66) != pin + "\n":
            stop("incorrect runtime pin")
    # Native modules use only the standard library. Load them directly from
    # the prepared distribution to avoid a second interpreter startup.
    # Ordinary verbs go straight to the pinned runtime. Only native verbs
    # and leading options need the fast path classifier.
    candidate = args and (args[0] in ("git", "gh") or args[0].startswith("-"))
    if candidate and sys.version_info >= (3, 11) and sys.flags.isolated:
        lib = os.path.join(root, "lib")
        versions = [v for v in os.listdir(lib) if v.startswith("python")]
        if len(versions) == 1:
            sys.dont_write_bytecode = True
            sys.path.append(os.path.join(lib, versions[0], "site-packages"))
            try:
                from aos.entry import native_request

                request = native_request(args)
                if request:
                    from aos.native import run
            except (ImportError, SyntaxError):
                request = None
            if request:
                tool, payload, options = request
                raise SystemExit(run(checkout, tool, payload, **options))

    command = [python, "-I", "-B", "-m", "aos.entry", checkout, *args]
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
    except (OSError, ValueError) as exc:
        stop(str(exc))
