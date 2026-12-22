#!/bin/sh
# Rehearse install, upgrade and rollback of this checkout in a temporary consumer.
# Pass a consumer repository to clone. The default is an empty one. No remote writes or provider calls.
set -eu
source_dir=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
. "$source_dir/scripts/space.sh"
require_space "${TMPDIR:-/tmp}"
work=$(cd "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$work"' EXIT
git clone -q --no-local --single-branch --no-tags "$source_dir" "$work/distribution"
git -C "$work/distribution" tag v0.10.0-rehearsal.1
git -C "$work/distribution" tag v0.10.0-rehearsal.2
if [ $# -gt 0 ]; then
    git clone -q "$1" "$work/consumer"
else
    git init -q "$work/consumer"
fi
cd "$work/consumer"
git config user.name Rehearsal
git config user.email rehearsal@example.invalid
git config core.hooksPath /dev/null
export AIRSTACK_AOS_HOME="$work/home"
unset CLAUDE_CODE_SESSION_ID CLAUDE_CODE_AGENT_ID CLAUDE_CODE_CHILD_SESSION T3CODE_THREAD_ID T3CODE_RELATIONSHIP_TO_PARENT
install="$work/distribution/scripts/install.sh"
# Route the normal release fetch to the second disposable tag.
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="url.file://$work/distribution.insteadOf"
export GIT_CONFIG_VALUE_0=https://github.com/airstack/pr-skills.git

"$install" . v0.10.0-rehearsal.1
.aos/aos project init --id rehearsal --name Rehearsal --alias dev
git add .gitignore .agents/skills .claude/skills
git add -f .aos/config/project.jsonc .aos/config/runtime.jsonc
git commit -qm "Install rehearsal release"
printf '%s\n' '{}' > .aos/config/runtime.local.jsonc
test ! -e .aos/runtime
test -f "$AIRSTACK_AOS_HOME/cli/0.10.0-rehearsal.1/lib/aos/host/__pycache__/cli.cpython-315.pyc"
.aos/aos setup update v0.10.0-rehearsal.2
git commit -qm "Move pin" .aos/config/project.jsonc
test "$(.aos/aos --version)" = "aos v0.10.0-rehearsal.2"
.aos/aos setup list | grep -F '0.10.0-rehearsal.2 · rehearsal'
python=$("$source_dir/scripts/python.sh")
"$python" - <<'PYTHON'
import json
import statistics
import subprocess
import time


def probe():
    samples = []
    for _ in range(10):
        start = time.monotonic()
        data = subprocess.check_output([".aos/aos", "config", "--json"])
        samples.append(round(1000 * (time.monotonic() - start), 2))
        if json.loads(data)["result"]["project"]["id"] != "rehearsal":
            raise RuntimeError("Wrong project")
    print(f"Installed .aos/aos cold config (ms) median={statistics.median(samples):.2f} max={max(samples)} samples={samples}")


if __name__ == "__main__":
    probe()
PYTHON
export CODEX_THREAD_ID=director
.aos/aos seat start director
assignment=$(.aos/aos board assign issue:1 --role owner --brief "Check release")
id=$(printf '%s\n' "$assignment" | awk '{print $3}')
export CODEX_THREAD_ID=owner
.aos/aos seat start owner --assignment "$id"
.aos/aos inbox send issue:1 "Rehearsal complete" --local
.aos/aos report board:main > "$work/report"
grep -F "$id" "$work/report"
.aos/aos inbox read issue:1 | grep -F "Rehearsal complete"
git revert --no-edit HEAD
.aos/aos setup update 0.10.0-rehearsal.1
test "$(.aos/aos --version)" = "aos v0.10.0-rehearsal.1"
.aos/aos setup list | grep -F '0.10.0-rehearsal.1 · rehearsal'
.aos/aos inbox read issue:1 | grep -F "Rehearsal complete"
test -f .aos/config/runtime.local.jsonc
test -f "$AIRSTACK_AOS_HOME/projects/rehearsal/state/state.sqlite"
echo "Rollback verified by reverting the pin and updating the launcher after fleet writes"
