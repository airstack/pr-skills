"""The pr-telemetry fleet adapter (API 1), the telemetry setting resolver and registration (#197).

The adapter runs from a copy of the scripts inside a disposable consumer checkout, as pr-telemetry runs it:
`python -B -E -s`, cwd at the primary checkout, no AOS_* variable. Expected API 1 output lives in
fixtures/telemetry-fleet/v1/ and is the contract pr-telemetry tests against. UPDATE_TELEMETRY_FIXTURES=1 rewrites it.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

S = Path(__file__).resolve().parents[1] / "scripts"
FIX = Path(__file__).resolve().parent / "fixtures" / "telemetry-fleet" / "v1"
FLEET = "f-0123456789abcdef01234567"
SHARED = 'AOS_TELEMETRY="shadow"\nAOS_MACHINE_ALIAS="build"\nAOS_REPOSITORY="example/widgets"\n'


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def base_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("AOS_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", **extra)
    return env


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "widgets"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.org")
    git(root, "config", "user.name", "Test")
    (root / "README").write_text("x")
    git(root, "add", "README")
    git(root, "commit", "-qm", "init")
    shutil.copytree(S, root / ".agents/skills/pr-protocol/scripts", ignore=shutil.ignore_patterns("__pycache__"))
    for path in [root / ".agents/skills/pr-protocol/scripts", *(root / ".agents/skills/pr-protocol/scripts").glob("*.py")]:
        path.chmod(path.stat().st_mode & ~0o022)  # pass pr-telemetry's adapter path check under any umask
    cfg = root / ".aos-pr-skills/config"
    cfg.mkdir(parents=True)
    (cfg / "pr-skills.env").write_text(SHARED)
    (root / ".aos-pr-skills/state").mkdir()
    git(root, "worktree", "add", "-q", str(tmp_path / "wt-812"))
    git(root, "worktree", "add", "-q", str(tmp_path / "wt-gone"))
    git(root, "worktree", "lock", str(tmp_path / "wt-812"))
    shutil.rmtree(tmp_path / "wt-gone")
    return root


def state(root):
    return root / ".aos-pr-skills/state"


def put_fleet(root, data=None):
    text = (FIX / "fleet.json").read_text() if data is None else json.dumps(data)
    (state(root) / "fleet.json").write_text(text)


def adapter(root, *args, cwd=None, env=None):
    script = root / ".agents/skills/pr-protocol/scripts/pr-telemetry-fleet.py"
    p = subprocess.run(
        [sys.executable, "-B", "-E", "-s", str(script), *map(str, args)],
        cwd=cwd or root,
        env=env or base_env(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    return p.returncode, json.loads(p.stdout), p.stdout


def normal(root, text):
    return json.loads(text.replace(str(root.parent), "<tmp>"))


def golden(name, value):
    path = FIX / name
    if os.environ.get("UPDATE_TELEMETRY_FIXTURES"):
        path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    assert value == json.loads(path.read_text())


def tree(*roots):
    out = {}
    for top in roots:
        for p in sorted(top.rglob("*")):
            if ".git" in p.relative_to(top).parts:
                continue
            out[str(p)] = p.read_bytes() if p.is_file() else None
    return out


# ── status ────────────────────────────────────────────────────────────────────


def test_status_fixture(repo):
    put_fleet(repo)
    rc, data, raw = adapter(repo, "status", "--api", 1)
    assert rc == 0
    golden("status.json", normal(repo, raw))
    assert data["checkout"]["worktrees"] == [str(repo), str(repo.parent / "wt-812")]  # prunable one left out
    imported = data["seats"][1]["executions"][0]
    assert imported["harness"] is None and imported["started"] is None and imported["effort"] is None


def test_status_ended_after(repo):
    put_fleet(repo)
    cutoff = 1796860800  # 2026-12-10T00:00:00Z: drops the imported execution only
    rc, data, raw = adapter(repo, "status", "--api", 1, "--ended-after", cutoff)
    assert rc == 0
    golden("status-ended-after.json", normal(repo, raw))
    assert [e["id"] for e in data["seats"][1]["executions"]] == ["e-bbbbbbbbbbbbbbbbbbbbbbb2"]
    rc, data, _ = adapter(repo, "status", "--api", 1, "--ended-after", 1797300000)
    assert [s["id"] for s in data["seats"]] == ["s-aaaaaaaaaaaaaaaaaaaaaaaa"]  # completed seat with none left


def test_status_no_fleet(repo):
    rc, data, raw = adapter(repo, "status", "--api", 1)
    assert rc == 0
    golden("status-no-fleet.json", normal(repo, raw))
    assert data["fleet"] is None and data["seats"] == [] and data["outbox"] is False


def test_status_reports_alias_and_pins_as_they_are(repo):
    put_fleet(repo)
    (repo / ".aos-pr-skills/config/pr-skills.local.env").write_text(
        'AOS_MACHINE_ALIAS="box2"\nAOS_FLEET_ID="f-other"\n'
    )
    rc, data, _ = adapter(repo, "status", "--api", 1)
    assert rc == 0
    assert data["machine"] == "box2" and data["fleet"]["primary"] == "build"
    assert data["pins"] == {"fleet": "f-other", "repository": "example/widgets"}


def test_status_from_a_worktree(repo):
    put_fleet(repo)
    rc, data, _ = adapter(repo, "status", "--api", 1, cwd=repo.parent / "wt-812")
    assert rc == 0 and data["checkout"]["current"] == str(repo.parent / "wt-812")
    assert data["checkout"]["primary"] == str(repo)


@pytest.mark.parametrize(
    "local,env,mode",
    [
        (None, {}, "shadow"),
        ('AOS_TELEMETRY=""\n', {}, "off"),  # a key present in the local file masks the shared value
        ('AOS_TELEMETRY="off"\n', {}, "off"),
        ('AOS_TELEMETRY="on"\n', {}, "off"),  # unknown: off
        ('AOS_TELEMETRY=""\n', {"AOS_TELEMETRY": "shadow"}, "off"),  # the adapter reads files only
    ],
)
def test_status_mode(repo, local, env, mode):
    if local is not None:
        (repo / ".aos-pr-skills/config/pr-skills.local.env").write_text(local)
    rc, data, _ = adapter(repo, "status", "--api", 1, env=base_env(**env))
    assert rc == 0 and data["mode"] == mode


def broken(data, how):
    data = json.loads(json.dumps(data))
    if how == "pending":
        data["pending"] = {"to": 2}
    elif how == "schema":
        data["schema"] = 2
    elif how == "key":
        data["seats"]["s-x"] = data["seats"].pop("s-aaaaaaaaaaaaaaaaaaaaaaaa")
    elif how == "fleet":
        data["seats"]["s-aaaaaaaaaaaaaaaaaaaaaaaa"]["fleet"] = "f-other"
    elif how == "shape":
        data["seats"] = ["not", "a", "map"]
    elif how == "nomode":
        del data["seats"]["s-aaaaaaaaaaaaaaaaaaaaaaaa"]["mode"]
    elif how == "status":
        data["seats"]["s-aaaaaaaaaaaaaaaaaaaaaaaa"]["status"] = None
    elif how == "nofleet":
        del data["seats"]["s-aaaaaaaaaaaaaaaaaaaaaaaa"]["fleet"]
    elif how == "missing":
        del data["seats"]["s-aaaaaaaaaaaaaaaaaaaaaaaa"]["skill"]
    return data


@pytest.mark.parametrize(
    "how,error",
    [
        ("pending", "pending_migration"),
        ("schema", "invalid_state"),
        ("key", "invalid_state"),
        ("fleet", "invalid_state"),
        ("shape", "invalid_state"),
        ("missing", "invalid_state"),
        ("nofleet", "invalid_state"),
        ("nomode", "invalid_state"),
        ("status", "invalid_state"),
    ],
)
def test_status_errors(repo, how, error):
    put_fleet(repo, broken(json.loads((FIX / "fleet.json").read_text()), how))
    assert adapter(repo, "status", "--api", 1)[:2] == (2, {"api": 1, "error": error})


def test_status_crash(repo):
    put_fleet(repo)
    (repo / ".agents/skills/pr-protocol/scripts/aos_state.py").write_text("raise RuntimeError('boom')\n")
    assert adapter(repo, "status", "--api", 1)[:2] == (2, {"api": 1, "error": "internal_error"})


def test_status_keeps_an_execution_whose_end_does_not_parse(repo):
    data = json.loads((FIX / "fleet.json").read_text())
    runs = data["seats"]["s-bbbbbbbbbbbbbbbbbbbbbbbb"]["executions"]
    runs[0]["ended"] = "garbage"
    runs[1]["ended"] = "2026-12-14T12:00:00"  # naive: UTC
    put_fleet(repo, data)
    rc, out, _ = adapter(repo, "status", "--api", 1, "--ended-after", 1797246000)  # 2026-12-14T11:00:00Z
    assert rc == 0
    assert [e["id"] for e in out["seats"][1]["executions"]] == ["e-bbbbbbbbbbbbbbbbbbbbbbb1", "e-bbbbbbbbbbbbbbbbbbbbbbb2"]
    rc, out, _ = adapter(repo, "status", "--api", 1, "--ended-after", 1797253200)  # 13:00Z drops the naive one
    assert [e["id"] for e in out["seats"][1]["executions"]] == ["e-bbbbbbbbbbbbbbbbbbbbbbb1"]
    rc, out, _ = adapter(repo, "status", "--api", 1, "--ended-after", 1797249600)  # 12:00Z, equal: kept
    assert len(out["seats"][1]["executions"]) == 2


def test_relative_worktree_paths(repo, tmp_path):
    version = subprocess.run(["git", "version"], capture_output=True, text=True).stdout.split()[2]
    if tuple(int(x) for x in version.split(".")[:2]) < (2, 48):
        pytest.skip("worktree.useRelativePaths needs Git 2.48")
    git(repo, "-c", "worktree.useRelativePaths=true", "worktree", "add", "-q", str(tmp_path / "wt-rel"))
    assert not (repo / ".git/worktrees/wt-rel/gitdir").read_text().startswith("/")
    rc, data, _ = adapter(repo, "status", "--api", 1)
    assert str(tmp_path / "wt-rel") in data["checkout"]["worktrees"]


def test_status_unreadable(repo):
    (state(repo) / "fleet.json").write_text("{")
    assert adapter(repo, "status", "--api", 1)[:2] == (2, {"api": 1, "error": "state_unreadable"})


@pytest.mark.parametrize(
    "args,body",
    [
        (["status", "--api", 2], {"api": None, "error": "unsupported_api", "supported": [1]}),
        (["status"], {"api": None, "error": "bad_arguments"}),
        (["status", "--api", "x"], {"api": None, "error": "bad_arguments"}),
        (["what", "--api", 1], {"api": None, "error": "bad_arguments"}),
        (["events", "--api", 1, "--after", 0, "--limit", 257, "--max-bytes", 100], {"api": None, "error": "bad_arguments"}),
        ([], {"api": None, "error": "bad_arguments"}),
        (["events", "--api", 1, "--after", 0, "--limit", 5, "--max", 100], {"api": None, "error": "bad_arguments"}),
        (["status", "--api", 1, "--ended-after", "nan"], {"api": None, "error": "bad_arguments"}),
    ],
)
def test_refusals(repo, args, body):
    assert adapter(repo, *args)[:2] == (1, body)


# ── events ────────────────────────────────────────────────────────────────────


def body(n, kind="started"):
    env = dict(schema=1, producer="pr-skills", fleet=FLEET, epoch=2, seat="s-a", execution="e-a", kind=kind)
    env["payload"] = {"time": f"2026-12-15T01:00:{n:02d}+00:00"} if kind == "started" else {"n": n, "x": "y" * 300}
    ident = hashlib.sha256(json.dumps(env, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return ident, json.dumps(dict(env, at=1797300000 + n), separators=(",", ":"))


def outbox(root, rows):
    file = state(root) / "events.sqlite"
    with sqlite3.connect(file) as db:
        db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY,id TEXT UNIQUE,body TEXT NOT NULL)")
        db.executemany("INSERT INTO events(id,body) VALUES(?,?)", rows)
    file.chmod(0o600)
    return file


def events(root, after=0, limit=256, max_bytes=1 << 20):
    return adapter(root, "events", "--api", 1, "--after", after, "--limit", limit, "--max-bytes", max_bytes)


def test_events_absent(repo):
    rc, data, raw = events(repo)
    assert rc == 0
    golden("events-absent.json", json.loads(raw))
    assert not (state(repo) / "events.sqlite").exists()


def test_events_page(repo):
    outbox(repo, [body(n) for n in range(1, 5)])
    rc, data, raw = events(repo, after=1, limit=2)
    assert rc == 0
    golden("events-page.json", json.loads(raw))
    assert [e["seq"] for e in data["events"]] == [2, 3] and data["has_more"] is True
    assert data["anchor"] == {"seq": 1, "id": body(1)[0]}
    assert data["events"][0]["body"] == body(2)[1]  # byte for byte, keys as stored
    rc, data, _ = events(repo, after=3)
    assert [e["seq"] for e in data["events"]] == [4] and data["has_more"] is False
    assert events(repo, after=9)[1]["anchor"] == {"seq": 9, "id": None}
    assert events(repo)[1]["anchor"] is None


def test_events_byte_budget(repo):
    outbox(repo, [body(n, "big") for n in range(1, 4)])
    whole = len(events(repo)[2])
    rc, data, raw = events(repo, max_bytes=whole - 1)
    assert rc == 0 and len(data["events"]) == 2 and data["has_more"] is True and len(raw) <= whole - 1
    def envelope(more, after=0):
        anchor = {"seq": after, "id": body(after, "big")[0]} if after else None
        page = {"api": 1, "outbox": True, "anchor": anchor, "events": [], "has_more": more}
        return len(json.dumps(page, separators=(",", ":"))) + 1

    one = envelope(True)
    row = len(json.dumps({"seq": 1, "id": body(1, "big")[0], "body": body(1, "big")[1]}, separators=(",", ":")))
    rc, data, raw = events(repo, max_bytes=one + row)  # the first row fits alone, not with the next
    assert rc == 0 and [e["seq"] for e in data["events"]] == [1] and data["has_more"] is True
    assert len(raw) <= one + row
    assert events(repo, max_bytes=one + row - 1)[:2] == (2, {"api": 1, "error": "row_too_large", "seq": 1})
    last = envelope(False, after=2) + len(
        json.dumps({"seq": 3, "id": body(3, "big")[0], "body": body(3, "big")[1]}, separators=(",", ":"))
    )  # the last row: has_more is false
    rc, data, raw = events(repo, after=2, max_bytes=last)
    assert rc == 0 and [e["seq"] for e in data["events"]] == [3] and data["has_more"] is False and len(raw) == last
    assert events(repo, after=2, max_bytes=last - 1)[0] == 2


def test_events_table_missing(repo):
    assert events(repo, after=41)[1]["anchor"] == {"seq": 41, "id": None}  # no outbox: the reset stays visible
    (state(repo) / "events.sqlite").touch(mode=0o600)
    rc, data, _ = events(repo)
    assert rc == 0 and data["outbox"] is True and data["events"] == []
    assert events(repo, after=41)[1]["anchor"] == {"seq": 41, "id": None}


def test_adapter_changes_nothing(repo):
    put_fleet(repo)
    outbox(repo, [body(n) for n in range(1, 3)])
    before = tree(repo)
    for args in (["status", "--api", 1], ["events", "--api", 1, "--after", 0, "--limit", 5, "--max-bytes", 4096]):
        assert adapter(repo, *args)[0] == 0
    assert tree(repo) == before
    assert not list((repo / ".agents").rglob("__pycache__"))


# ── settings resolver ─────────────────────────────────────────────────────────


RESOLVE_PY = """import sys; sys.path.insert(0, sys.argv[1])
from pathlib import Path; import aos_env
print(aos_env.telemetry_mode(Path.cwd())); aos_env.telemetry_mode(Path.cwd())"""
RESOLVE_SH = '. "$1/lib/aos-env.sh"; aos_telemetry_mode'


@pytest.mark.parametrize(
    "shared,local,env,mode,warning",
    [
        ('AOS_TELEMETRY="shadow"', None, {}, "shadow", None),
        ('AOS_TELEMETRY="shadow"', 'AOS_TELEMETRY=""', {}, "off", None),
        ('AOS_TELEMETRY="shadow"', 'AOS_TELEMETRY="off"', {}, "off", None),
        ("", None, {"AOS_TELEMETRY": "shadow"}, "shadow", None),
        ('AOS_TELEMETRY="shadow"', None, {"AOS_TELEMETRY": ""}, "shadow", None),  # empty env falls through
        ('AOS_TELEMETRY="shadow"', None, {"AOS_TELEMETRY": "off"}, "off", None),
        ("AOS_TELEMETRY=shadow", None, {}, "off", None),  # unquoted: not a setting
        ('AOS_TELEMETRY="yes"', None, {}, "off", "TELEMETRY|warn|unknown mode|yes"),
        ('AOS_TELEMETRY="shadow"', None, {"AOS_TELEMETRY_CONFIG": "/x"}, "shadow",
         "TELEMETRY|warn|removed setting|AOS_TELEMETRY_CONFIG"),
        ('AOS_TELEMETRY="shadow"\nAOS_TELEMETRY_API=""', None, {}, "shadow",
         "TELEMETRY|warn|removed setting|AOS_TELEMETRY_API"),
    ],
)
def test_resolver_python_and_bash_agree(repo, shared, local, env, mode, warning):
    cfg = repo / ".aos-pr-skills/config"
    (cfg / "pr-skills.env").write_text(shared + "\n")
    if local is not None:
        (cfg / "pr-skills.local.env").write_text(local + "\n")
    for argv in ([sys.executable, "-c", RESOLVE_PY, str(S)], ["bash", "-c", RESOLVE_SH, "-", str(S)]):
        p = subprocess.run(argv, cwd=repo.parent / "wt-812", env=base_env(**env), capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        assert p.stdout.strip() == mode, argv[0]
        lines = p.stderr.splitlines()
        assert lines == ([warning] if warning else []), argv[0]  # once per process


def test_resolver_agrees_in_a_separate_git_dir_clone(tmp_path):
    root = tmp_path / "clone"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "--separate-git-dir", str(tmp_path / "gitdir"), str(root)], check=True)
    cfg = root / ".aos-pr-skills/config"
    cfg.mkdir(parents=True)
    (cfg / "pr-skills.env").write_text('AOS_TELEMETRY="shadow"\n')
    (cfg / "pr-skills.local.env").write_text('AOS_TELEMETRY=""\n')
    for argv in ([sys.executable, "-c", RESOLVE_PY, str(S)], ["bash", "-c", RESOLVE_SH, "-", str(S)]):
        p = subprocess.run(argv, cwd=root, env=base_env(), capture_output=True, text=True)
        assert p.stdout.strip() == "off", (argv[0], p.stderr)


def test_tag_reads_the_mode_from_the_files(tmp_path):
    """Upgrade path: file settings only, no pr-telemetry installed. The outbox keeps filling."""
    from test_aos_tag_board import _run

    git(tmp_path, "init", "-q")
    cfg = tmp_path / ".aos-pr-skills/config"
    cfg.mkdir(parents=True)
    (cfg / "pr-skills.local.env").write_text('AOS_TELEMETRY="shadow"\n')
    p = _run(tmp_path, "register", "--lane", "a")
    assert p.returncode == 0, p.stderr
    with sqlite3.connect(tmp_path / "events.sqlite") as db:
        assert db.execute("select count(*) from events").fetchone() == (1,)
    (cfg / "pr-skills.local.env").write_text('AOS_TELEMETRY="yes"\n')
    p = _run(tmp_path, "register", "--lane", "a")
    assert p.returncode == 0 and p.stderr.count("TELEMETRY|warn|unknown mode|yes") == 1
    with sqlite3.connect(tmp_path / "events.sqlite") as db:
        assert db.execute("select count(*) from events").fetchone() == (1,)


# ── registration and queries ──────────────────────────────────────────────────


FAKE = """#!/bin/sh
printf '%s\\n' "$@" > "$(dirname "$0")/argv"
exit_code=$(cat "$(dirname "$0")/rc" 2>/dev/null || echo 0)
cat "$(dirname "$0")/out"
exit "$exit_code"
"""


def fake_bin(tmp_path, out, rc=0):
    tool = tmp_path / "bin" / "pr-telemetry"
    tool.parent.mkdir(exist_ok=True)
    tool.write_text(FAKE)
    tool.chmod(0o700)
    (tool.parent / "out").write_text(out)
    (tool.parent / "rc").write_text(str(rc))
    return tool


def telemetry(root, *args, cwd=None, **env):
    p = subprocess.run(
        [sys.executable, str(root / ".agents/skills/pr-protocol/scripts/aos_telemetry.py"), *args],
        cwd=cwd or root,
        env=base_env(**env),
        capture_output=True,
        text=True,
        timeout=60,
    )
    return p.returncode, p.stdout, p.stderr


def with_config(repo):
    conf = repo / ".aos-pr-skills/config/pr-telemetry.json"
    conf.write_text('{"config_version": 1, "fleet_adapter": ".agents/skills/pr-protocol/scripts/pr-telemetry-fleet.py"}\n')
    return conf


def test_register_off(repo):
    (repo / ".aos-pr-skills/config/pr-skills.env").write_text("")
    assert telemetry(repo, "register") == (0, "", "TELEMETRY|off\n")
    assert telemetry(repo, "register", "--if-enabled") == (0, "", "")


def test_register_refuses_settings_override(repo, tmp_path):
    rc, out, err = telemetry(repo, "register", AOS_PR_SKILLS_ENV=str(repo / ".aos-pr-skills/config/pr-skills.env"))
    assert rc == 1 and out == "" and "settings file override" in err


def test_register_missing_config_and_binary(repo, tmp_path):
    tool = fake_bin(tmp_path, "{}")
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert rc == 1 and f"missing config|run {tool} init --repo {repo}" in err
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN="not-installed-telemetry")
    assert rc == 1 and f"missing config|run not-installed-telemetry init --repo {repo}" in err
    with_config(repo)
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tmp_path / "nope" / "pr-telemetry"))
    assert rc == 2 and "pr-telemetry unavailable" in err
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN="relative/pr-telemetry")
    assert rc == 2 and "absolute path" in err


@pytest.mark.parametrize(
    "out,rc,want,line",
    [
        ({"status": "registered", "state": "active", "reason": None}, 0, 0, "TELEMETRY|registered|active|"),
        ({"status": "unchanged", "state": "pending", "reason": "adapter_failed"}, 0, 0,
         "TELEMETRY|registered|pending|adapter_failed"),
        ({"status": "registered", "state": "skipped", "reason": "mode_off"}, 0, 1, "TELEMETRY|warn|register|mode_off"),
        ({"status": "refused", "reason": "not_primary_checkout"}, 1, 1,
         "TELEMETRY|warn|register|not_primary_checkout"),
        ({"error": "x"}, 2, 2, "TELEMETRY|warn|register|pr-telemetry unavailable"),
    ],
)
def test_register_results(repo, tmp_path, out, rc, want, line):
    put_fleet(repo)
    conf = with_config(repo)
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, **out)), rc)
    got, stdout, err = telemetry(repo, "register", cwd=repo.parent / "wt-812", AOS_TELEMETRY_BIN=str(tool))
    assert (got, stdout) == (want, "")
    assert err.splitlines()[-1] == line
    assert (tool.parent / "argv").read_text().split() == ["register", "--config", str(conf)]  # primary's path


def test_register_preflight_warnings(repo, tmp_path):
    conf = with_config(repo)
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, status="registered", state="active", reason=None)))
    _, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert "TELEMETRY|warn|register|no_fleet" in err
    put_fleet(repo)
    (conf.parent / "pr-skills.local.env").write_text('AOS_MACHINE_ALIAS="box2"\n')
    _, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool), AOS_DIR=str(state(repo)))
    assert "TELEMETRY|warn|register|not_primary" in err
    assert "TELEMETRY|warn|environment only|AOS_DIR" in err


@pytest.mark.parametrize("reply", ["[1]", '{"status": "registered", "state": "active"}', "not json"])
def test_register_rejects_a_broken_reply(repo, tmp_path, reply):
    put_fleet(repo)
    with_config(repo)
    tool = fake_bin(tmp_path, reply)
    rc, out, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert (rc, out) == (2, "") and "Traceback" not in err
    assert err.splitlines()[-1] == "TELEMETRY|warn|register|pr-telemetry unavailable"


@pytest.mark.parametrize("adapter_out", ["[1]", '{"api": 1}', "", '{"api": null, "error": "bad_arguments"}'])
def test_register_survives_a_broken_preflight(repo, tmp_path, adapter_out):
    with_config(repo)
    script = repo / ".agents/skills/pr-protocol/scripts/pr-telemetry-fleet.py"
    script.write_text(f"import sys\nprint({adapter_out!r})\nsys.exit(1)\n")
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, status="registered", state="active", reason=None)))
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool), AOS_DIR=str(state(repo)))
    assert rc == 0 and "Traceback" not in err
    assert "TELEMETRY|warn|environment only|AOS_DIR" in err  # still compared when the preflight fails


ADAPTER_DIR = ".agents/skills/pr-protocol/scripts"
PATH_INVALID = [
    ({"status": "registered", "state": "refused", "reason": "adapter_path_invalid"}, 0),
    ({"status": "refused", "reason": "adapter_path_invalid"}, 1),
]


@pytest.mark.parametrize("reply,tool_rc", PATH_INVALID)
@pytest.mark.parametrize(
    "target,mode",
    [(f"{ADAPTER_DIR}/aos_env.py", 0o664), (ADAPTER_DIR, 0o775), (f"{ADAPTER_DIR}/pr-telemetry-fleet.py", 0o666)],
)
def test_register_names_the_adapter_path_that_fails(repo, tmp_path, reply, tool_rc, target, mode):
    """#212: under umask 002 Git writes 664 files and 775 directories. Say which path and why; change nothing."""
    with_config(repo)
    marker = tmp_path / "adapter-ran"
    adapter = repo / ADAPTER_DIR / "pr-telemetry-fleet.py"
    adapter.write_text(f"open({str(marker)!r}, 'w').close()\n")
    (repo / target).chmod(mode)
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, **reply)), tool_rc)
    rc, out, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert (rc, out) == (1, "")
    assert err.splitlines()[-2:] == [
        "TELEMETRY|warn|register|adapter_path_invalid",
        f"TELEMETRY|detail|adapter_path_invalid|mode|{target}",
    ]
    assert not marker.exists()  # the preflight never runs an adapter that fails the path check
    assert (repo / target).stat().st_mode & 0o777 == mode  # no automatic repair


