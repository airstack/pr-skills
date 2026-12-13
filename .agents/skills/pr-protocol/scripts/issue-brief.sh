#!/usr/bin/env bash
# Extract one issue's brief — body AND all comments — into a file the working
# agent reads in one call. `gh issue view "$n" --json number,title,state,labels,body,comments | python3 "$(dirname "$0")/aos_tags.py" brief > "$out"
[ -s "$out" ] || { echo "empty brief for issue ${n}" >&2; exit 3; }
echo "wrote ${out}: $(wc -l < "$out" | tr -d ' ') lines"
