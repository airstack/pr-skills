"""Process-local GitHub account selection. No role hints are authoritative."""

import os


class AccountError(ValueError):
    """Cannot establish the requested identity."""


def directories(root):
    git = os.path.join(root, ".git")
    if os.path.isfile(git):
        with open(git, encoding="utf-8") as f:
            marker = f.read().strip()
        if not marker.startswith("gitdir: "):
            raise ValueError("invalid gitdir")
        git = os.path.realpath(os.path.join(root, marker[8:]))
    common = os.path.join(git, "commondir")
    if os.path.isfile(common):
        with open(common, encoding="utf-8") as f:
            return git, os.path.realpath(os.path.join(git, f.read().strip()))
    return git, git


def trusted(root):
    """Use only locally available remote-tracking objects, even in partial clones."""
    try:
        _, common = directories(root)
        if not os.path.isfile(os.path.join(common, "HEAD")):
            return None
        ref = "refs/remotes/origin/HEAD"
        if not os.path.exists(os.path.join(common, ref)) and not os.path.exists(
            os.path.join(common, "reftable")
        ):
            return None
    except (OSError, ValueError):
        return None

    import subprocess

    try:
        result = subprocess.run(
            [
                "git",
                "--no-replace-objects",
                "--git-dir",
                str(common),
                "cat-file",
                "--batch-command",
            ],
            input=f"info {ref}^{{commit}}\ncontents {ref}:.aos-pr-skills/config/config.json\n".encode(),
            capture_output=True,
            check=False,
            timeout=2,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
        )
        if result.returncode:
            return None
        commit, _, payload = result.stdout.partition(b"\n")
        if b" commit " not in commit:
            return None
        header, _, data = payload.partition(b"\n")
        if header.endswith(b" missing"):
            return {}
        if b" blob " in header and len(data) <= 65536:
            import json

            config = json.loads(data)
            if isinstance(config, dict):
                return config
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        pass
    return None


def selected(config, *, current=False, trusted_role=None):
    """Only the embedding host may supply trusted_role. Ignore all session hints."""
    if current or config is None:
        return None
    try:
        mapping = config.get("forge", {}).get("accounts", {})
        roles = mapping.get("roles", {})
        if trusted_role is not None and trusted_role in roles:
            login = roles[trusted_role]
        elif "default" in mapping:
            login = mapping["default"]
        else:
            return None
        if login is None:
            raise AccountError("missing mapped GitHub account")
    except (AttributeError, TypeError):
        raise AccountError("invalid trusted account map") from None
    return login


def resolve(config, tool: str, *, current=False, host="github.com", trusted_role=None):
    env = os.environ.copy()
    login = selected(config, current=current, trusted_role=trusted_role)
    if login is None:
        return env
    import re
    import subprocess

    if not isinstance(login, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", login
    ):
        raise AccountError("invalid mapped GitHub account")
    for key in (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
    ):
        env.pop(key, None)
    if host != "github.com" or env.get("GH_HOST", "github.com") != "github.com":
        raise AccountError("mapped accounts require github.com")
    try:
        result = subprocess.run(
            ["gh", "auth", "token", "--hostname", "github.com", "--user", login],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=5,
        )
        token = result.stdout.strip().decode("ascii")
        if result.returncode or not token or not token.isprintable():
            raise AccountError(f"configure gh login for {login}")
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        raise AccountError(f"cannot read gh login for {login}") from None
    env["GH_TOKEN"] = token
    if tool == "git":
        try:
            count = int(env.get("GIT_CONFIG_COUNT", "0"))
            if count < 0:
                raise ValueError
        except ValueError:
            raise AccountError("invalid Git configuration count") from None
        # Reset helper and header lists before adding the selected credential.
        for key, value in [
            ("http.extraHeader", ""),
            ("credential.helper", ""),
            ("credential.https://github.com.helper", "!gh auth git-credential"),
            ("credential.interactive", "false"),
        ]:
            env[f"GIT_CONFIG_KEY_{count}"] = key
            env[f"GIT_CONFIG_VALUE_{count}"] = value
            count += 1
        env.update(
            GIT_CONFIG_COUNT=str(count),
            GIT_ALLOW_PROTOCOL="https",
            GIT_TERMINAL_PROMPT="0",
        )
        for key in ("SSH_ASKPASS", "GIT_ASKPASS"):
            env.pop(key, None)
    return env


def environment(
    root, tool: str, *, current=False, host="github.com", trusted_role=None
):
    return resolve(
        None if current else trusted(root),
        tool,
        current=current,
        host=host,
        trusted_role=trusted_role,
    )
