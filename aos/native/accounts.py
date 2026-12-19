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


def trusted(root, *, with_directory=False, with_reader=False):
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
        from aos.core import jsonc, layout

        def blob(spec, limit):
            result = subprocess.run(
                [
                    "git",
                    "--no-replace-objects",
                    "--git-dir",
                    str(common),
                    "cat-file",
                    "--batch-command",
                ],
                input=f"contents {spec}\n".encode(),
                capture_output=True,
                check=True,
                timeout=2,
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            )
            header, _, raw = result.stdout.partition(b"\n")
            if header.endswith(b" missing"):
                return None
            if (
                b" blob " not in header
                or len(raw) > limit + 1
                or len(raw) != int(header.split()[-1]) + 1
            ):
                raise ValueError("invalid trusted configuration")
            return raw[:-1].decode("utf8")

        commit = (
            subprocess.check_output(
                [
                    "git",
                    "--no-replace-objects",
                    "--git-dir",
                    str(common),
                    "rev-parse",
                    "--verify",
                    ref + "^{commit}",
                ],
                stderr=subprocess.DEVNULL,
                timeout=2,
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            )
            .decode()
            .strip()
        )
        configured = layout.parse(blob(commit + ":.aos.env", 4096) or "")
        directory = layout.validate(os.environ.get("AOS_DIR", configured or ".aos"))
        if configured and directory != configured:
            return None
        raw = blob(f"{commit}:{directory}/config/config.jsonc", 65536)
        if raw is None:
            return None
        config = jsonc.loads(raw)

        def read_template(name, limit):
            # Pin the layout, policy and optional templates to the same commit.
            path = f"{directory}/templates/board/{name}.md"
            info = subprocess.check_output(
                [
                    "git",
                    "--no-replace-objects",
                    "--git-dir",
                    str(common),
                    "ls-tree",
                    "-l",
                    commit,
                    "--",
                    path,
                ],
                stderr=subprocess.DEVNULL,
                timeout=2,
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            )
            if not info:
                return None
            mode, kind, oid, size, _ = info.split(None, 4)
            if (
                mode not in (b"100644", b"100755")
                or kind != b"blob"
                or int(size) > limit
            ):
                raise ValueError("invalid trusted template")
            return blob(oid.decode("ascii"), limit)

        if isinstance(config, dict):
            if with_reader:
                return config, read_template
            return (directory, config) if with_directory else config
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    return None


def github_mapping(config):
    """Return the explicit provider policy, or None for the legacy layout."""
    try:
        mapping = config.get("forge", {}).get("accounts", {})
        if not isinstance(mapping, dict):
            raise AccountError("invalid trusted account map")
        if "github" not in mapping:
            return None
        value = mapping["github"]
        if (
            "default" in mapping
            or "roles" in mapping
            or not isinstance(value, dict)
            or set(value) - {"default", "roles"}
            or not isinstance(value.get("roles", {}), dict)
        ):
            raise AccountError("invalid or mixed forge.accounts.github mapping")
        for login in [
            *value.get("roles", {}).values(),
            *([value["default"]] if "default" in value else []),
        ]:
            validate_login(login)
        return value
    except AttributeError:
        raise AccountError("invalid trusted account map") from None


def validate_login(login):
    import re

    if not isinstance(login, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", login
    ):
        raise AccountError("invalid mapped GitHub account")


def selected(config, *, current=False, trusted_role=None):
    """Only the embedding host may supply trusted_role. Ignore all session hints."""
    if current or config is None:
        return None
    try:
        mapping = config.get("forge", {}).get("accounts", {})
        provider = github_mapping(config)
        if provider is not None:
            mapping = provider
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
    import subprocess

    validate_login(login)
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
    except (OSError, UnicodeError, subprocess.SubprocessError):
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


def github_environment(config, *, host="github.com", trusted_role=None):
    """Resolve a GitHub API identity without changing the shared login."""
    return resolve(config, "gh", host=host, trusted_role=trusted_role)
