"""Read an oversized PR from immutable local Git objects."""

import os
import re
import subprocess

from aos.observe import trace

from .transport import ForgeError


def pinned_diff(root, pr):
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-replace-objects", *args],
            cwd=root,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
            stderr=subprocess.DEVNULL,
            timeout=30,
        )

    with trace.span("review.local_diff", pr=pr.number, reason="too_large"):
        try:
            if not all(
                re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid)
                for oid in (pr.base, pr.head)
            ):
                raise ForgeError("Oversized diff requires full base and head SHAs.")
            if git("rev-parse", "--is-shallow-repository").strip() != b"false":
                raise ForgeError(
                    "Oversized diff requires full history. Use a full clone and retry."
                )
            # Resolve only exact commit IDs, even in a different object format.
            if git(
                "rev-parse", f"{pr.base}^{{commit}}", f"{pr.head}^{{commit}}"
            ).splitlines() != [pr.base.encode(), pr.head.encode()]:
                raise ForgeError(
                    "Oversized diff requires the exact base and head commits."
                )
            bases = git("merge-base", "--all", pr.base, pr.head).splitlines()
            if len(bases) != 1:
                raise ForgeError(
                    "Oversized diff has no unique merge base. Inspect the PR history."
                )
            return git(
                "diff",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--ignore-submodules=none",
                "--binary",
                "--find-renames",
                bases[0].decode("ascii"),
                pr.head,
                "--",
            ).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ForgeError(
                "Oversized diff contains non-UTF-8 text. Inspect the pinned changes locally."
            ) from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise ForgeError(
                f"GitHub diff too large. Could not read the full local diff for PR #{pr.number}. "
                f"Fetch base {pr.base} and head {pr.head} with full history, then retry."
            ) from exc
