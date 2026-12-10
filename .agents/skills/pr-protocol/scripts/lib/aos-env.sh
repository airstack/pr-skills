# shellcheck shell=bash
# aos-env.sh — sourced. aos_env_file <dir> prints the fleet config path: the file AOS_PR_SKILLS_ENV names;
# else .aos-pr-skills/config/pr-skills.env in <dir>'s checkout; else the same path in the primary checkout, so
# a file only the primary has reaches every worktree. aos_dir <dir> prints the fleet state dir: AOS_DIR
# (environment, then the config file), relative to the primary checkout or absolute; default
# .aos-pr-skills/state. Build every path into state from aos_dir, never literally (#86).
# aos_doc <dir> <AOS_DOC_KEY> prints the repo doc the key names: its value in the config file, else
# .aos-pr-skills/policy/<name>.md (AOS_DOC_AGENTS: AGENTS.md), as the skills render it (#87). It may end in
# #Section. Scripts name a repo doc through it, never literally.
# aos_env.py is the Python twin. Change both.
AOS_ENV_REL=.aos-pr-skills/config/pr-skills.env
AOS_STATE_REL=.aos-pr-skills/state

aos_env_file() {
  if [ -n "${AOS_PR_SKILLS_ENV:-}" ]; then
    printf '%s\n' "$AOS_PR_SKILLS_ENV"
    return 0
  fi
  local top common
  top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || top=.
  if [ ! -f "$top/$AOS_ENV_REL" ] \
    && common=$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) \
    && [ -f "${common%/*}/$AOS_ENV_REL" ]; then
    printf '%s\n' "${common%/*}/$AOS_ENV_REL"
    return 0
  fi
  printf '%s\n' "$top/$AOS_ENV_REL"
}

aos_dir() {
  local d="${AOS_DIR:-}" common
  [ -n "$d" ] || d=$(sed -n 's/^AOS_DIR="\(.*\)"$/\1/p' "$(aos_env_file "$1")" 2>/dev/null)
  d="${d:-$AOS_STATE_REL}"
  d="${d/#\~/$HOME}"
  case "$d" in
    /*) printf '%s\n' "$d" ;;
    *)
      common=$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || common="$PWD/.git"
      printf '%s\n' "${common%/*}/$d"
      ;;
  esac
}

# aos_identity: when AOS_AGENT or AOS_SKILL is unset, export it from this T3 thread's identity record
# (aos_seats.py identity, #103). No T3, no record or a broken read: both stay as they were, so the caller's own
# check for an unset one runs as before.
aos_identity() {
  [ -n "${AOS_AGENT:-}" ] && [ -n "${AOS_SKILL:-}" ] && return 0
  local line skill agent
  line=$(python3 "$(dirname "${BASH_SOURCE[0]}")/../aos_seats.py" identity 2>/dev/null) || return 0
  case "$line" in "IDENTITY|skill="*"|agent="*) ;; *) return 0 ;; esac
  skill=${line#IDENTITY|skill=}
  skill=${skill%%|agent=*}
  agent=${line#*|agent=}
  [ -n "${AOS_SKILL:-}" ] || export AOS_SKILL="$skill"
  [ -n "${AOS_AGENT:-}" ] || export AOS_AGENT="$agent"
}

aos_doc() {
  local v
  v=$(sed -n "s/^$2=\"\(.*\)\"\$/\1/p" "$(aos_env_file "$1")" 2>/dev/null | tail -n 1)
  if [ -z "$v" ]; then
    if [ "$2" = AOS_DOC_AGENTS ]; then
      v=AGENTS.md
    else
      v=".aos-pr-skills/policy/$(printf '%s' "${2#AOS_DOC_}" | tr 'A-Z_' 'a-z-').md"
    fi
  fi
  printf '%s\n' "$v"
}
