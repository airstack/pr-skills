"""Checkout-local entry point. No model calls or real upstream."""

import os
import runpy
import shutil
import signal
import subprocess
import sys

import pytest
from test_aos_skills_update import ENV, LOCK, SK, TOOL, git, run, write

SOURCE = TOOL.parents[1] / "tools/aos.py"
CLI = ".aos-pr-skills/aos"
SRC = "pr-protocol/tools/aos.py"


def invoke(root, *args):
    return subprocess.run([root / CLI, *args], cwd=root, input=b"hello", capture_output=True, timeout=10)


def test_inventory():
    reg = runpy.run_path(str(SOURCE))
    assert len(reg["COMMANDS"]) == 56
    assert len({entry[0] for entry in reg["COMMANDS"].values()}) == 56
    for key, (name, purpose) in reg["COMMANDS"].items():
        path = SOURCE.parents[2] / name if "/" in name else TOOL.parent / name
        assert purpose and path.is_file(), key
        if name not in reg["INTERPRETERS"]:
            assert path.read_bytes().startswith(b"#!") and os.access(path, os.X_OK), key
        assert not any(key.startswith(k + " ") for k in reg["COMMANDS"])


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "a path with spaces"
    (root / CLI).parent.mkdir(parents=True)
    shutil.copy2(SOURCE, root / CLI)
    return root


@pytest.mark.parametrize(
    "cmd,name,header",
    [
        ("tag", "aos-tag.sh", "#!/usr/bin/env bash"),
        ("board", "board.py", "#!/usr/bin/env python3"),
        ("events", "aos_events.py", ""),
        ("skills update", "aos-skills-update.py", "#!/usr/bin/env -S uv run --script"),
    ],
)
def test_forward(checkout, cmd, name, header, monkeypatch):
    root = checkout
    path = root / SK / "pr-protocol/scripts" / name
    path.parent.mkdir(parents=True)
    code = "import os,sys; print(os.getcwd()); print(repr(sys.argv[1:])); print(sys.stdin.read(),file=sys.stderr); sys.exit(int(sys.argv[1]))"
    if "bash" in header:
        code = f"""exec "{sys.executable}" -c '{code}' "$@" """
    if "uv run" in header:
        uv = root / "uv"
        uv.write_text(
            f'#!/bin/bash\n[[ $1 == run && $2 == --script ]] || exit 99\nshift 2\nexec "{sys.executable}" "$@"\n'
        )
        uv.chmod(0o755)
        monkeypatch.setenv("PATH", str(root) + os.pathsep + os.environ["PATH"])
    path.write_text(header + "\n" + code + "\n")
    if header:
        path.chmod(0o755)
    for rc in (0, 1, 2):
        args = [str(rc), "", "--help", "a b", "$(touch bad)", "*", "a\nb", "--"]
        r = invoke(root, *cmd.split(), *args)
        assert r.returncode == rc and r.stderr == b"hello\n", r
        assert r.stdout.decode() == f"{root.resolve()}\n{args!r}\n"
        assert not (root / "bad").exists()


def test_help_never_dispatches(checkout):
    path = checkout / SK / "pr-protocol/scripts/pr-merge-land.sh"
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/bash\ntouch bad\nkill -TERM $$\n")
    path.chmod(0o755)
    for args in ([], ["--help"], ["help", "merge"], ["help", "merge", "land"], ["merge", "land", "--help"]):
        r = invoke(checkout, *args)
        assert r.returncode == 0 and b"merge land" in r.stdout
    for args in (["merge"], ["merge", "../land"], ["board", "sweep"], ["no-such-command"]):
        assert invoke(checkout, *args).returncode == 2
    assert not (checkout / "bad").exists()
    assert invoke(checkout, "merge", "land", "7").returncode == -signal.SIGTERM


@pytest.fixture
def install(tmp_path, monkeypatch):
    for k in ("AOS_PR_SKILLS_ENV", "AOS_DIR", "AOS_SKILLS_LOCK", "AOS_SKILLS_UPSTREAM", "AOS_SKILLS_LOCAL_EDITS"):
        monkeypatch.delenv(k, raising=False)
    up = tmp_path / "origin"
    repo = tmp_path / "consumer"
    for d in (up, repo):
        d.mkdir()
        git(d, "init", "-q", "-b", "main")
    write(repo, ENV, f'AOS_SKILLS_UPSTREAM="{up}"\n')
    write(up, "pr-skills.json", '{"schema":1,"skills":"skills","migrations":"migrations"}')
    write(up, "migrations/README.md", "fixture")
    write(up, "skills/pr-protocol/SKILL.md", "# role")
    for name in ("aos-skills-update.py", "aos_env.py", "aos_tokens.py"):
        path = up / "skills/pr-protocol/scripts" / name
        path.parent.mkdir(exist_ok=True)
        shutil.copy2(TOOL.parent / name, path)
    for tag in ("v0.8.3", "v0.8.5"):
        if tag == "v0.8.5":
            path = up / "skills" / SRC
            path.parent.mkdir()
            shutil.copy2(SOURCE, path)
        git(up, "add", "-A")
        git(up, "commit", "-qm", tag)
        git(up, "tag", tag)
    return repo


