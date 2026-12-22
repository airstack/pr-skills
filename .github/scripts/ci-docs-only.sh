#!/usr/bin/env bash
# Read changed paths on stdin. Exit 0 when every path is documentation, 1 for the full suite.
# Documentation: anything under docs/, a Markdown file in the repo root, and LICENSE.
# tests.test_docs and tests.test_ci_evidence read these files. CI runs them for such a change.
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
