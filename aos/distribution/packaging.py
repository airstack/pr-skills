"""Verify and prepare locked, offline AOS runtime packages."""

import base64
import compileall
import hashlib
import importlib.metadata
import json
import os
import pwd
import subprocess
import sys
import tempfile
import tomllib
import venv
from pathlib import Path

from aos.core.layout import directory

HOME = ".aos"
ADAPTER = "pr-telemetry-fleet.py"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def payload(root):
    """Package only runtime code, static plugin selection and dependency inputs."""
    files = [root / "pyproject.toml", root / "uv.lock", root / "aos/plugins.json"]
    files.extend(sorted((root / "aos").rglob("*.py")))
    for path in files:
        require(path.is_file() and path.resolve() == path, "missing or linked source")
        yield path.relative_to(root).as_posix(), path.read_bytes()


def manifest(files):
    info = {"format": 1, "files": {name: sha(body) for name, body in files.items()}}
    return (json.dumps(info, sort_keys=True, indent=2) + "\n").encode()


def verified_files(checkout, *, home=None):
    """Capture each runtime file exactly once, including the executable bit."""
    root = checkout / (home or directory(checkout))
    require(
        not root.is_symlink() and not (root / "runtime").is_symlink(), "linked runtime"
    )
    files = {}

    def add(path):
        require(
            path.is_file() and not path.is_symlink(), "missing or linked runtime file"
        )
        name = path.as_posix().removeprefix(str(root) + "/")
        files[name] = (path.read_bytes(), bool(path.stat().st_mode & 0o100))

    add(root / "aos")
    require(
        files["aos"][1] and os.access(root / "aos", os.X_OK),
        "launcher must be executable",
    )
    add(root / ADAPTER)
    required = {"runtime/pyproject.toml", "runtime/uv.lock", "runtime/aos/plugins.json"}
    for path in (root / "runtime").rglob("*"):
        require(not path.is_symlink(), "linked runtime file")
        if not path.is_dir():
            name = path.as_posix().removeprefix(str(root) + "/")
            require(
                name in required
                or (name.startswith("runtime/aos/") and name.endswith(".py")),
                "unexpected runtime file",
            )
            add(path)
    require(required <= files.keys(), "incomplete runtime")
    lock = manifest({k: value[0] for k, value in files.items()})
    pin = sha(lock)
    add(root / "runtime.lock")
    add(root / "runtime.sha256")
    require(
        files["runtime.lock"][0] == lock
        and files["runtime.sha256"][0] == (pin + "\n").encode(),
        "runtime lock mismatch",
    )
    return pin, files


def verify(checkout, *, home=None):
    return verified_files(checkout, home=home)[0]


def dependencies(root):
    project = tomllib.loads((root / "pyproject.toml").read_text())
    locked = tomllib.loads((root / "uv.lock").read_text())
    versions = {
        p["name"]: p["version"] for p in locked["package"] if "registry" in p["source"]
    }
    for spec in project["project"]["dependencies"]:
        name, version = spec.split("==")
        require(
            name in ("click", "msgspec") and versions.get(name) == version,
            "unsupported runtime lock",
        )
        distribution = importlib.metadata.distribution(name)
        require(
            distribution.version == version,
            "run prepare in the locked development environment",
        )
        # Copy installed RECORD entries rather than invoking a package installer.
        # Only the two locked runtime packages are part of the environment.
        for entry in distribution.files or ():
            require(
                entry.parts[0] in (name, f"{name}-{version}.dist-info")
                and ".." not in entry.parts,
                "unexpected dependency file",
            )
            if "__pycache__" in entry.parts:
                continue
            body = entry.locate().read_bytes()
            if entry.name != "RECORD":
                actual = (
                    base64.urlsafe_b64encode(hashlib.sha256(body).digest())
                    .decode()
                    .rstrip("=")
                )
                require(
                    entry.hash
                    and entry.hash.mode == "sha256"
                    and actual == entry.hash.value,
                    "installed dependency differs from RECORD",
                )
            yield str(entry), body


def prepared_files(root, pin):
    for key, data in payload(root):
        if key.startswith("aos/"):
            yield key, data
    yield "aos/runtime.sha256", (pin + "\n").encode()
    yield from dependencies(root)


