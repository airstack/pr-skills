#!/usr/bin/env bash
# Read changed paths on stdin. Exit 0 for documentation, 1 for full CI.
# Pass the Actions output file to request the small guide checks when needed.
set -euo pipefail

seen=0
guides=false
while IFS= read -r file; do
  [ -n "$file" ] || continue
  seen=1
  case "$file" in
    docs/*|CHANGELOG.md|MIGRATION.md|LICENSE|CLAUDE.md) ;;
    README.md|AGENTS.md|CONTRIBUTING.md) guides=true ;;
    *) exit 1 ;;
  esac
done
[ "$seen" = 1 ] || exit 1
if [ -n "${1:-}" ]; then
  echo "guides=$guides" >> "$1"
fi
