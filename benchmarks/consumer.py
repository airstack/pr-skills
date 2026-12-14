"""Prepare a disposable benchmark consumer from a trusted local pr-skills commit."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def consumer(commit):
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("expected a pinned commit")
    with tempfile.TemporaryDirectory(prefix="pr-bench-") as folder:
        base = Path(folder)
        upstream = base / "upstream"
        repo = base / "consumer"
        home = base / "home"
        home.mkdir()
        env = dict(
            HOME=str(home),
            PATH="/usr/bin:/bin",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="file",
            AOS_DIR=str(base / "state"),
            AOS_SKILLS_UPSTREAM=upstream.as_uri(),
            PYTHONDONTWRITEBYTECODE="1",
        )

        def git(cwd, *args):
            return subprocess.check_output(["git", *args], cwd=cwd, env=env, text=True, stderr=subprocess.PIPE).strip()

        # The temporary tag and its source repository never enter the harness checkout.
        git(base, "init", "-q", "-b", "main", upstream)
        git(upstream, "fetch", "--no-tags", ROOT, commit)
        git(upstream, "checkout", "-q", "-B", "main", commit)
        manifest = upstream / "pr-skills.json"
        tag = "v0.6.0" if manifest.exists() else "v0.5.1"
        git(upstream, "tag", tag, commit)
        relative = json.loads(manifest.read_text())["skills"] if manifest.exists() else ".agents/skills"
        skills = upstream / relative
        if not skills.resolve().is_relative_to(upstream) or not skills.is_dir():
            raise ValueError("invalid distribution")
        protocol = skills / "pr-protocol"
        git(base, "init", "-q", "-b", "main", repo)
        (repo / "AGENTS.md").write_text("Use the installed pr-* skills for pull request work.\n")
        policy = repo / ".aos-pr-skills/policy"
        # Use the runner's pinned policy on both sides of a comparison.
        distribution = ROOT / json.loads((ROOT / "pr-skills.json").read_text())["skills"]
        shutil.copytree(distribution / "pr-protocol/references/templates", policy)
        subprocess.run(
            [sys.executable, protocol / "scripts/aos-skills-update.py", "run", tag],
            env=env,
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        installed = repo / ".agents/skills"
        lock = repo / ".aos-pr-skills/config/pr-skills.lock"
        if f"commit {commit}" not in lock.read_text().splitlines():
            raise ValueError("unexpected installed commit")
        inventory = {p.name for p in skills.glob("pr-*") if (p / "SKILL.md").is_file()}
        if not inventory or {p.name for p in installed.iterdir()} != inventory:
            raise ValueError("unexpected installed inventory")
        # The real cache and temporary upstream stay outside the exposed repository.
        lock.write_text(lock.read_text().replace(upstream.as_uri(), "https://example.invalid/skills"))
        (repo / ".claude").mkdir()
        (repo / ".claude/skills").symlink_to("../.agents/skills")
        git(repo, "add", ".")
        git(
            repo,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Synthetic consumer",
        )
        yield repo
