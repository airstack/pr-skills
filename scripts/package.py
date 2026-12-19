"""Build or check a local AOS package without fetching dependencies."""

import argparse
import importlib.metadata
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
from aos.distribution.packaging import (
    ADAPTER,
    HOME,
    manifest,
    payload,
    prepare,
    require,
    sha,
    verify,
)
from aos.distribution.release import skill_files


def build(checkout, skills=None):
    require(
        not checkout.exists() and not checkout.is_symlink(),
        "destination must not exist",
    )
    # Bootstrap must work before the pinned interpreter or dependencies are loaded.
    launcher = (SOURCE / "scripts/launcher.py").read_bytes()
    bootstrap = (SOURCE / "aos/core/layout.py").read_bytes()
    files = {
        "aos": launcher.replace(b"from aos.core.layout import directory", bootstrap)
    }
    files[ADAPTER] = (SOURCE / "scripts" / ADAPTER).read_bytes()
    files.update(("runtime/" + k, v) for k, v in payload(SOURCE))
    # RC4's updater verifies Python payloads only. Keep the editable template
    # upstream and lock its exact text into the prepared runtime.
    template = SOURCE / "aos/plugins/distribution/reports/report.html"
    require(not template.is_symlink(), "linked report template")
    files["runtime/aos/plugins/distribution/reports/template.py"] = (
        "HTML = " + repr(template.read_text(encoding="utf-8")) + "\n"
    ).encode()
    board = SOURCE / "aos/plugins/scoped/templates/board"
    defaults = {}
    for name in ("issue", "decision"):
        path = board / (name + ".md")
        require(path.resolve() == path, "linked board template")
        defaults[name] = path.read_text(encoding="utf-8")
    files["runtime/aos/plugins/scoped/board_defaults.py"] = (
        "DEFAULTS = " + repr(defaults) + "\n"
    ).encode()
    lock = manifest(files)
    pin = sha(lock)
    with tempfile.TemporaryDirectory(dir=checkout.parent) as temp:
        stage = Path(temp) / HOME
        for name, data in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        stage.chmod(0o755)
        (stage / ADAPTER).chmod(0o644)
        (stage / "aos").chmod(0o755)
        (stage / "runtime.lock").write_bytes(lock)
        (stage / "runtime.sha256").write_text(pin + "\n")
        if skills is not None:
            tag, paired = skill_files(skills.resolve(), home=HOME)
            require(tag, "no installed v0.9 skills lock")
            for name, (data, executable) in paired.items():
                path = Path(temp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(0o755 if executable else 0o644)
        checkout.mkdir(mode=0o700)
        if skills is not None:
            (Path(temp) / ".agents").rename(checkout / ".agents")
        stage.rename(checkout / HOME)
    return pin


def main():
    commands = {"build": build, "verify": verify, "prepare": prepare}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=commands)
    parser.add_argument("checkout", type=Path)
    parser.add_argument(
        "--skills",
        type=Path,
        help="Pair build with the locked skill files of a reviewed local v0.9 distribution.",
    )
    parser.add_argument(
        "--candidate",
        action="store_true",
        help="Verify or prepare the canonical .aos release package independently of AOS_DIR.",
    )
    args = parser.parse_args()
    if args.candidate and args.action == "build":
        parser.error("build always creates a canonical candidate")
    if args.skills and args.action != "build":
        parser.error("--skills applies only to build")
    try:
        destination = args.checkout.absolute()
        if args.action == "build":
            pin = build(destination, args.skills)
        else:
            home = HOME if args.candidate else None
            pin = commands[args.action](destination, home=home)
            if args.action == "verify":
                skill_files(destination, home=home)
    except (
        ValueError,
        OSError,
        subprocess.SubprocessError,
        importlib.metadata.PackageNotFoundError,
    ) as exc:
        parser.error(str(exc))
    print(json.dumps({"action": args.action, "pin": pin}))


if __name__ == "__main__":
    main()
