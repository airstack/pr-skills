"""Replay a merge using temporary Git objects and compare the author's hand edits."""

import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

OID = re.compile(rb"[0-9a-f]{40}")
MAX_DIFF = 16 * 1024 * 1024
FLAGS = (
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--no-renames",
    "--ignore-submodules=none",
    "--no-relative",
)


def _oid(raw):
    if not OID.fullmatch(raw):
        raise ValueError("Expected one locally available SHA-1 object.")
    return raw.decode()


def _paths(raw):
    names = {path.decode() for path in raw if path}
    if len(names) > 256 or any("\n" in name or "\r" in name for name in names):
        raise ValueError(
            "Inspect the paths manually. Replay supports up to 256 single-line names."
        )
    return names


def _hunks(diff):
    """Compare only changed lines in real hunks. Non-text changes need a reader."""
    hunk = False
    edits = []
    for line in diff.split(b"\n"):
        if line.startswith(b"@@ "):
            hunk = True
        elif hunk and line.startswith((b"+", b"-", b"\\")):
            edits.append(line)
        elif not hunk and line.startswith(
            (
                b"new file",
                b"deleted file",
                b"old mode",
                b"new mode",
                b"Binary files",
                b"GIT binary patch",
            )
        ):
            return None
    return edits if edits or not diff else None


class Replay:
    def __init__(self, repo, scratch):
        self.repo = repo
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0"
        )
        self.repo = Path(
            os.fsdecode(self.git("rev-parse", "--show-toplevel").rstrip(b"\n"))
        )
        objects = os.fsdecode(
            self.git(
                "rev-parse", "--path-format=absolute", "--git-path", "objects"
            ).rstrip(b"\n")
        )
        if os.pathsep in objects or self.git(
            "config",
            "--get-regexp",
            r"^merge\..*\.driver$",
            allow_one=True,
        ):
            raise ValueError(
                "Replay requires local objects and built-in Git merge drivers."
            )
        if (
            self.git(
                "config", "--bool", "--get", "merge.renormalize", allow_one=True
            ).strip()
            == b"true"
        ):
            raise ValueError("Replay does not support custom merge normalization.")
        self.env.update(
            GIT_OBJECT_DIRECTORY=scratch, GIT_ALTERNATE_OBJECT_DIRECTORIES=objects
        )

    def git(self, *args, allow_one=False):
        proc = subprocess.run(
            [
                "git",
                "-C",
                self.repo,
                "--no-replace-objects",
                "--literal-pathspecs",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                *args,
            ],
            check=False,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        if proc.returncode != 0 and not (allow_one and proc.returncode == 1):
            raise ValueError(
                "Git replay failed. Check local refs, ancestry and Git 2.38 or newer."
            )
        return proc.stdout

    def resolve(self, ref):
        if not ref.strip() or "\x00" in ref:
            raise ValueError("A nonempty Git reference is required.")
        return _oid(
            self.git(
                "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"
            ).strip()
        )

    def compare(self, head, base, merged):
        head, base = self.resolve(head), self.resolve(base)
        result = {"head": head, "base": base}
        parent = base
        if merged:
            merged = self.resolve(merged)
            result["merged"] = merged
            parents = self.git("rev-list", "--parents", "-n", "1", merged).split()[1:]
            if len(parents) != 2 or _oid(parents[0]) != head:
                return {
                    **result,
                    "result": "STOP",
                    "reason": "expected_two_parents_with_signed_first",
                }
            parent = _oid(parents[1])
            if (
                self.git("merge-base", parent, base, allow_one=True).strip()
                != parents[1]
            ):
                return {
                    **result,
                    "result": "STOP",
                    "reason": "second_parent_outside_base",
                }
        fork = _oid(self.git("merge-base", head, parent).strip())
        tree, *fields = self.git(
            "merge-tree",
            "--write-tree",
            "-z",
            "--name-only",
            head,
            parent,
            allow_one=True,
        ).split(b"\0")
        if b"" not in fields:
            raise ValueError("Incomplete merge-tree response.")
        tree = _oid(tree)
        conflicts = _paths(fields[: fields.index(b"")])
        result.update(merge_base=fork, conflicts=sorted(conflicts))
        if not merged:
            return {**result, "result": "AUTHOR" if conflicts else "NONE"}
        raw = self.git("diff", *FLAGS, "-z", "--name-only", tree, merged, "--")
        paths = _paths(raw.split(b"\0"))
        extra = paths - conflicts
        same = []
        read = []
        self.report = bytearray()
        for path in sorted(paths | conflicts):
            reviewed = self.git("diff", *FLAGS, fork, head, "--", path)
            resolved = self.git("diff", *FLAGS, parent, merged, "--", path)
            edits = _hunks(reviewed)
            if path in paths and edits is not None and edits == _hunks(resolved):
                same.append(path)
                continue
            read.append(path)
            self.report.extend(f"### {path}\n\n## reviewed {fork}..{head}\n".encode())
            self.report.extend(reviewed)
            self.report.extend(f"\n## resolved {parent}..{merged}\n".encode())
            self.report.extend(resolved)
            if len(self.report) > MAX_DIFF:
                raise ValueError("Review diff exceeds 16 MiB.")
        return {
            **result,
            "result": "READ" if read else "CLEAN",
            "same": same,
            "read": read,
            "extra": sorted(extra),
        }


def inspect(
    repo: Path,
    head: str,
    base: str,
    merged: str | None = None,
    output: Path | None = None,
) -> dict:
    with TemporaryDirectory() as scratch:
        replay = Replay(repo, scratch)
        result = replay.compare(head, base, merged)
        if output is not None and result["result"] == "READ":
            fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(replay.report)
            result["file"] = str(output)
        return result
