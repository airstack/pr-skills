#!/usr/bin/env bash
# Read changed paths on stdin. Exit 0 when every path is documentation, 1 for full CI.
# Documentation: anything under docs/ (specs included), a Markdown file in the repo root, and LICENSE.
# No test reads these files. examples/ is not documentation: tests read it.
set -euo pipefail

seen=0
while IFS= read -r file; do
  [ -n "$file" ] || continue
  seen=1
  case "$file" in
    docs/*|LICENSE) ;;
    */*) exit 1 ;;
    *.md) ;;
    *) exit 1 ;;
  esac
done
[ "$seen" = 1 ]
