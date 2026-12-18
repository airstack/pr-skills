"""Route native payloads before loading Click or interpreting fleet options."""

import os
import sys

NATIVE = ("git", "gh")


def native_request(args):
    """Only flags preceding a native verb belong to AOS."""
    index = 0
    current = dry_run = trace = False
    while index < len(args):
        token = args[index]
        if token in NATIVE:
            return (
                token,
                args[index + 1 :],
                {"current": current, "dry_run": dry_run, "trace": trace},
            )
        if token == "--dry-run":
            dry_run = True
        elif token == "--trace":
            trace = True
        elif token == "--account=current":
            current = True
        elif token == "--account" and args[index + 1 : index + 2] == ["current"]:
            current = True
            index += 1
        else:
            return None
        index += 1
    return None


def installed_args(checkout, args):
    """Apply identity handling only on routes using the managed workspace."""
    own = args[: args.index("--")] if "--" in args else args
    for arg in own:
        flag = arg.partition("=")[0]
        if flag in ("--as", "--repo-root", "--workspace"):
            raise ValueError(
                f"remove {flag}. Run from your checkout with AOS_SEAT and AOS_EXECUTION, or use --operator in an unbound shell."
            )
    seat, execution = os.getenv("AOS_SEAT"), os.getenv("AOS_EXECUTION")
    if bool(seat) != bool(execution):
        raise ValueError("AOS_SEAT and AOS_EXECUTION must be supplied together")
    flags = ["--repo-root", checkout]
    if seat:
        if "--operator" in own:
            raise ValueError(
                "remove --operator for a bound seat, or use an unbound shell for operator commands"
            )
        flags.extend(("--as", seat, execution))
    return flags + args


def main(checkout=None):
    args = sys.argv[1:]
    if request := native_request(args):
        from .native import run

        tool, payload, options = request
        raise SystemExit(run(checkout or os.getcwd(), tool, payload, **options))

    if checkout is not None:
        from .installed import run_scoped, scoped_request

        if scoped_request(args):
            return run_scoped(checkout, args)

        try:
            sys.argv[1:] = installed_args(checkout, args)
        except ValueError as error:
            if args[:1] == ["hook"]:
                raise SystemExit(0) from None
            print(f"aos: {error}", file=sys.stderr)
            raise SystemExit(2) from None

    from .cli import main as cli_main

    cli_main(installed=checkout is not None)


if __name__ == "__main__":
    main(sys.argv.pop(1))
