#!/usr/bin/env bash
# release-notes.sh <tag> [repo]: print the GitHub release notes for one v* tag.
# The notes are the tag message (the release note, AGENTS.md), then every
# non-merge commit since the previous v* tag, then a compare link.
# Used by .github/workflows/release.yml, and by hand to fill in old tags.
set -euo pipefail
tag="${1:?usage: release-notes.sh <tag> [owner/repo]}"
repo="${2:-${GITHUB_REPOSITORY:-}}"
[ "$(git cat-file -t "refs/tags/$tag")" = "tag" ] || { echo "release-notes: $tag is not an annotated tag" >&2; exit 1; }
prev="$(git describe --tags --abbrev=0 --match 'v*' "$tag^" 2>/dev/null || true)"

# $(...) drops the message's trailing blank lines.
printf '%s\n' "$(git tag -l --format='%(contents)' "$tag" | sed '/-----BEGIN PGP SIGNATURE-----/,$d')"
echo
if [ -n "$prev" ]; then
  echo "## Commits since $prev"
  range="$prev..$tag"
else
  echo "## Commits"
  range="$tag"
fi
echo
git log --no-merges --reverse --format='- %h %s' "$range"
if [ -n "$prev" ] && [ -n "$repo" ]; then
  echo
  echo "**Full diff:** https://github.com/$repo/compare/$prev...$tag"
fi
