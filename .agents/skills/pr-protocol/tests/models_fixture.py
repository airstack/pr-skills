"""Fixture repos for aos-models.py, aos-setup.py and the loader's setup lines (#90).

A fixture checkout is a directory with a `.git` dir: the scripts find the primary checkout from it with no git call.
Each file is written the way `/pr-setup` and `/pr-setup-machine` would leave it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import aos_models  # noqa: E402

MODELS = SCRIPTS / "aos-models.py"
SETUP = SCRIPTS / "aos-setup.py"
LOADER = SCRIPTS / "aos-read-protocol.py"
CHECK_STATES = ("ok", "missing-machine", "broken", "missing-policy", "policy-changed", "stale", "degraded",
                "unknown-model", "compaction", "tools")  # fmt: skip


def iso(delta: timedelta = timedelta()) -> str:
    return (datetime.now(timezone.utc) + delta).strftime("%Y-%m-%dT%H:%M:%SZ")


# Example ids other than the shipped Claude ones: the fixture's own catalog layer names them.
POLICY = {
    "schema": 1,
    "allowProxy": False,
    "roles": {
        "implementer": {"models": ["claude-opus-5-5"], "need": "first", "effort": "medium", "via": ["grok", "claude"]},
        "review-reader": {"models": ["example-gemini", "claude-opus-5-5"], "need": "first", "effort": "high",
                          "differFrom": "implementer"},
        "security-slice": {"models": ["claude-opus-5-5", "example-gemini"], "need": "all", "effort": "high"},
        "merger": {"models": ["claude-sonnet-5-5"], "need": "first", "effort": "medium"},
    },
    "catalog": {"example-gemini": {"vendor": "google", "tier": "top"},
                "example-grok": {"vendor": "xai", "tier": "top"},
                "example-gpt": {"vendor": "openai", "tier": "top"}},
}  # fmt: skip


def machine(policy: dict | None = POLICY) -> dict:
    return {
        "schema": 1,
        "discoveredAt": iso(),
        "roleHashes": {r: aos_models.role_hash(policy, r) for r in aos_models.ROLES},
        "instances": {
            "grok": {"driver": "cursor", "tag": "native", "models": ["example-grok", "claude-opus-5-5", "example-gemini"]},
            "claudeAgent": {"driver": "claudeAgent", "tag": "native", "models": ["claude-opus-5-5", "claude-sonnet-5-5"]},
            "codex": {"driver": "codex", "tag": "proxy", "models": ["example-gpt"]},
        },
        "options": {
            "grok/example-gemini": {"reasoning_effort": "{effort}"},
            "claudeAgent/claude-opus-5-5": {"effort": "{effort}", "fastMode": False, "contextWindow": "300k"},
        },
        "harnessModels": {
            "grok": [{"model": "example-grok", "slug": "example-grok-{effort}", "efforts": ["low", "medium", "high"]},
                     {"model": "claude-opus-5-5", "slug": "opus-{effort}", "efforts": ["low", "high"]}],
            "claude": [{"model": "claude-opus-5-5"}, {"model": "claude-sonnet-5-5"}],
            "codex": [{"model": "example-gpt"}],
        },
    }  # fmt: skip


def repo(root: Path) -> Path:
    (root / ".git").mkdir(parents=True, exist_ok=True)
    (root / ".aos-pr-skills" / "config").mkdir(parents=True, exist_ok=True)
    return root


def write(root: Path, name: str, data: dict | str) -> Path:
    path = root / ".aos-pr-skills" / "config" / name
    path.write_text(data if isinstance(data, str) else json.dumps(data, indent=2))
    return path


def write_working(state: Path, data: dict) -> None:
    (state / "models").mkdir(parents=True, exist_ok=True)
    (state / "models" / "working.json").write_text(json.dumps(data))


def setup_state(root: Path, state: Path, check: str) -> None:
    """Leave the repo and state dir in one `aos-setup.py check` state."""
    repo(root)
    state.mkdir(parents=True, exist_ok=True)
    if check == "missing-policy":
        return
    write(root, "config.json", POLICY)
    if check == "missing-machine":
        return
    m = machine()
    if check == "broken":
        write(root, "config.local.json", "{not json")
        return
    if check == "policy-changed":
        m["roleHashes"]["implementer"] = "sha256:0000000000000000"
    if check == "stale":
        m["discoveredAt"] = iso(-timedelta(days=30))
    if check == "unknown-model":
        policy = json.loads(json.dumps(POLICY))
        policy["roles"]["merger"]["models"] = ["nonesuch-model"]
        write(root, "config.json", policy)
        m["roleHashes"] = {r: aos_models.role_hash(policy, r) for r in aos_models.ROLES}
    if check == "tools":  # #117: a repo tool whose run names no file
        write(root, "config.json", {**POLICY, "tools": {"test-reds": {"run": "scripts/nope.sh --all", "use": "x"}}})
    if check == "compaction":  # #115: the merger's model has a smaller window than the built-in compact point
        policy = json.loads(json.dumps(POLICY))
        policy["catalog"]["claude-sonnet-5-5"] = {"contextWindow": "100k"}
        write(root, "config.json", policy)
    if check == "degraded":
        write_working(state, {"failed": [{"instance": "grok", "model": "example-gemini", "class": "quota",
                                          "reason": "not included", "at": iso(), "until": iso(timedelta(hours=2))}]})
    write(root, "config.local.json", m)


def env(state: Path, harness: str = "claude", t3: bool = True, agent: str = "", **extra: str) -> dict:
    e = {k: v for k, v in os.environ.items()
         if k not in ("CLAUDECODE", "T3CODE_THREAD_ID", "AOS_AGENT", "AOS_SKILLS_DIR", "AOS_APPROVAL_UNTIL",
                      "AOS_QUOTA_RETRY", "AOS_MACHINE_STALE_DAYS")}  # fmt: skip
    e.update(AOS_DIR=str(state), AOS_RUNTIME=harness, AOS_T3="1" if t3 else "0", **extra)
    if agent:
        e["AOS_AGENT"] = agent
    return e


def run(script: Path, root: Path, state: Path, *args: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], cwd=root, capture_output=True, text=True,
                          env=env(state, **kw), timeout=60)  # fmt: skip
