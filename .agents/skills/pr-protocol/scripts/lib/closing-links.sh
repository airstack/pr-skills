#!/usr/bin/env bash
# Does the forge still link every issue the PR body says it closes? Read just
# before the merge, so a link the forge dropped is restored or refused, never
# discovered as an issue left open after the merge.
#
#   usage: closing-links.sh <pr> <default-branch>
#   env:   CLOSING_LINKS_WAIT  seconds between re-reads after a re-save (default 3)
#
#   exit 0  every declared issue is linked (OK), linked after one re-save of
#           the body (OK ... after re-save), or the PR's base is not the
#           default branch, where GitHub links nothing (SKIP)
#   exit 1  MISSING: the body declares an issue the forge still does not link
#           after the re-save
#   exit 2  a read or the re-save failed
#
# A PULL REQUEST IS NEVER A CLOSING LINK. A body can name an earlier pull
# request after a closing keyword ("... fix #N" in mid-sentence). The forge
# lists only issues in `closingIssuesReferences`, so that number never links,
# and a re-save cannot change it. So a declared number the forge does not link
# is read once more (`issues/<n> .pull_request`), and a pull request is dropped
# before the re-save. An issue number stays: the forge DOES close an issue
# named after a keyword in mid-sentence (check-closing-intent.sh header).
#
# WHY THE LINK GOES MISSING. A stack's top PR targets the branch of the PR
# below it. When that one merges, the forge retargets the top PR to the
# default branch, and the retarget can drop the body's `Closes #N` from
# `closingIssuesReferences`. The PR then merges and the issue stays open (#27).
# A re-save of the same body restores the link, so the repair is that, once.
#
# The body is read the way check-closing-intent.sh reads it: inline code
# spans removed, a closing keyword before `#N`. That script is the full check
# (it reads the commit channel too, which needs a fetch); this one asks only
# the question a retarget breaks.
set -uo pipefail

PR="${1:?usage: closing-links.sh <pr> <default-branch>}"
DEFAULT="${2:?usage: closing-links.sh <pr> <default-branch>}"
WAIT="${CLOSING_LINKS_WAIT:-3}"
KEYS='\b(close[sd]?|fix(e[sd])?|resolve[sd]?):? *#[0-9]+'

TD="$(mktemp -d)" || { echo "closing-links: mktemp failed" >&2; exit 2; }
trap 'rm -rf "$TD"' EXIT

read_pr() {
  gh pr view "$PR" --json baseRefName,body,closingIssuesReferences >"$TD/pr" 2>"$TD/err" \
    || { echo "closing-links: cannot read PR #$PR: $(head -n 1 "$TD/err")" >&2; exit 2; }
}
forge_nums() { jq -r '.closingIssuesReferences[]?.number' "$TD/pr" | sort -un; }
missing() {  # declared numbers the forge does not link, space-joined
  local n out=""
  for n in $DECLARED; do
    printf '%s\n' "$LINKED" | grep -qx "$n" || out="${out:+$out }#$n"
  done
  printf '%s' "$out"
}

read_pr
BASE="$(jq -r '.baseRefName // ""' "$TD/pr")"
if [ "$BASE" != "$DEFAULT" ]; then
  echo "SKIP base=$BASE is not $DEFAULT: GitHub links no closing issue there"
  exit 0
fi
jq -r '.body // ""' "$TD/pr" >"$TD/body"
DECLARED="$(sed 's/`[^`]*`//g' "$TD/body" | grep -oiE "$KEYS" | grep -oE '[0-9]+' | sort -un | tr '\n' ' ')"
LINKED="$(forge_nums)"
MISSING="$(missing)"
if [ -n "$MISSING" ]; then
  # Read only the unlinked numbers: a linked one is an issue already.
  KEEP=""
  for n in $DECLARED; do
    if printf '%s\n' "$LINKED" | grep -qx "$n"; then KEEP="$KEEP$n "; continue; fi
    is_pr="$(gh api "repos/{owner}/{repo}/issues/$n" --jq '.pull_request != null' 2>"$TD/err")" \
      || { echo "closing-links: cannot read #$n: $(head -n 1 "$TD/err")" >&2; exit 2; }
    case "$is_pr" in
      true) echo "PR #$n is a pull request, not an issue: the forge never links it; not counted" ;;
      false) KEEP="$KEEP$n " ;;
      *) echo "closing-links: cannot tell if #$n is a pull request: '$is_pr'" >&2; exit 2 ;;
    esac
  done
  DECLARED="$KEEP"
  MISSING="$(missing)"
fi
if [ -z "$MISSING" ]; then
  echo "OK declared=[${DECLARED% }] linked=[$(echo $LINKED)]"
  exit 0
fi

echo "RESAVE the forge does not link $MISSING; re-saving the body once"
gh pr edit "$PR" --body-file "$TD/body" >/dev/null 2>"$TD/err" \
  || { echo "closing-links: cannot re-save PR #$PR's body: $(head -n 1 "$TD/err")" >&2; exit 2; }
for _ in 1 2 3; do
  sleep "$WAIT"
  read_pr
  LINKED="$(forge_nums)"
  MISSING="$(missing)"
  if [ -z "$MISSING" ]; then
    echo "OK declared=[${DECLARED% }] linked=[$(echo $LINKED)] after re-save"
    exit 0
  fi
done
echo "MISSING the body declares $MISSING; the forge does not link it after a re-save"
exit 1
