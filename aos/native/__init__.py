"""Native dispatch without enrollment, workspace admission or command replay."""

import os
import sys

# signal.py imports enum for its Signals wrappers. This path needs only the
# plain signal numbers and handlers, so use the C module the wrapper builds on.
try:
    import _signal as signal
except ImportError:
    import signal

from . import accounts

_KNOWN = {
    "git": frozenset(
        [
            "add",
            "branch",
            "checkout",
            "cherry-pick",
            "clone",
            "commit",
            "diff",
            "fetch",
            "log",
            "merge",
            "pull",
            "push",
            "rebase",
            "restore",
            "revert",
            "show",
            "status",
            "switch",
            "tag",
            "worktree",
        ]
    ),
    "gh": frozenset(["api", "auth", "issue", "pr", "repo", "run", "workflow"]),
}


def _wait(child):
    previous = {}

    def forward(signum, frame):
        try:
            os.kill(child, signum)
        except ProcessLookupError:
            pass

    try:
        for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGQUIT, signal.SIGTERM):
            if signal.getsignal(sig) != signal.SIG_IGN:
                previous[sig] = signal.signal(sig, forward)
        return os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def run(
    root, tool, args, *, dry_run=False, trace=False, current=False, trusted_role=None
):
    if tool not in ("git", "gh"):
        raise ValueError("unknown native tool")
    if dry_run:
        print(f"Would run {tool} (arguments omitted)")
        return 0
    # Local introspection never needs credentials or a signature. In particular,
    # don't invoke Git a second time just to resolve a working-directory query.
    local = (
        tool == "git"
        and args[:1] in (["rev-parse"], ["version"], ["--version"], ["symbolic-ref"])
        and not trace
    )
    config = None if local or current and tool != "git" else accounts.trusted(root)
    try:
        env = accounts.resolve(config, tool, current=current, trusted_role=trusted_role)
    except accounts.AccountError as exc:
        print(
            f"aos: {exc}. To use existing credentials run aos --account current {tool} …",
            file=sys.stderr,
        )
        return 2
    if trace:
        login = (
            accounts.selected(config, current=current, trusted_role=trusted_role)
            or "current"
        )
        print(
            f"aos: {tool} account={login} trusted_settings={config is not None}",
            file=sys.stderr,
        )
    if tool == "git" and args[:1] == ["commit"]:
        from .attribution import prepare

        try:
            prepared = prepare(root, args, config)
            if config is None and prepared != args:
                print(
                    "aos: trusted settings unavailable, omitting optional attribution",
                    file=sys.stderr,
                )
            args = prepared
        except (OSError, ValueError, RuntimeError):
            pass

    sub = args[0] if args and args[0] in _KNOWN[tool] else None
    operation = f"{tool}.{sub}" if sub else tool

    from contextlib import nullcontext
    from types import SimpleNamespace

    from aos.observe.trace import event as _event
    from aos.observe.trace import invocation

    capture = (
        invocation(root, operation, output_mode="native")
        if os.getenv("AOS_NATIVE_EVENTS") != "off"
        else nullcontext(SimpleNamespace())
    )
    with capture as call:
        try:
            child = os.posix_spawnp(
                tool, [tool, *args], env, setsigdef=(signal.SIGPIPE, signal.SIGXFSZ)
            )
        except OSError as exc:
            print(f"aos: cannot launch {tool}: {exc.strerror}", file=sys.stderr)
            call.exit_code = 127 if isinstance(exc, FileNotFoundError) else 126
            return call.exit_code
        code = _wait(child)
        if code < 0:
            _event("native.signal", signal=-code)
        call.exit_code = 128 + (-code) if code < 0 else code

    if code < 0:
        sig = -code
        if sig not in (signal.SIGKILL, signal.SIGSTOP):
            signal.signal(sig, signal.SIG_DFL)
        os.kill(os.getpid(), sig)
        return 128 + sig
    return code
