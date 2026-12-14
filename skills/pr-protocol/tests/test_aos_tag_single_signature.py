"""`aos-tag.sh` posts exactly one visible signature line.

An author's body can already end with its own signature — pr-protocol/SKILL.md
says the signature is the comment's last visible line, which reads as an
instruction to write it. The script owns that line and must strip any
self-written copy before appending its own, or the two land side by side.
"""
import os
import stat
import subprocess
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "aos-tag.sh"

AGENT = "s-test"

# Emulates just enough of `gh` for aos-tag.sh's two calls: `repo view` (name
# resolution) and `api` (post, then read the posted body back by id). The
# posted body is captured to FAKE_GH_STORE so the test can inspect exactly
# what the script assembled, without touching the real forge.
_FAKE_GH = """#!/usr/bin/env bash
set -euo pipefail
if [ "$1" = issue ]; then
  if [ "$2" = list ]; then echo '[{"number":7,"createdAt":"now"}]'
  else echo '{"number":7,"body":"heartbeat\\n<!-- aos fleet=f-test primary=build epoch=1 schema=1 -->"}'; fi
  exit 0
fi
if [ -n "${FAKE_GH_HINT:-}" ]; then echo "hint: if you need to wait, use this instead of polling:" >&2; fi
if [ "$1" = "repo" ] && [ "$2" = "view" ]; then
  echo "example/example"
  exit 0
fi
if [ "$1" = "api" ]; then
  shift
  posting=0
  for a in "$@"; do
    if [ "$a" = "-F" ]; then posting=1; fi
  done
  if [ "$posting" = "1" ]; then
    cat > "$FAKE_GH_STORE"
    echo "1"
  else
    cat "$FAKE_GH_STORE"
  fi
  exit 0
fi
exit 1
"""


def _run_aos_tag(tmp_path, body_text, hint=False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_gh = bin_dir / "gh"
    fake_gh.write_text(_FAKE_GH)
    fake_gh.chmod(fake_gh.stat().st_mode | stat.S_IEXEC)

    body_file = tmp_path / "body.txt"
    body_file.write_text(body_text)
    store = tmp_path / "posted-body.txt"

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["FAKE_GH_STORE"] = str(store)
    env["AOS_AGENT"] = AGENT
    env["AOS_SKILL"] = "pr-review-owner"
    env["FAKE_GH_HINT"] = "1" if hint else ""

    from seat_fixture import bind
    bind(env,tmp_path)
    proc = subprocess.run(
        ["bash", str(SCRIPT), "1", "review-claim", "--body-file", str(body_file)],
        env=env, capture_output=True, text=True, cwd=tmp_path)
    assert proc.returncode == 0, (
        f"aos-tag.sh exited {proc.returncode}\nstdout: {proc.stdout}\n"
        f"stderr: {proc.stderr}")
    assert proc.stdout == "1\n", proc.stdout
    return store.read_text()


def test_text_that_looks_like_an_id_is_preserved(tmp_path):
    body = "Owning this review.\n\n" + AGENT + "\n\n" + AGENT + "\n"
    posted = _run_aos_tag(tmp_path, body)
    assert body in posted
    assert posted.count("<!-- @aos-sig -->")==1


def test_a_gh_hint_on_stderr_is_not_read_as_the_comment_id(tmp_path):
    posted = _run_aos_tag(tmp_path, "Owning this review.\n", hint=True)
    assert posted.splitlines()[-1] == "<!-- @aos-sig -->s-test pr-review-owner | opus:high @box1<!-- @aos-sig-end -->"
