"""`aos-tag.sh` posts exactly one visible signature line.

An author's body can already end with its own signature — pr-protocol/SKILL.md
says the signature is the comment's last visible line, which reads as an
instruction to write it. The script owns that line and must strip any
self-written copy before appending its own, or the two land side by side.
"""
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "aos-tag.sh"
sys.path.insert(0, str(SKILL / "scripts"))
import aos_tags  # noqa: E402
import aos_tags_v1  # noqa: E402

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


def _run_aos_tag(tmp_path, body_text, hint=False, agent=AGENT, signature=None):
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
    env["AOS_AGENT"] = agent
    env.pop("AOS_SIGNATURE", None)
    if signature is not None:
        env["AOS_SIGNATURE"] = signature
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
    assert posted.splitlines()[-1] == "<!-- @aos-sig -->s-test pr-review-owner | opus:high · box1<!-- @aos-sig-end -->"


FULL = "s-f7010160" + "0123456789abcdef"


def test_default_footer_shows_a_short_generated_id_and_no_mention(tmp_path):
    """The footer shows s- plus eight hex characters; the action tag keeps the full ID (#224)."""
    posted = _run_aos_tag(tmp_path, "Owning this review.\n", agent=FULL)
    lines = posted.splitlines()
    assert lines[-1] == "<!-- @aos-sig -->s-f7010160 pr-review-owner | opus:high · box1<!-- @aos-sig-end -->"
    assert f" agent={FULL} " in posted
    assert "@box1" not in posted
    assert aos_tags.clean(posted).rstrip().endswith("Owning this review.")


def test_custom_template_keeps_the_full_id(tmp_path):
    posted = _run_aos_tag(tmp_path, "Owning this review.\n", agent=FULL, signature="{AGENT_ID} @{MACHINE}")
    assert posted.splitlines()[-1] == f"<!-- @aos-sig -->{FULL} @box1<!-- @aos-sig-end -->"


def test_empty_template_still_hides_the_footer(tmp_path):
    posted = _run_aos_tag(tmp_path, "Owning this review.\n", agent=FULL, signature="")
    assert "@aos-sig" not in posted
    assert f" agent={FULL} " in posted


def test_legacy_and_unusual_ids_render_unchanged():
    for sid in ("s-test", "s-f7010160", "s-F70101600123456789ABCDEF", "s-f70101600123456789abcdef00", "hist-" + "a" * 24):
        assert aos_tags.short(sid) == sid
    assert aos_tags.short(FULL) == "s-f7010160"


def test_short_ids_never_resolve_a_seat():
    """Two seats share a display prefix. Attribution uses only the full ID (#224)."""
    a, b = "s-f7010160" + "a" * 16, "s-f7010160" + "b" * 16
    run = dict(model="opus", effort="high", alias="box1", harness="t3", version="v0.7.3")
    seats = {sid: dict(id=sid, skill="pr-review-owner", lane=None) for sid in (a, b)}
    data = dict(seats=seats, history={})
    assert aos_tags.footer(seats[a], run, aos_tags.DEFAULT) == aos_tags.footer(seats[b], run, aos_tags.DEFAULT)
    body = f"<!-- @aos action=review-claim skill=pr-review-owner agent={b} v=2 -->\nok"
    assert f"agent={b} " in aos_tags.normalize(body, data)
    with pytest.raises(aos_tags_v1.Malformed):
        aos_tags.normalize(body.replace(b, "s-f7010160"), data)
