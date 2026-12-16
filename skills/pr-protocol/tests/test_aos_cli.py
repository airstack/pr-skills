"""Checkout-local entry point. No model calls or real upstream."""

import os
import re
import shlex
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
        assert b"AOS_CLI_SHADOW" not in r.stdout
    for args in (["merge"], ["merge", "../land"], ["board", "sweep"], ["no-such-command"]):
        assert invoke(checkout, *args).returncode == 2
    assert not (checkout / "bad").exists()
    assert invoke(checkout, "merge", "land", "7").returncode == -signal.SIGTERM


@pytest.fixture
def install(tmp_path, monkeypatch):
    return make_install(tmp_path, monkeypatch)


def make_install(tmp_path, monkeypatch, released=None):
    for k in ("AOS_PR_SKILLS_ENV", "AOS_DIR", "AOS_SKILLS_LOCK", "AOS_SKILLS_UPSTREAM", "AOS_SKILLS_LOCAL_EDITS"):
        monkeypatch.delenv(k, raising=False)
    up = tmp_path / "origin"
    repo = tmp_path / "consumer path"
    for d in (up, repo):
        d.mkdir()
        git(d, "init", "-q", "-b", "main")
    write(repo, ENV, f'AOS_SKILLS_UPSTREAM="{up}"\n')
    write(up, "pr-skills.json", '{"schema":1,"skills":"skills","migrations":"migrations"}')
    write(up, "migrations/README.md", "fixture")
    write(up, "skills/pr-protocol/SKILL.md", "# role")
    from test_aos_skills_update_flow import SHIPPED

    for tag in (released or "v0.8.3", "v0.8.5"):
        for name in SHIPPED:
            path = up / "skills/pr-protocol/scripts" / name
            path.parent.mkdir(exist_ok=True)
            shutil.copy2(TOOL.parent / name, path)
            if tag == released:
                path.write_bytes(subprocess.check_output(
                    ["git", "show", f"{tag}:skills/pr-protocol/scripts/{name}"], cwd=TOOL.parent))
        if tag == "v0.8.5":
            path = up / "skills" / SRC
            path.parent.mkdir()
            shutil.copy2(SOURCE, path)
            if released:
                for doc in ("MIGRATION.md", "CHANGELOG.md"):
                    shutil.copy2(SOURCE.parents[3] / doc, up / doc)
        git(up, "add", "-A")
        git(up, "commit", "-qm", tag)
        git(up, "tag", tag)
    return repo


@pytest.mark.parametrize("old", ["v0.8.3", "v0.8.4"])
def test_installed_release_updater_recovery(tmp_path, monkeypatch, old):
    from test_aos_skills_update_flow import tool

    if subprocess.run(["git", "cat-file", "-e", f"refs/tags/{old}:skills/pr-protocol/scripts/{TOOL.name}"],
                      cwd=TOOL.parent, capture_output=True).returncode:
        pytest.skip(f"{old} not available in this clone")
    repo = make_install(tmp_path, monkeypatch, old)
    assert run(repo, "merge", old).returncode == 0
    updater = repo / SK / "pr-protocol/scripts/aos-skills-update.py"
    assert updater.read_bytes() != TOOL.read_bytes()
    first = tool(repo, "run", "v0.8.5", script=updater)
    assert first.returncode == 1 and "LAUNCHER|missing-or-invalid|fix=" in first.stdout, first
    assert "run v0.8.5` again" in first.stdout
    assert updater.read_bytes() == TOOL.read_bytes() and not (repo / CLI).exists()
    retry = tool(repo, "run", "v0.8.5", script=updater)
    assert retry.returncode == 0, retry
    assert os.access(repo / CLI, os.X_OK) and f" {CLI}\n" in (repo / LOCK).read_text()
    assert tool(repo, "check", script=updater).returncode == 0