@pytest.mark.parametrize("strict", ["yes", "no"])
def test_upgrade_repair(install, strict, monkeypatch):
    repo = install
    monkeypatch.setenv("AOS_SKILLS_LOCAL_EDITS", strict)
    assert run(repo, "merge", "v0.8.3").returncode == 0
    assert not (repo / CLI).exists()
    assert CLI in run(repo, "preview", "v0.8.5").stdout and not (repo / CLI).exists()
    r = run(repo, "merge", "v0.8.5")
    assert r.returncode == 0, r
    path = repo / CLI
    assert path.read_bytes() == SOURCE.read_bytes()
    lk = repo / LOCK
    assert f" {CLI}\n" in lk.read_text()
    path.unlink()
    lk.write_text("".join(line for line in lk.read_text().splitlines(True) if not line.endswith(" " + CLI + "\n")))
    for mode in ("absent", "mode", "deleted"):
        if mode == "mode":
            path.chmod(0o644)
        if mode == "deleted":
            path.unlink()
        r = run(repo, "check")
        assert r.returncode == 1 and "run v0.8.5" in r.stdout, r
        assert run(repo, "merge", "v0.8.5").returncode == 0
        assert run(repo, "check").returncode == 0
    path.write_text("# local edit")
    assert run(repo, "check").returncode == int(strict == "no")
    assert run(repo, "merge", "v0.8.5").returncode == 0 and path.read_text() == "# local edit"
    path.chmod(0o644)
    for args in (("check",), ("preview", "v0.8.5"), ("merge", "v0.8.5")):
        failure = run(repo, *args)
        assert failure.returncode == 1 and "move aside" in failure.stdout, failure
        assert path.read_text() == "# local edit" and not os.access(path, os.X_OK)
    path.rename(repo / "saved-local-edit")
    assert run(repo, "merge", "v0.8.5").returncode == 0
    assert path.read_bytes() == SOURCE.read_bytes() and os.access(path, os.X_OK)


def test_fresh_and_linked(install):
    repo = install
    assert run(repo, "merge", "v0.8.5").returncode == 0
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "install")
    other = repo.parent / "other tree"
    git(repo, "worktree", "add", "--detach", str(other))
    clone = repo.parent / "clone"
    git(repo, "clone", "-q", str(repo), str(clone))
    for d in (repo, other, clone):
        assert invoke(d, "help", "protocol").returncode == 0
        assert run(d, "check").returncode == 0
    target = other / SK / "pr-protocol/scripts/board.py"
    target.write_text("#!/bin/bash\necho linked")
    target.chmod(0o755)
    assert invoke(other, "board", "show").stdout == b"linked\n"
    assert invoke(repo, "board", "show").returncode == 2


@pytest.mark.parametrize("case", ["ignored", "collision", "symlink", "parent"])
def test_refuse_before_copy(install, case):
    repo = install
    path = repo / CLI
    if case == "ignored":
        write(repo, ".gitignore", CLI + "\n")
    if case == "collision":
        path.write_text("mine")
    if case == "symlink":
        path.symlink_to(repo / "elsewhere")
    if case == "parent":
        path.parent.rename(repo / "elsewhere")
        path.parent.symlink_to(repo / "elsewhere")
    r = run(repo, "merge", "v0.8.5")
    assert r.returncode == 2 and "launcher|" in r.stdout, r
    assert not (repo / SK).exists() and not (repo / LOCK).exists()
    if case == "collision":
        assert path.read_text() == "mine"


def test_skill_commands_use_installed_launcher():
    commands = runpy.run_path(str(SOURCE))["COMMANDS"]
    for skill in SOURCE.parents[2].glob("pr-*/SKILL.md"):
        doc = skill.read_text().split("\n---\n", 1)[-1]
        before, marker, body = doc.partition("From the checkout root, `aos` means `.aos-pr-skills/aos`.")
        assert marker and "`aos " not in before, skill
        for target, _ in commands.values():
            assert f"`{target.split('/')[-1]} " not in body, skill


def test_installed_recovery_and_paging_use_checkout_launcher(checkout, monkeypatch):
    import shlex

    scripts = checkout / SK / "pr-protocol/scripts"
    shutil.copytree(TOOL.parent, scripts)
    monkeypatch.syspath_prepend(str(scripts))
    monkeypatch.chdir(checkout)
    hook = runpy.run_path(str(scripts / "aos_hook.py"))
    cmd = hook["read_cmd"](hook["Ctx"](scripts))
    assert shlex.split(cmd) == [str(checkout / CLI), "protocol"]
    inbox = hook["checkout_cmd"]
    assert shlex.split(inbox(hook["Ctx"](scripts), "message", "aos-message.py")) == [str(checkout / CLI), "message"]
    (checkout / CLI).chmod(0o644)
    assert shlex.split(inbox(hook["Ctx"](scripts), "message", "aos-message.py")) == [str(scripts / "aos-message.py")]
    (checkout / CLI).chmod(0o755)
    loader = runpy.run_path(str(scripts / "aos-read-protocol.py"))
    args = ["pr-owner", "--page", "1", "--seat", "a b"]
    assert shlex.split(loader["next_command"](args, 2)) == [CLI, "protocol", "pr-owner", "--seat", "a b", "--page", "2"]


def test_documented_commands_resolve():
    import re

    registry = runpy.run_path(str(SOURCE))["COMMANDS"]
    commands = [*registry, "help"]
    targets = {name.split("/")[-1] for name, _ in registry.values()} - {"aos-skills-update.py"}
    for doc in SOURCE.parents[2].glob("pr-*/**/*.md"):
        if "templates" in doc.parts or "tests" in doc.parts:
            continue
        for number, line in enumerate(doc.read_text().splitlines(), 1):
            assert not any("`" + name + " " in line for name in targets), (doc, number, line)
            for call in re.split(r"(?:\.aos-pr-skills/aos|<aos>|`aos) ", line)[1:]:
                assert any(call == k or call.startswith((k + " ", k + "`")) for k in commands), (doc, number, call)