def test_preflight_skips_unverifiable_adapter(repo, tmp_path):
    with_config(repo)
    marker = tmp_path / "unexpected-run"
    adapter = repo / ADAPTER_DIR / "pr-telemetry-fleet.py"
    adapter.write_text(f"open({str(marker)!r}, 'w').close()\n")
    (adapter.parent / "broken.py").symlink_to("missing")
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, status="refused", reason="adapter_path_invalid")), 1)
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert rc == 1 and err.splitlines()[-1] == "TELEMETRY|detail|adapter_path_invalid|unknown|"
    assert not marker.exists()


def test_register_explains_the_locally_configured_adapter(repo, tmp_path):
    conf = with_config(repo)
    other = repo / "tools"
    other.mkdir(mode=0o700)
    (other / "fleet.py").write_text("")
    (other / "fleet.py").chmod(0o600)
    (other / "helper.py").write_text("")
    (other / "helper.py").chmod(0o620)
    conf.with_name("pr-telemetry.local.json").write_text('{"fleet_adapter": "tools/fleet.py"}\n')
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, status="refused", reason="adapter_path_invalid")), 1)
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert rc == 1 and err.splitlines()[-1] == "TELEMETRY|detail|adapter_path_invalid|mode|tools/helper.py"


@pytest.mark.parametrize(
    "config",
    [
        '{"config_version": 1, "fleet_adapter": "missing/fleet.py"}',
        '{"config_version": 1, "fleet_adapter": "../outside.py"}',
        '{"config_version": 1, "fleet_adapter": "/etc/passwd"}',
        '{"config_version": 1}',
        "not json",
        None,  # every path passes: pr-telemetry saw something else
    ],
)
def test_register_falls_back_when_the_path_is_unknown(repo, tmp_path, config):
    conf = with_config(repo)
    if config is not None:
        conf.write_text(config)
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, status="refused", reason="adapter_path_invalid")), 1)
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert rc == 1 and err.splitlines()[-2:] == [
        "TELEMETRY|warn|register|adapter_path_invalid",
        "TELEMETRY|detail|adapter_path_invalid|unknown|",
    ]