def test_reviewer_brief_in_detached_preinstall_tree(install):
    assert run(install, "merge", "v0.8.3").returncode == 0
    write(install, "a.ts", "original PR head\n" * 10)
    write(install, "b.ts", "review this version\n")
    git(install, "add", "-A")
    git(install, "commit", "-qm", "pre-launcher PR head")
    tree = install.parent / "detached reviewer"
    git(install, "worktree", "add", "--detach", str(tree))
    assert run(install, "merge", "v0.8.5").returncode == 0
    loader = install / SK / "pr-protocol/scripts/aos-read-protocol.py"
    loader.write_text("#!/bin/sh\npwd -P\nprintf '%s\\n' \"$@\"\n")
    loader.chmod(0o755)
    prompt = (SOURCE.parents[2] / "pr-owner/review-subagent-prompt.md").read_text()
    assert "value after `AOS|launcher=`, including any quotes" in prompt
    command = re.search(r"Run (<aos> protocol pr-reviewer .+?)\.", prompt)[1]
    command = command.replace("<aos>", shlex.quote(str(install / CLI))).replace("[SEAT]", "reader")
    out = subprocess.check_output(["bash", "-c", command], cwd=tree, text=True)
    assert out.splitlines() == [str(tree.resolve()), "pr-reviewer", "--launched-by", "pr-owner", "--seat", "reader"]
    # Run a real printed nudge against the old files, even if the primary has moved on.
    write(install, "b.ts", "new version\n")
    for name in ("aos_models.py", "aos_runtime.py"):
        shutil.copy2(TOOL.parent / name, loader.parent / name)
    shutil.copy2(SOURCE.parent / "read-files.py", install / SK / "pr-protocol/tools/read-files.py")
    nudge = subprocess.check_output([
        sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import aos_models; "
        "print(aos_models.nudges(None)['read-batch']['text'])", str(loader.parent)
    ], cwd=tree, text=True)
    command = nudge.split("`")[1]
    assert shlex.split(command)[0] == str(install / CLI)
    out = subprocess.check_output(["bash", "-c", command], cwd=tree, text=True)
    assert "review this version" in out and "new version" not in out
    assert not (tree / CLI).exists() and not git(tree, "status", "--porcelain")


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