def probe(root, *args):
    try:
        result = subprocess.run(
            [root / "bin/python", "-I", "-B", "-m", "aos", "--raw-json", *args],
            capture_output=True,
            timeout=10,
            check=True,
        )
    except subprocess.SubprocessError as exc:
        raise ValueError(
            "prepared runtime did not pass its command checks, inspect the candidate and active extensions"
        ) from exc
    return json.loads(result.stdout)


def smoke(root):
    require(
        probe(root, "api", "schema")["writer"].endswith("-" + root.name),
        "prepared writer pin mismatch",
    )


def check_routes(checkout, pin):
    """Check the active catalog against the prepared runtime without invoking plugins."""
    report = probe(
        cache() / pin, "--repo-root", str(checkout), "--operator", "setup", "explain"
    )
    required = {
        "setup.init",
        "setup.update",
        "setup.version",
        "setup.doctor",
        "setup.activate",
        "setup.explain",
        "service.watcher.status",
        "protocol",
        "pr.landing.run",
    }
    require(
        required <= report["commands"].keys(),
        "missing required setup or workflow routes",
    )


def site(root):
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    return root / "lib" / version / "site-packages"


def bytecode(packages):
    return {
        path.relative_to(packages).as_posix(): sha(path.read_bytes())
        for path in packages.rglob("*.pyc")
    }


def validate_cache(root, source, pin, *, smoke_test=True):
    require(
        root.is_dir()
        and root.resolve() == root
        and root.stat().st_uid == os.getuid()
        and not root.stat().st_mode & 0o022,
        "invalid cache path",
    )
    marker = root / "ready"
    require(
        not marker.is_symlink() and marker.read_text() == pin + "\n", "incomplete cache"
    )
    require(
        (root / "bin/python").resolve() == Path(sys.executable).resolve(),
        "unexpected cached interpreter",
    )
    packages = site(root)
    require(packages.resolve() == packages, "linked site-packages")
    expected = dict(prepared_files(source, pin))
    for key, data in expected.items():
        require((packages / key).read_bytes() == data, "cache mismatch")
    compiled = bytecode(packages)
    require(
        compiled == json.loads((root / "bytecode.json").read_text()),
        "bytecode mismatch",
    )
    files = expected.keys() | compiled.keys()
    for path in packages.rglob("*"):
        require(
            not path.is_symlink()
            and (path.is_dir() or path.relative_to(packages).as_posix() in files),
            "unexpected cached file",
        )
    if smoke_test:
        smoke(root)


def cache():
    base = Path(
        os.environ.get("AOS_RUNTIME_CACHE")
        or Path(pwd.getpwuid(os.getuid()).pw_dir) / ".cache/aos/runtimes"
    )
    require(base.is_absolute(), "AOS_RUNTIME_CACHE must be absolute")
    return base


def prepare(checkout, *, home=None):
    home = home or directory(checkout)
    pin = verified_files(checkout, home=home)[0]
    source = checkout / home / "runtime"
    base = cache()
    require(
        not base.resolve().is_relative_to(checkout.resolve()),
        "cache must be outside checkout",
    )
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(
        base.resolve() == base
        and base.stat().st_uid == os.getuid()
        and not base.stat().st_mode & 0o077,
        "runtime cache must be private",
    )
    target = base / pin
    require(not target.is_symlink(), "linked runtime cache")
    if target.exists():
        validate_cache(target, source, pin)
        return pin
    with tempfile.TemporaryDirectory(dir=base) as temp:
        stage = Path(temp) / pin
        venv.EnvBuilder(with_pip=False, symlinks=True).create(stage)
        stage.chmod(0o700)
        packages = site(stage)
        for name, data in prepared_files(source, pin):
            path = packages / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        require(
            verified_files(checkout, home=home)[0] == pin,
            "source changed during preparation",
        )
        require(
            compileall.compile_dir(
                str(packages), quiet=2, stripdir=str(packages), optimize=0
            ),
            "compilation failed",
        )
        (stage / "bytecode.json").write_text(
            json.dumps(bytecode(packages), sort_keys=True)
        )
        smoke(stage)
        (stage / "ready").write_text(pin + "\n")
        try:
            stage.rename(target)
        except OSError:
            if not (target / "ready").is_file():
                raise
            validate_cache(target, source, pin)
    return pin
