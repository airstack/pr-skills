# ruff: noqa: F811 — the `env` fixture comes from test_aos_seats, and tests take it by name
"""The seat hook after #150, #140 and #149: the adapter split, the compaction guard, one session per thread, and
which copy of the hook runs. The fixtures come from test_aos_seats.py."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_aos_seats import HOOK, SCRIPTS, compact, env, hook, notice, record, seat, sent, set_compaction, turn, write_lines  # noqa: F401

sys.path.insert(0, str(SCRIPTS))
import aos_hook  # noqa: E402
import aos_models  # noqa: E402
import aos_seatrec  # noqa: E402

LINUX = sys.platform.startswith("linux")
needs_proc = pytest.mark.skipif(not LINUX, reason="the process reader is Linux-only until #153")


def ago(minutes: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def edit(env: dict, session: str = "s1", **fields) -> None:
    p = env["seats"] / f"{session}.json"
    rec = json.loads(p.read_text())
    for k, v in fields.items():
        if v is None:
            rec.pop(k, None)
        else:
            rec[k] = v
    p.write_text(json.dumps(rec))


def other_record(env: dict, session: str = "s9", **fields) -> Path:
    """Another session's record in the same thread ("kid")."""
    p = env["seats"] / f"{session}.json"
    p.write_text(json.dumps({"session": session, "thread": "kid", "role": "pr-director", "updated": ago(1), **fields}))
    return p


def my_start() -> int:
    return aos_seatrec._proc_stat(os.getpid())[2]


def dead_pid() -> tuple[int, int]:
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"])
    start = aos_seatrec._proc_stat(p.pid)[2]
    p.wait()
    return p.pid, start


# --- the module split (#150) ---------------------------------------------


def test_the_record_module_keeps_the_max_factor_in_step():
    assert aos_seatrec.MAX_FACTOR == aos_models.COMPACT_MAX_FACTOR


def test_aos_seats_keeps_the_record_names():
    import aos_seats

    for name in ("load", "save", "locked", "prune", "record_path", "context_size", "MAX_FACTOR", "VERSION"):
        assert getattr(aos_seats, name) is getattr(aos_seatrec, name)


def test_the_harness_flag_is_optional_and_session_compact_still_works(env, tmp_path):
    def run_all(seats: Path, flag: list[str]) -> list[tuple[int, str, str]]:
        t = write_lines(env["projects"] / "h.jsonl", [turn("a", 1200)])
        base = {"session_id": "h1", "transcript_path": str(t), "cwd": str(env["repo"])}
        steps = [("skill", {**base, "tool_input": {"skill": "pr-coordinator"}}),
                 ("expansion", {**base, "expansion_type": "slash_command", "command_name": "pr-coordinator"}),
                 ("stop", base), ("pre-compact", {**base, "trigger": "auto"}), ("post-compact", base),
                 ("session-compact", base), ("tool-batch", {**base, "tool_calls": []}), ("tool", base)]  # fmt: skip
        out = []
        for event, payload in steps:
            e = {**os.environ, "AOS_SEATS_DIR": str(seats)}
            r = subprocess.run([sys.executable, str(HOOK), *flag, event], input=json.dumps(payload),
                               capture_output=True, text=True, env=e, timeout=30)  # fmt: skip
            out.append((r.returncode, r.stdout, r.stderr))
        return out

    plain = run_all(tmp_path / "a", [])
    flagged = run_all(tmp_path / "b", ["--harness", "claude"])
    assert plain == flagged
    assert "compact point" in plain[2][1] and "You were compacted" in plain[4][1] and "You were compacted" in plain[5][1]


def test_an_unknown_harness_or_event_is_a_usage_error(env):
    r = subprocess.run([sys.executable, str(HOOK), "--harness", "nonesuch", "stop"], input="{}", capture_output=True,
                       text=True)  # fmt: skip
    assert r.returncode == 2 and "no adapter for harness nonesuch" in r.stderr
    assert hook("nonesuch", {}).returncode == 2


GUARD = """
import json, runpy, sys, types
used = []
class Trap(types.ModuleType):
    def __getattr__(self, name):
        used.append(self.__name__ + "." + name)
        raise RuntimeError("used " + name)
for name in sys.argv[2].split(","):
    if name:
        sys.modules[name] = Trap(name)
sys.argv = [sys.argv[1], sys.argv[3]]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit:
    pass
print("USED=" + json.dumps(used) + " LOADED=" + json.dumps(sorted(m for m in ("aos_models", "aos_seats") if m in sys.modules and not isinstance(sys.modules[m], Trap))))
"""


