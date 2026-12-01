#!/usr/bin/env bash
# stack-check.sh <pr>... — check a stack of PRs, bottom to top, and name the next PR that must merge its base.
#
# A stack is a chain of PRs, each based on the branch of the PR below it. Run it from a checkout of the repo
# after a lower PR moves (a push, a fix round, a merge of its own base).
#
# Output, one line per PR, then one NEXT line:
#   STACK|<pr>|base=<branch>|contains_lower=yes|no|-   (`-` on the bottom PR)
#   NEXT|<pr>|merge=<branch>                            the lowest PR whose head lacks the PR below it
#   NEXT|none                                           every PR holds the one below it
# Errors (exit 2, no NEXT line): ERROR|usage, ERROR|not-open|pr=<n> state=<s>,
#   ERROR|base-mismatch|pr=<n> base=<b> lower_head=<h>, ERROR|gh|..., ERROR|fetch|...
# Exit: 0 current; 1 a NEXT line names a PR; 2 an error.
set -uo pipefail

err() { printf 'ERROR|%s\n' "$*"; exit 2; }

[ "$#" -ge 2 ] || err "usage|stack-check.sh <bottom-pr> <pr>... <top-pr> (two or more, bottom first)"
for n in "$@"; do
  [[ "$n" =~ ^[0-9]+$ ]] || err "usage|not a PR number: $n"
done

declare -a BASE HEAD OID
i=0
for n in "$@"; do
  json="$(gh pr view "$n" --json number,state,baseRefName,headRefName,headRefOid 2>&1)" \
    || err "gh|pr=$n $(head -n 1 <<<"$json")"
  st="$(jq -r .state <<<"$json")"
  [ "$st" = "OPEN" ] || err "not-open|pr=$n state=$st"
  BASE[i]="$(jq -r .baseRefName <<<"$json")"
  HEAD[i]="$(jq -r .headRefName <<<"$json")"
  OID[i]="$(jq -r .headRefOid <<<"$json")"
  # A private ref namespace: a fetch here never moves a branch the caller has checked out.
  git fetch -q origin "+refs/pull/$n/head:refs/aos/stack/$n" 2>/dev/null \
    || err "fetch|pr=$n ref=refs/pull/$n/head"
  git cat-file -e "${OID[i]}^{commit}" 2>/dev/null || err "fetch|pr=$n oid=${OID[i]} missing after fetch"
  if [ "$i" -gt 0 ] && [ "${BASE[i]}" != "${HEAD[i-1]}" ]; then
    err "base-mismatch|pr=$n base=${BASE[i]} lower_head=${HEAD[i-1]}"
  fi
  i=$((i + 1))
done

next=""
i=0
for n in "$@"; do
  if [ "$i" -eq 0 ]; then
    c="-"
  elif git merge-base --is-ancestor "${OID[i-1]}" "${OID[i]}"; then
    c="yes"
  else
    c="no"
    [ -n "$next" ] || next="NEXT|$n|merge=${BASE[i]}"
  fi
  printf 'STACK|%s|base=%s|contains_lower=%s\n' "$n" "${BASE[i]}" "$c"
  i=$((i + 1))
done

if [ -n "$next" ]; then
  printf '%s\n' "$next"
  exit 1
fi
printf 'NEXT|none\n'
