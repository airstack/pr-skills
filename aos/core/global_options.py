"""Recognize root options without parsing a command twice or opening its files."""

import click


def options(command):
    return {
        flag: param
        for param in command.params
        if isinstance(param, click.Option)
        for flag in (*param.opts, *param.secondary_opts)
    }


def normalize(root, args):
    """Keep all tokens after -- intact, including forwarded tools' own options."""
    globals_ = options(root)
    command, local = root, {}
    prefix, rest = [], []
    i = 0
    while i < len(args):
        token = args[i]
        if token == "--":
            rest.extend(args[i:])
            break
        flag, attached, _ = token.partition("=")
        option = local.get(flag) or globals_.get(flag)
        if option is None:
            if isinstance(command, click.Group) and not token.startswith("-"):
                command = command.commands.get(token)
                local = options(command) if command else {}
            rest.append(token)
            i += 1
            continue
        size = (
            1 if option.is_flag or option.count else 1 + option.nargs - bool(attached)
        )
        values = args[i + 1 : i + size]
        if len(values) != size - 1 or "--" in values:
            raise click.UsageError(f"{flag} requires {option.nargs} value(s).")
        # Never run a write if an incomplete option could swallow --dry-run.
        if any(value.partition("=")[0] in globals_ for value in values):
            raise click.UsageError(
                f"Missing value before a global option. For a literal use {flag}=VALUE."
            )
        dest = rest if flag in local else prefix
        dest.extend(args[i : i + size])
        i += size
    return prefix + rest


def route_help(command, args):
    """Show only validated command names, never positional values or secrets."""
    path = ["aos"]
    for name in args:
        if not isinstance(command, click.Group) or name not in command.commands:
            break
        path.append(name)
        command = command.commands[name]
    return " ".join([*path, "--help"])