def guarded(event: str, payload: dict, traps: str) -> tuple[list[str], list[str]]:
    r = subprocess.run([sys.executable, "-c", GUARD, str(HOOK), traps, event], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=30)  # fmt: skip
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("USED="))
    used, loaded = line[5:].split(" LOADED=")
    return json.loads(used), json.loads(loaded)


def test_tool_batch_loads_no_policy_module_and_starts_no_process(env):
    base = seat(env, 10)
    used, loaded = guarded("tool-batch", {**base, "tool_calls": [{"tool_name": "Read", "tool_input": {}}]},
                           "aos_models,subprocess")  # fmt: skip
    assert used == [] and loaded == []
    used, loaded = guarded("tool-batch", {**base, "tool_calls": []}, "")
    assert loaded == []  # not even imported


@pytest.mark.parametrize("event,extra", [("skill", {"tool_input": {"skill": "pr-coordinator"}}), ("stop", {}),
                                         ("pre-compact", {"trigger": "manual"}), ("post-compact", {}),
                                         ("expansion", {"command_name": "pr-coordinator"}), ("tool", {})])  # fmt: skip
def test_no_event_starts_a_process(env, event, extra):
    base = seat(env, 1200)  # past the compact point: the stop gives a notice, and sends nothing
    used, _ = guarded(event, {**base, **extra}, "subprocess")
    assert used == []


def test_only_the_stop_that_queues_compact_starts_a_process(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600)
    used, _ = guarded("stop", base, "subprocess")
    assert used and all(u.startswith("subprocess.") for u in used)


# --- the compaction guard (#150) -----------------------------------------


def test_while_the_hooks_compact_waits_the_notice_asks_for_no_second_one(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600)
    edit(env, autoQueued=1600, autoQueuedAt=ago(3))
    text = notice(hook("stop", base))
    assert "The hook's `/compact` is still queued" in text and "Do not send another" in text
    assert "Compact now" not in text and sent(env) == []


def test_after_15_minutes_the_hook_queues_again(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600)
    edit(env, autoQueued=1600, autoQueuedAt=ago(16))
    assert "queued `/compact`" in notice(hook("stop", base))
    assert len(sent(env)) == 1 and record(env)["autoQueuedAt"] > ago(1)


def compacted(env: dict, ctx: int, minutes: float) -> dict:
    set_compaction(env, {"*": {"compactAt": "150k"}})
    base = seat(env, ctx)
    write_lines(Path(base["transcript_path"]), [compact(ctx)], mode="a")
    assert hook("post-compact", base).returncode == 0
    assert record(env)["lastCompactAt"] >= ago(1)
    edit(env, lastCompactAt=ago(minutes))
    return base


def test_a_manual_compact_soon_after_the_last_one_is_dropped(env):
    base = compacted(env, 12_000, 3)
    r = hook("pre-compact", {**base, "trigger": "manual", "custom_instructions": ""})
    assert r.returncode == 2 and r.stdout == ""
    assert r.stderr.strip() == ("aos-seat-hook: /compact dropped: this session compacted 3 min ago, and its context "
                                "(12k) is below the compact point for pr-coordinator (150k).")


@pytest.mark.parametrize("trigger,minutes,ctx", [("auto", 3, 12_000), ("manual", 11, 12_000), ("manual", 3, 160_000)])
def test_the_guard_lets_other_compactions_run(env, trigger, minutes, ctx):
    base = compacted(env, ctx, minutes)
    r = hook("pre-compact", {**base, "trigger": trigger})
    assert r.returncode == 0 and "Keep in the summary" in r.stdout


def test_the_guard_can_be_turned_off(env):
    base = compacted(env, 12_000, 3)
    r = hook("pre-compact", {**base, "trigger": "manual"}, AOS_COMPACT_GUARD="off")
    assert r.returncode == 0 and "Keep in the summary" in r.stdout


def test_a_session_with_no_record_is_never_blocked(env):
    t = write_lines(env["projects"] / "n.jsonl", [turn("a", 100)])
    r = hook("pre-compact", {"session_id": "n1", "transcript_path": str(t), "trigger": "manual"})
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


# --- one session per thread (#140) ---------------------------------------