@pytest.mark.parametrize("layout", ["separate", "bare"])
def test_loader_supplies_copyable_launcher_in_linked_tree(tmp_path, monkeypatch, layout):
    for name in ("AOS_PR_SKILLS_ENV", "AOS_SKILLS_DIR", "AOS_AGENT", "AOS_EXECUTION", "AOS_SKILL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AOS_DIR", str(tmp_path / "state"))
    primary = tmp_path / "team's main checkout"
    common = tmp_path / "git files"
    linked = tmp_path / "reader's detached tree"
    opts = ["--separate-git-dir", str(common)] if layout == "separate" else []
    git(tmp_path, "init", "-q", "-b", "main", *opts, str(primary))
    git(primary, "commit", "--allow-empty", "-qm", "pre-install PR")
    if layout == "separate":
        (common / "pr-skills-primary").write_text(f"{primary}\n")
        git(primary, "worktree", "add", "--detach", str(linked))
        expected = primary
    else:
        git(tmp_path, "clone", "--bare", str(primary), str(common))
        git(common, "worktree", "add", "--detach", str(linked))
        expected = linked
        # The shared state parent can contain an unrelated installation.
        write(tmp_path, CLI, "#!/bin/sh\nexit 99\n")
        (tmp_path / CLI).chmod(0o755)
    for root in {linked, expected}:
        shutil.copytree(SOURCE.parents[1], root / SK / "pr-protocol",
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (expected / CLI).parent.mkdir()
    shutil.copy2(SOURCE, expected / CLI)
    write(primary, "probe", "primary file")
    write(linked, "probe", "review head file")
    # The linked script also works as the fallback without a linked launcher.
    direct = linked / SK / "pr-protocol/scripts/aos-read-protocol.py"
    for prefix in ([expected / CLI, "protocol"], [direct]):
        output = subprocess.check_output(
            [*prefix, "pr-reviewer", "--launched-by", "pr-owner", "--preview", "--max-chars", "100000"],
            cwd=linked, text=True, timeout=15)
        hint, = [line.removeprefix("AOS|launcher=") for line in output.splitlines() if line.startswith("AOS|launcher=")]
        assert shlex.split(hint) == [str(expected.resolve() / CLI)]
        assert "READ|done|" in output and "AOS|launcher=" in output.split("# Runbook:")[-1]
        read = subprocess.check_output(["bash", "-c", hint + " read-files probe"], cwd=linked, text=True)
        assert "review head file" in read and "primary file" not in read
    hook = runpy.run_path(str(direct.parent / "aos_hook.py"))
    recover = hook["read_cmd"](hook["Ctx"](direct.parent))
    assert shlex.split(recover) == [str(expected.resolve() / CLI), "protocol"]
    if layout == "separate":
        assert not (linked / CLI).exists()


def test_help_and_repair_name_launchers_own_files(checkout, tmp_path):
    scripts = checkout / SK / "pr-protocol/scripts"
    help_text = subprocess.check_output([checkout / CLI, "help", "review"], cwd=tmp_path, text=True)
    assert f"See {scripts / 'aos_review.py'} for usage." in help_text
    error = subprocess.run([checkout / CLI, "review", "plan"], cwd=tmp_path, text=True, capture_output=True)
    assert error.returncode == 2 and f"cannot launch {scripts / 'aos_review.py'}." in error.stderr
    assert shlex.split(error.stderr.split("Check the installation with ")[1]) == [
        str(scripts / "aos-skills-update.py"), "check"]


def test_skill_commands_use_installed_launcher():
    commands = runpy.run_path(str(SOURCE))["COMMANDS"]
    for skill in SOURCE.parents[2].glob("pr-*/SKILL.md"):
        doc = skill.read_text().split("\n---\n", 1)[-1]
        before, marker, body = doc.partition("Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`.")
        assert marker and "`aos " not in before, skill
        for target, _ in commands.values():
            assert f"`{target.split('/')[-1]} " not in body, skill


def test_installed_recovery_and_paging_use_checkout_launcher(checkout, monkeypatch):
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
    (checkout / CLI).chmod(0o644)
    monkeypatch.setattr(sys, "argv", [str(scripts / "aos-read-protocol.py")])
    assert shlex.split(loader["next_command"](args, 2))[0] == sys.argv[0]


def test_documented_commands_resolve():
    """Check each static command against both the route registry and the worker's verbs."""
    skills = SOURCE.parents[2]
    registry = runpy.run_path(str(SOURCE))["COMMANDS"]
    shadow = runpy.run_path(str(TOOL.parent / "aos_shadow.py"))
    verbs = {key: value.split() for key, value in shadow["OPS"].items()}
    verbs.update({"report": ["generate", "plan"], "session cost-whatif": ["effort", "price"],
                  "board landing": shadow["LANDING"], "board main-red": ["set", "clear", "show"],
                  "board merge-turn": "take wait release show leave yield beat".split()})
    # The parser may be in a shared module instead of the entry point.
    parsers = {"fleet": "aos_mail_cli.py", "message": "aos_mail_cli.py", "seats": "aos_binding.py",
               "board landing": "board_landing.py", "board main-red": "board_turn.py", "board merge-turn": "board_turn.py"}
    sources = {}
    for key in verbs:
        name = parsers[key] if key in parsers else registry[key][0]
        sources[key] = (skills / name if "/" in name else TOOL.parent / name).read_text()

    targets = {name.split("/")[-1] for name, _ in registry.values()} - {"aos-skills-update.py"}
    prefix = re.compile(r"(?:`?\.aos-pr-skills/aos|<aos>|`aos|\{launcher\}|\{aos_env.launcher\(\)\}) ")
    hints = set()
    for doc in skills.glob("pr-*/**/*"):
        if doc.suffix not in (".md", ".py", ".sh") or "templates" in doc.parts or "tests" in doc.parts:
            continue
        for number, line in enumerate(doc.read_text().splitlines(), 1):
            if doc.suffix == ".md":
                assert not any("`" + name + " " in line for name in targets), (doc, number, line)
            for call in prefix.split(line)[1:]:
                if call.startswith(("with the skills and lock.", ".aos-pr-skills/config/")):
                    continue  # File descriptions in updater help and the test runner's input list.
                where = (doc, number, call)
                words = re.split('[`"]', call)[0].split()
                route = next((k for k in [*registry, "help"] if words[:len(k.split())] == k.split()), None)
                assert route, where
                if doc.suffix != ".md":
                    hints.add(doc.name)
                rest = words[len(route.split()):]
                if route == "protocol" and rest and not rest[0].startswith(("<", "-")):
                    assert (skills / rest[0] / "SKILL.md").is_file(), where
                while route in verbs and rest and not rest[0].startswith(("<", "-")):
                    verb = rest.pop(0)
                    assert verb in verbs[route] and f'"{verb}"' in sources[route], where
                    route += " " + verb
    assert {"aos_binding.py", "aos_models.py", "aos-read-protocol.py", "aos-claim-issue.py", "aos.py"} <= hints
