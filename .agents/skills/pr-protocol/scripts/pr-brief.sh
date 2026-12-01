#!/usr/bin/env bash
# Extract one PR's brief into a file the dispatched agent reads in one call,
# so the PR body never has to be pasted through the dispatcher's context.
# Adapted from superpowers task-brief.
#
# Usage: pr-brief.sh <pr> [OUTFILE]
# Default OUTFILE: <workspace>/brief.md
set -euo pipefail

[ $# -ge 1 ] && [ $# -le 2 ] || { echo "usage: pr-brief.sh <pr> [OUTFILE]" >&2; exit 2; }
pr=$1

if [ $# -eq 2 ]; then out=$2
else out="$("$(cd "$(dirname "$0")" && pwd)/aos-workspace.sh" "$pr")/brief.md"; fi

gh pr view "$pr" --json number,title,body,headRefName,headRefOid,baseRefName,isDraft,labels \
  --template '# PR #{{.number}}: {{.title}}

branch: {{.headRefName}} @ {{.headRefOid}} (base {{.baseRefName}}, draft={{.isDraft}})
labels: {{range .labels}}{{.name}} {{end}}

Shared scratchpad: name your files uniquely (body-'"$pr"'-<agent>.md), never a generic name like body.md.
' > "$out"

# The file list is the reader's denominator, so it must be complete:
# `--json files` caps at 100 with no truncation signal; paginate instead.
{
  printf 'files: '
  gh api --paginate "repos/{owner}/{repo}/pulls/${pr}/files" --jq '.[].filename' | tr '\n' ' '
  printf '\n\n## Body\n\n'
  gh pr view "$pr" --json body --jq .body
} >> "$out"

[ -s "$out" ] || { echo "empty brief for PR ${pr}" >&2; exit 3; }
echo "wrote ${out}: $(wc -l < "$out" | tr -d ' ') lines"