@needs_proc
def test_the_reader_skips_shells_and_finds_the_harness(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text(f"import sys\nsys.path.insert(0, {str(SCRIPTS)!r})\nimport aos_seatrec\n"
                     "print(aos_seatrec.harness_process())\n")  # fmt: skip
    # pytest -> sh -> python: the reader skips the shell.
    out = subprocess.run(["/bin/sh", "-c", f'"{sys.executable}" "{probe}"; true'], capture_output=True, text=True)
    assert out.stdout.strip() == str((os.getpid(), my_start())), out.stderr


@needs_proc
def test_each_hook_write_stamps_the_harness_process(env):
    seat(env, 10)
    assert (record(env)["pid"], record(env)["pidStart"]) == (os.getpid(), my_start())


def test_a_failed_read_leaves_no_pid_and_the_hook_goes_on(env, monkeypatch):
    base = seat(env, 1200)

    def boom(_pid):
        raise OSError("no reader")

    monkeypatch.setattr(aos_seatrec, "_proc_stat", boom)
    ev = aos_hook.Event("stop", "s1", Path(base["transcript_path"]), base["cwd"])
    assert "compact point" in aos_hook.on_stop(ev, env["seats"] / "s1.json", aos_hook.Ctx(SCRIPTS)).text
    assert "pid" not in record(env) and "pidStart" not in record(env)


@needs_proc
def test_the_record_states():
    pid, start = dead_pid()
    assert aos_seatrec.state({"pid": os.getpid(), "pidStart": my_start(), "updated": ago(600)}) == "live"
    assert aos_seatrec.state({"pid": pid, "pidStart": start, "updated": ago(0)}) == "gone"  # a crash
    assert aos_seatrec.state({"pid": os.getpid(), "pidStart": my_start() + 1, "updated": ago(0)}) == "gone"  # reused
    assert aos_seatrec.state({"updated": ago(29)}) == "unverified"
    assert aos_seatrec.state({"updated": ago(31)}) == "gone"


@needs_proc
def test_sweep_prints_a_duplicate_for_two_live_sessions_in_one_thread(env, monkeypatch):
    seat(env, 10)
    other_record(env, pid=os.getpid(), pidStart=my_start())
    lines = aos_seatrec.duplicates(env["seats"])
    assert lines == ["SEAT|duplicate|thread=kid|role=pr-coordinator,pr-director|sessions=s1,s9"]
    monkeypatch.setenv("AOS_PR_SKILLS_ENV", str(Path(__file__).with_name("fixture.pr-skills.env")))  # board's labels
    import board

    assert board.seat_duplicates() == lines  # AOS_SEATS_DIR points at the fixture's seats


@needs_proc
def test_a_dead_or_old_record_is_no_duplicate_and_an_unverified_one_is_marked(env):
    seat(env, 10)
    pid, start = dead_pid()
    p = other_record(env, pid=pid, pidStart=start)
    assert aos_seatrec.duplicates(env["seats"]) == []
    p.unlink()
    p = other_record(env, updated=ago(29))
    assert aos_seatrec.duplicates(env["seats"]) == [
        "SEAT|duplicate|thread=kid|role=pr-coordinator,pr-director|sessions=s1,s9|unverified"]
    p.unlink()
    other_record(env, updated=ago(31))
    assert aos_seatrec.duplicates(env["seats"]) == []


@needs_proc
def test_with_a_live_second_session_the_hook_does_not_compact(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600)
    other_record(env, pid=os.getpid(), pidStart=my_start())
    text = notice(hook("stop", base))
    assert "Another session (s9) is live in this thread" in text and "do not compact" in text
    assert sent(env) == []


@needs_proc
def test_with_a_dead_or_unverified_second_session_the_hook_compacts(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600)
    pid, start = dead_pid()
    p = other_record(env, pid=pid, pidStart=start)
    assert "queued `/compact`" in notice(hook("stop", base)) and len(sent(env)) == 1
    p.unlink()
    write_lines(Path(base["transcript_path"]), [compact(100)], mode="a")
    hook("post-compact", base)
    write_lines(Path(base["transcript_path"]), [turn("b", 100)], mode="a")
    hook("stop", base)
    write_lines(Path(base["transcript_path"]), [turn("c", 1700)], mode="a")
    other_record(env, updated=ago(29))
    text = notice(hook("stop", base))
    assert "queued `/compact`" in text and len(sent(env)) == 2
    assert "Another session (s9) wrote a record for this thread in the last 30 minutes" in text


def test_no_director_text_names_a_fresh_session():
    director = SCRIPTS.parents[1] / "pr-director"
    for p in director.rglob("*.md"):
        text = p.read_text(encoding="utf-8")
        assert "freshSession" not in text and '"A fresh session"' not in text, p


# --- which copy runs (#149) ----------------------------------------------

FAKE_CORE = """
import sys
from pathlib import Path
import aos_env
def run(harness, event, stdin, own_scripts=None, notice=""):
    env = Path(sys.modules["aos_env"].__file__).resolve().parent
    print(f"RAN={MARK}|own={own_scripts}|env={env}|notice={notice}|event={event}")
    return 0
"""


@pytest.fixture
def copies(tmp_path: Path, monkeypatch):
    """A primary checkout and a linked worktree, each with the entry, aos_env.py and a fake core that names itself."""
    for k in ("AOS_SKILLS_LOCK", "AOS_PR_SKILLS_ENV", "AOS_SEAT_HOOK_LOCAL"):
        monkeypatch.delenv(k, raising=False)
    primary, tree = tmp_path / "primary", tmp_path / "tree"
    gitdir = primary / ".git" / "worktrees" / "tree"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {gitdir}\n")
    (gitdir / "gitdir").write_text(f"{tree / '.git'}\n")
    for root, mark in ((primary, "primary"), (tree, "tree")):
        d = root / "s" / "scripts"
        d.mkdir(parents=True)
        for f in ("aos-seat-hook.py", "aos_env.py"):
            shutil.copy(SCRIPTS / f, d / f)
        (d / "aos_hook.py").write_text(f"MARK = {mark!r}\n" + FAKE_CORE)

    def lock(root: Path, tag: str, name: str = "pr-skills.lock") -> None:
        p = root / ".aos-pr-skills" / "config" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# pr-skills lock\nupstream x\ntag {tag}\ncommit abc\n")

    def setting(run: str) -> None:
        p = primary / ".aos-pr-skills" / "config" / "config.local.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"schema": 1, "seatHook": {"run": run}}))

    def go(**env_over) -> str:
        e = {**os.environ, **env_over}
        r = subprocess.run([sys.executable, str(tree / "s" / "scripts" / "aos-seat-hook.py"), "skill"], input="{}",
                           capture_output=True, text=True, env=e, timeout=30)  # fmt: skip
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    return {"primary": primary, "tree": tree, "lock": lock, "setting": setting, "go": go}


@pytest.mark.parametrize("tree_tag,primary_tag,want", [("v0.4.0", "v0.4.1", "primary"), ("v0.4.1", "v0.4.0", "tree"),
                                                       ("v0.4.1", "v0.4.1", "tree"), ("v0.4.1", "main", "tree")])  # fmt: skip
def test_newest_runs_the_copy_with_the_newer_tag(copies, tree_tag, primary_tag, want):
    copies["lock"](copies["tree"], tree_tag)
    copies["lock"](copies["primary"], primary_tag)
    out = copies["go"]()
    assert out.startswith(f"RAN={want}|own={copies['tree'] / 's' / 'scripts'}|"), out
    # The chosen copy's aos_env, never the tree's under the usual name.
    assert f"|env={copies[want] / 's' / 'scripts'}|" in out


@pytest.mark.parametrize("run,want", [("primary", "primary"), ("tree", "tree"), ("newest", "primary")])
def test_the_machine_setting_picks_the_copy(copies, run, want):
    copies["lock"](copies["tree"], "v0.4.0")
    copies["lock"](copies["primary"], "v0.4.1")
    copies["setting"](run)
    assert copies["go"]().startswith(f"RAN={want}|")


def test_a_path_setting_runs_that_copy(copies, tmp_path):
    fixed = tmp_path / "fixed"
    fixed.mkdir()
    shutil.copy(SCRIPTS / "aos_env.py", fixed / "aos_env.py")
    (fixed / "aos_hook.py").write_text("MARK = 'fixed'\n" + FAKE_CORE)
    copies["setting"](str(fixed))
    assert copies["go"]().startswith("RAN=fixed|")


def test_the_local_variable_forces_the_trees_copy(copies):
    copies["lock"](copies["tree"], "v0.4.0")
    copies["lock"](copies["primary"], "v0.4.1")
    assert copies["go"](AOS_SEAT_HOOK_LOCAL="1").startswith("RAN=tree|")


def test_a_copy_that_cannot_run_falls_back_with_a_notice(copies):
    copies["lock"](copies["tree"], "v0.4.0")
    copies["lock"](copies["primary"], "v0.4.1")
    (copies["primary"] / "s" / "scripts" / "aos_hook.py").unlink()  # an older tag has no core
    out = copies["go"]()
    assert out.startswith("RAN=tree|") and (
        "notice=aos-seat-hook: the newest copy of the hook could not run; this session uses its own copy.") in out


def test_the_skills_lock_variable_changes_the_tag_read(copies):
    copies["lock"](copies["tree"], "v0.4.1")
    copies["lock"](copies["primary"], "v0.4.0")
    copies["lock"](copies["tree"], "v0.4.0", "alt.lock")
    copies["lock"](copies["primary"], "v0.9.0", "alt.lock")
    assert copies["go"]().startswith("RAN=tree|")
    assert copies["go"](AOS_SKILLS_LOCK=".aos-pr-skills/config/alt.lock").startswith("RAN=primary|")


def test_after_a_switch_the_notices_name_the_trees_commands(env, copies):
    for root in (copies["primary"], copies["tree"]):
        d = root / "s" / "scripts"
        shutil.rmtree(d)
        shutil.copytree(SCRIPTS, d, ignore=shutil.ignore_patterns("__pycache__"))
    core = copies["primary"] / "s" / "scripts" / "aos_hook.py"
    core.write_text(core.read_text().replace('AUTO_TAG = "aos-seat-hook"', 'AUTO_TAG = "aos-seat-hook-primary"'))
    copies["lock"](copies["tree"], "v0.4.0")
    copies["lock"](copies["primary"], "v0.4.1")
    entry = copies["tree"] / "s" / "scripts" / "aos-seat-hook.py"
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", 1200)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}

    def run(event: str, payload: dict) -> str:
        r = subprocess.run([sys.executable, str(entry), event], input=json.dumps(payload), capture_output=True,
                           text=True, timeout=30)  # fmt: skip
        return notice(r)

    tree_cmd = (copies["tree"] / "s" / "scripts" / "aos-read-protocol.py").as_posix()
    text = run("skill", {**base, "tool_input": {"skill": "pr-coordinator"}})
    assert "aos-seat-hook-primary" in text and f"`{tree_cmd} pr-coordinator`" in text
    assert f"`{tree_cmd} pr-coordinator`" in run("post-compact", base)


def test_stale_trees_names_a_tree_with_an_older_lock(copies):
    copies["lock"](copies["tree"], "v0.3.0")
    copies["lock"](copies["primary"], "v0.4.0")
    r = subprocess.run([sys.executable, str(SCRIPTS / "aos_seatrec.py"), "stale-trees"], cwd=copies["primary"],
                       capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0 and r.stdout == f"SKILLS|stale|{copies['tree'].as_posix()}|tree=v0.3.0|primary=v0.4.0\n"
    copies["lock"](copies["tree"], "v0.4.0")
    r = subprocess.run([sys.executable, str(SCRIPTS / "aos_seatrec.py"), "stale-trees"], cwd=copies["primary"],
                       capture_output=True, text=True)  # fmt: skip
    assert (r.returncode, r.stdout) == (0, "")


def test_pr_sweep_prints_the_stale_tree_line(copies, tmp_path):
    if shutil.which("jq") is None:
        pytest.skip("jq is a hard dependency of pr-sweep.sh")
    from test_pr_sweep import FAKE_GH, FAKE_PRIMARY

    copies["lock"](copies["tree"], "v0.3.0")
    copies["lock"](copies["primary"], "v0.4.0")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("gh", FAKE_GH), ("primary", FAKE_PRIMARY)):
        (bindir / name).write_text(body)
        (bindir / name).chmod(0o755)
    gql = tmp_path / "gql.json"
    gql.write_text(json.dumps({"data": {"repository": {"pullRequests": {"nodes": []}}}}))
    e = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}", GH_REPO="acme/widgets", FAKE_GQL=str(gql),
             AOS_PRIMARY_DIRTY_SH=str(bindir / "primary"), AOS_SWEEP_STATE=str(tmp_path / "s.state"),
             AOS_PYTHON=sys.executable, AOS_PR_SKILLS_ENV=str(Path(__file__).with_name("fixture.pr-skills.env")))  # fmt: skip
    r = subprocess.run([str(SCRIPTS / "pr-sweep.sh")], cwd=copies["primary"], capture_output=True, text=True, env=e)
    assert f"SKILLS|stale|{copies['tree'].as_posix()}|tree=v0.3.0|primary=v0.4.0" in r.stdout.splitlines(), r.stdout



def test_a_relative_path_setting_is_from_the_primary_checkout(copies):
    # #157 review: the hook's cwd is the session's, so a relative path must not resolve there.
    copies["setting"]("s/scripts")
    assert copies["go"]().startswith("RAN=primary|")


def test_pending_is_only_a_hint(env):
    payload = {**seat(env, 10), "tool_calls": []}
    edit(env, execution="e-test")
    assert not notice(hook("tool-batch", payload))
    marker = env["seats"] / "e-test.pending"
    marker.touch()
    assert "INBOX|pending" in notice(hook("tool-batch", payload))
    assert marker.exists() and not notice(hook("tool-batch", payload))
    marker.touch()
    assert guarded("tool-batch", payload, "aos_state,aos_inbox,subprocess") == ([], [])
    assert not sent(env)
