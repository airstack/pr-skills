#!/usr/bin/env bash
# release-notes.sh <tag> [repo]: print the GitHub release notes for one v* tag.
# The notes are the tag's section of CHANGELOG.md at the tag (docs/DEVELOPMENT.md, "Release", #88), then every non-merge
# commit since the previous v* tag, then a compare link. The tag message stays a one-line summary; it is not used.
# Exit 1 when the tag is not annotated, when CHANGELOG.md at the tag has no `## <tag>` section with a body, or
# when its heading still says `unreleased`.
# Used by .github/workflows/release.yml. Tags before v0.2.0 have no CHANGELOG.md, so it refuses them.
set -euo pipefail
tag="${1:?usage: release-notes.sh <tag> [owner/repo]}"
repo="${2:-${GITHUB_REPOSITORY:-}}"
[ "$(git cat-file -t "refs/tags/$tag" 2>/dev/null)" = "tag" ] || { echo "release-notes: $tag is not an annotated tag" >&2; exit 1; }
prev="$(git describe --tags --abbrev=0 --match 'v*' "$tag^" 2>/dev/null || true)"

changelog="$(git show "$tag:CHANGELOG.md" 2>/dev/null)" || { echo "release-notes: $tag has no CHANGELOG.md" >&2; exit 1; }
# The section runs from its `## <tag>` heading (alone, or followed by a space and a date) to the next `## ` heading.
# $(...) drops the trailing blank lines; the sed drops the leading ones.
section="$(printf '%s\n' "$changelog" | awk -v tag="$tag" '
  /^## / { if (on) exit; if ($0 == "## " tag || index($0, "## " tag " ") == 1) { on = 1; next } }
  on { print }
' | sed '/./,$!d')"
[ -n "$section" ] || { echo "release-notes: CHANGELOG.md at $tag has no \"## $tag\" section" >&2; exit 1; }
heading="$(printf '%s\n' "$changelog" | awk -v tag="$tag" '$0 == "## " tag || index($0, "## " tag " ") == 1 { print; exit }')"
case "$heading" in
  *unreleased*) echo "release-notes: the \"## $tag\" heading still says unreleased: write the tag date" >&2; exit 1 ;;
esac

printf '%s\n' "$section"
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
