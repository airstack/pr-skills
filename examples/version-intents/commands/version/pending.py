"""Inspect file names at the merged commit without running the checked-out project."""

import subprocess

from aos.sdk import command, option


@command(write=False)
@option("--commit", required=True)
def command(ctx, commit):
    """List pending Markdown intents at a locally available merge SHA.

    Example
      aos release version pending --commit <merge-sha>
    """
    if len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit):
        return ctx.refuse("version.invalid_commit")
    result = subprocess.run(
        ["git", "ls-tree", "--name-only", "-rz", commit, "--", ".changeset/"],
        capture_output=True,
        timeout=5,
        check=False,
    )
    if result.returncode:
        ctx.note("Fetch the target branch and retry with the same merge SHA.")
        return ctx.refuse("version.commit_unavailable")
    names = sorted(
        name.decode(errors="backslashreplace")
        for name in result.stdout.split(b"\0")
        if name.endswith(b".md") and name != b".changeset/README.md"
    )
    if names:
        ctx.note(
            "Include the pending intents in the next release PR. Confirm the target before bumping."
        )
    return {"pending": names, "commit": commit}