def test_register_detail_only_for_adapter_path_invalid(repo, tmp_path):
    with_config(repo)
    (repo / ADAPTER_DIR).chmod(0o775)
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, status="registered", state="active", reason=None)))
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert rc == 0 and "|detail|" not in err and err.splitlines()[-1] == "TELEMETRY|registered|active|"


def test_path_problem_reports_ownership(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(S))
    import aos_telemetry

    adapter = tmp_path / "fleet.py"
    adapter.write_text("")
    adapter.chmod(0o600)
    tmp_path.chmod(0o700)
    assert aos_telemetry.path_problem(adapter) is None
    monkeypatch.setattr(aos_telemetry.os, "getuid", lambda: os.stat(adapter).st_uid + 1)
    assert aos_telemetry.path_problem(adapter) == (adapter.resolve(), "owner")


def test_register_child_that_closes_stdout_and_hangs(repo, tmp_path):
    with_config(repo)
    tool = tmp_path / "hang"
    tool.write_text("#!/bin/sh\nexec >&-\nexec sleep 30\n")
    tool.chmod(0o700)
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert rc == 2 and "Traceback" not in err and "pr-telemetry unavailable" in err


def test_register_timeout(repo, tmp_path):
    with_config(repo)
    tool = tmp_path / "slow"
    tool.write_text("#!/bin/sh\nexec sleep 30\n")
    tool.chmod(0o700)
    rc, _, err = telemetry(repo, "register", AOS_TELEMETRY_BIN=str(tool))
    assert rc == 2 and "pr-telemetry unavailable" in err


