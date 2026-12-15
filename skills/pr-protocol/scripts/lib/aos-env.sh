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
  common=$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || common="$PWD/.git"
  [ -n "$d" ] || d=$(sed -n 's/^AOS_DIR="\(.*\)"$/\1/p' "${common%/*}/.aos-pr-skills/config/pr-skills.local.env" 2>/dev/null || true)
  [ -n "$d" ] || d=$(sed -n 's/^AOS_DIR="\(.*\)"$/\1/p' "$(aos_env_file "$1")" 2>/dev/null)
  d="${d:-$AOS_STATE_REL}"
  if [[ "$d" =~ ^[a-zA-Z][a-zA-Z0-9+.-]+: ]]; then echo "AOS_DIR requires a local filesystem" >&2; return 2; fi
  d="${d/#\~/$HOME}"
  case "$d" in
    /*) printf '%s\n' "$d" ;;
    *)
      common=$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || common="$PWD/.git"
      printf '%s\n' "${common%/*}/$d"
      ;;
  esac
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

# aos_setting <KEY> [DEFAULT] prints a setting for the checkout the caller sits in: a nonempty environment value,
# else the local file, else the shared file (a key present in a file wins even when empty), else DEFAULT.
# aos_env.setting is the Python twin.
aos_setting() {
  local key="$1" common file
  if [ -n "${!key:-}" ]; then
    printf '%s\n' "${!key}"
    return 0
  fi
  common=$(git -C "$PWD" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || common="$PWD/.git"
  for file in "${common%/*}/.aos-pr-skills/config/pr-skills.local.env" "$(aos_env_file "$PWD")"; do
    if [ -f "$file" ] && grep -q "^$key=\"[^\"]*\"\$" "$file"; then
      sed -n "s/^$key=\"\([^\"]*\)\"\$/\1/p" "$file" | tail -n 1
      return 0
    fi
  done
  printf '%s\n' "${2:-}"
}

# aos_telemetry_mode prints shadow or off (#165). Empty or off is off. Any other value is off and warns once per
# process, as aos_env.telemetry_mode does.
AOS_TELEMETRY_WARNED=""
aos_telemetry_mode() {
  local v key
  for key in AOS_TELEMETRY_CONFIG AOS_TELEMETRY_API; do
    if [ -n "$(aos_setting "$key")" ] && [[ "$AOS_TELEMETRY_WARNED" != *"|$key|"* ]]; then
      printf 'TELEMETRY|warn|removed setting|%s\n' "$key" >&2
      AOS_TELEMETRY_WARNED="$AOS_TELEMETRY_WARNED|$key|"
    fi
  done
  v=$(aos_setting AOS_TELEMETRY)
  case "$v" in
    shadow) printf 'shadow\n' ;;
    "" | off) printf 'off\n' ;;
    *)
      if [[ "$AOS_TELEMETRY_WARNED" != *"|mode|"* ]]; then
        printf 'TELEMETRY|warn|unknown mode|%s\n' "$v" >&2
        AOS_TELEMETRY_WARNED="$AOS_TELEMETRY_WARNED|mode|"
      fi
      printf 'off\n'
      ;;
  esac
}
