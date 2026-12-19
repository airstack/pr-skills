"""Pair skills and runtime for a rehearsal, or build from a verified release tag."""

import argparse
import os
import re
import subprocess
import sys
import tarfile
import tomllib
from hashlib import sha1
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .package import SOURCE, build
else:
    from package import SOURCE, build


def checked_version(version, tag):
    if not re.fullmatch("v" + re.escape(version) + r"(?:-rc\.[1-9]\d*)?", tag):
        raise ValueError("tag does not match runtime version")
    return tag[1:]


def candidate(destination, *, released=False, tag=None):
    version = tomllib.loads((SOURCE / "pyproject.toml").read_text())["project"][
        "version"
    ]
    if tag:
        version = checked_version(version, tag)
    with TemporaryDirectory() as path:
        stage = Path(path)
        lock = stage / ".aos/config/pr-skills.lock"
        lock.parent.mkdir(parents=True)
        lines = [f"tag v{version}"]
        if not released:
            lines.insert(0, "# Local rehearsal only. This is not a published release.")
        for source in sorted((SOURCE / "skills").glob("pr-*/**/*")):
            if source.is_symlink():
                raise ValueError("linked skill source")
            if not source.is_file() or source.suffix not in {".md", ".py", ".html"}:
                continue
            name = ".agents/" + source.relative_to(SOURCE).as_posix()
            data = source.read_bytes()
            if source.suffix == ".md":
                if b".aos/" in data:
                    raise ValueError(
                        "use {{AOS_CLI}} or {{AOS_DIR}} in distributed Markdown"
                    )
                data = data.replace(b"{{AOS_CLI}}", b".aos/aos").replace(
                    b"{{AOS_DIR}}", b".aos"
                )
                data = data.replace(b"{{AOS_SKILLS_VERSION}}", version.encode("ascii"))
            blob = sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False)
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(0o755 if source.stat().st_mode & 0o100 else 0o644)
            lines.append(f"file {blob.hexdigest()} {name}")
        lock.write_text("\n".join(lines) + "\n")
        return build(destination, stage)


def tagged(destination, tag):
    """Build from exactly the annotated tag, ignoring changes in the source tree."""

    def git(*args):
        return subprocess.check_output(["git", "-C", SOURCE, *args])

    ref = f"refs/tags/{tag}"
    if git("cat-file", "-t", ref).strip() != b"tag" or git(
        "rev-parse", ref + "^{commit}"
    ) != git("rev-parse", "HEAD"):
        raise ValueError("check out the annotated release tag first")
    with TemporaryDirectory() as tmp:
        source = Path(tmp)
        with tarfile.open(fileobj=BytesIO(git("archive", ref))) as archive:
            archive.extractall(source, filter="data")
        version = tomllib.loads((source / "pyproject.toml").read_text())["project"][
            "version"
        ]
        checked_version(version, tag)
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys;sys.path.insert(0,sys.argv[1]);from scripts.candidate import candidate;from pathlib import Path;print(candidate(Path(sys.argv[2]),released=True,tag=sys.argv[3]))",
                os.fspath(source),
                destination,
                tag,
            ],
            cwd=source,
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument(
        "--tag",
        help="Build an annotated release at HEAD. Omit only for a disposable rehearsal.",
    )
    args = parser.parse_args()
    if args.tag:
        tagged(args.destination.absolute(), args.tag)
    else:
        print(candidate(args.destination.absolute()))
