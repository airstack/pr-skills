#!/usr/bin/env bash
# Decide if a PR is docs only, so CI can skip lint and tests (.github/workflows/ci.yml).
# Reads the changed file names on stdin, one per line.
# Exit 0: docs only, skip. Exit 1: run CI. An empty list runs CI.
# Docs only means every file is under docs/. Root Markdown files (README.md, AGENTS.md,
# CHANGELOG.md, MIGRATION.md, CONTRIBUTING.md) are not docs only: tests read them.
# A spec that a test reads is not docs only either (test_doc_tokens.py).
set -euo pipefail

TESTED=(
  "docs/specs/2026-12-09-repo-config-and-runtime-layers.md"
)

seen=0
while IFS= read -r f; do
  [ -n "$f" ] || continue
  seen=1
  case "$f" in
    docs/*) ;;
    *) echo "ci-docs-only: code: $f"; exit 1 ;;
  esac
  for t in "${TESTED[@]}"; do
    if [ "$f" = "$t" ]; then
      echo "ci-docs-only: tested doc: $f"
      exit 1
    fi
  done
done
if [ "$seen" -eq 0 ]; then
  echo "ci-docs-only: no files: run CI"
  exit 1
fi
echo "ci-docs-only: docs only: skip CI"
