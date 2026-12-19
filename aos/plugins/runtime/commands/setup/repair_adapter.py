"""Telemetry checks apply to the adapter directory and its direct Python files."""

import os
import stat
from contextlib import ExitStack

import click

from aos.core import layout
from aos.core.context import emit
from aos.distribution.packaging import ADAPTER, require


def permissions(repo, *, approved=None):
    root = repo / layout.directory(repo)
    with ExitStack() as stack:

        def opened(path, flags, **kwargs):
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | flags, **kwargs)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            require(info.st_uid == os.getuid(), "telemetry adapter ownership mismatch")
            return fd, info

        directory, parent = opened(root, os.O_DIRECTORY)
        require(
            [n for n in os.listdir(directory) if n.endswith(".py")] == [ADAPTER],
            "unexpected or missing telemetry adapter sibling",
        )
        adapter, file = opened(ADAPTER, os.O_NONBLOCK, dir_fd=directory)
        require(
            stat.S_ISREG(file.st_mode) and file.st_nlink == 1,
            "expected a private regular adapter file",
        )
        updates = [
            (fd, info.st_mode)
            for fd, info in ((directory, parent), (adapter, file))
            if info.st_mode & 0o022
        ]
        if approved is not None:
            require(
                os.read(adapter, len(approved) + 1) == approved,
                "adapter changed after verification",
            )
            for fd, mode in updates:
                os.fchmod(fd, stat.S_IMODE(mode) & ~0o022)
        return len(updates)


@click.command("repair-adapter")
@click.pass_context
def repair_adapter(ctx):
    """Remove group and other write bits from the verified telemetry adapter and its directory.

    Example
      aos --operator setup repair-adapter
    """
    from aos.distribution.release import release

    params = ctx.find_root().params
    repo = params.get("repo_root")
    if not repo or not params["operator"]:
        raise click.UsageError("use --repo-root PATH --operator")
    if (ctx.obj.root.parent / "aos-install/pending").exists():
        raise click.ClickException("Finish the pending install first.")
    try:
        repo = repo.resolve()
        bundle = release(repo)
        require(
            "aos.1-" + bundle.runtime == ctx.obj.registry(None).writer,
            "installed runtime mismatch",
        )
        count = permissions(
            repo, approved=bundle.files[f"{layout.directory(repo)}/{ADAPTER}"][0]
        )
    except (ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    emit({"repaired": count})
