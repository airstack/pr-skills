#!/usr/bin/env bash
# A fixture can resolve state from its working directory or from the script location.
# Keep both outside the checkout. Copy tracked inputs only, never machine settings.
set -euo pipefail
tmp=$(mktemp -d /tmp/pr-skills.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
git init -q "$tmp/repo"
# Keep the consumer name check meaningful without copying remote credentials.
if origin=$(git remote get-url origin 2>/dev/null); then
  slug=$(printf '%s' "$origin" | sed -E 's/[?#].*//;s|.*/([^/]+/[^/]+)$|\1|;s/.*://')
  git -C "$tmp/repo" remote add origin "https://example.invalid/$slug"
fi
# Pass additional tracked policy docs before -- and the complete pytest command after it.
docs=()
while [ "$#" -gt 0 ] && [ "$1" != -- ]; do docs+=("$1"); shift; done
[ "$#" -ge 2 ] || { echo "usage: test-skills.sh [docs ...] -- <pytest command>" >&2; exit 2; }
shift
git ls-files -z -- '.agents/skills/pr-*' .aos-pr-skills/aos .aos-pr-skills/config/pr-skills.{lock,env} .aos-pr-skills/config/config.json .aos-pr-skills/policy ${docs[@]+"${docs[@]}"} |
  tar -cf - --null -T - | tar -xf - -C "$tmp/repo"
unset AOS_CLI_SHADOW _AOS_SHADOW_CALL _AOS_SHADOW_EXEC
unset AOS_DIR AOS_SKILLS_LOCK AOS_BOARD_HOME AOS_EXECUTION AOS_AGENT AOS_SKILL
unset T3CODE_HOME CODEX_THREAD_ID CODEX_SESSION_ID T3CODE_THREAD_ID CLAUDE_CODE_SESSION_ID CLAUDECODE
unset AOS_PR_SKILLS_ENV AOS_SEATS_DIR AOS_RUNTIME AOS_T3 AOS_REPORTS_DIR AOS_SUBAGENT_ID
mkdir "$tmp/run"
cd "$tmp/run"
PYTHONDONTWRITEBYTECODE=1 "$@" "$tmp/repo"/.agents/skills/pr-*/tests/