@pytest.mark.parametrize(
    "out,rc",
    [
        ({"status": "partial"}, 0),
        ({"status": "unavailable", "reason": "no_data"}, 2),
        ({"status": "unavailable", "reason": "not_registered"}, 2),
        ({"status": "stale"}, 2),
    ],
)
def test_query(repo, tmp_path, out, rc):
    conf = with_config(repo)
    tool = fake_bin(tmp_path, json.dumps(dict(api_version=1, **out)))
    got, stdout, _ = telemetry(repo, "health", cwd=repo.parent / "wt-812", AOS_TELEMETRY_BIN=str(tool))
    assert got == rc
    assert (tool.parent / "argv").read_text().split() == ["--config", str(conf), "health"]
    if rc == 0:
        assert json.loads(stdout)["status"] == "partial"


def test_query_disabled(repo, tmp_path):
    (repo / ".aos-pr-skills/config/pr-skills.env").write_text("")
    assert telemetry(repo, "health")[0] == 1


LOCK_PROBE = """#!{python}
import json, os, sys
sys.path.insert(0, {scripts!r})
import aos_seatrec
fd = os.open({lock!r}, os.O_CREAT | os.O_RDWR, 0o644)
free = aos_seatrec._try_lock(fd)
print(json.dumps(dict(api_version=1, status="registered", state="active" if free else "skipped",
                      reason=None if free else "fleet lock held")))
"""


def test_fleet_init_keeps_its_result_when_registration_fails(repo, tmp_path):
    def init():
        return subprocess.run(
            [sys.executable, str(repo / ".agents/skills/pr-protocol/scripts/aos_seats.py"), "init", "example/widgets",
             "--alias", "build"],
            cwd=repo,
            env=base_env(AOS_TELEMETRY_BIN=str(tool)),
            capture_output=True,
            text=True,
            timeout=60,
        )

    tool = tmp_path / "missing" / "pr-telemetry"
    p = init()
    assert p.returncode == 0, p.stderr
    assert p.stdout.startswith("FLEET|f-") and len(p.stdout.splitlines()) == 1
    assert "TELEMETRY|warn|missing config" in p.stderr
    # Registration runs after the fleet lock is released.
    (state(repo) / "fleet.json").unlink()
    with_config(repo)
    tool = tmp_path / "probe"
    lock = str(state(repo) / "fleet.lock")
    tool.write_text(LOCK_PROBE.format(python=sys.executable, scripts=str(S), lock=lock))
    tool.chmod(0o700)
    p = init()
    assert p.returncode == 0 and p.stdout.startswith("FLEET|f-"), p.stderr
    assert "TELEMETRY|registered|active|" in p.stderr
