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
  local top primary
  top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || top=.
  if [ ! -f "$top/$AOS_ENV_REL" ] && [ "$top" != . ]; then
    primary=$(aos_primary_root "$1") || return $?
    if [ -f "$primary/$AOS_ENV_REL" ]; then top=$primary; fi
  fi
  printf '%s\n' "$top/$AOS_ENV_REL"
}

aos_dir() {
  local d="${AOS_DIR:-}" primary file
  primary=$(aos_primary_root "$1") || { [ "$?" -eq 1 ] || return 2; primary=$PWD; }
  [ -n "$d" ] || d=$(sed -n 's/^AOS_DIR="\(.*\)"$/\1/p' "$primary/.aos-pr-skills/config/pr-skills.local.env" 2>/dev/null || true)
  if [ -z "$d" ]; then
    file=$(aos_env_file "$1") || return $?
    d=$(sed -n 's/^AOS_DIR="\(.*\)"$/\1/p' "$file" 2>/dev/null || true)
  fi
  d="${d:-$AOS_STATE_REL}"
  if [[ "$d" =~ ^[a-zA-Z][a-zA-Z0-9+.-]+: ]]; then echo "AOS_DIR requires a local filesystem" >&2; return 2; fi
  d="${d/#\~/$HOME}"
  case "$d" in
    /*) printf '%s\n' "$d" ;;
    *) printf '%s\n' "$primary/$d" ;;
  esac
}

aos_doc() {
  local v file
  file=$(aos_env_file "$1") || return $?
  v=$(sed -n "s/^$2=\"\(.*\)\"\$/\1/p" "$file" 2>/dev/null | tail -n 1)
  if [ -z "$v" ]; then
    if [ "$2" = AOS_DOC_AGENTS ]; then
      v=AGENTS.md
    else
      v=".aos-pr-skills/policy/$(printf '%s' "${2#AOS_DOC_}" | tr 'A-Z_' 'a-z-').md"
    fi
  fi
  printf '%s\n' "$v"
}

# Exit 1 outside a checkout, 2 if a linked checkout cannot identify its primary.
aos_primary_root() {
  local paths top gd common marker primary back
  paths=$(git -C "$1" rev-parse --show-toplevel --absolute-git-dir --path-format=absolute --git-common-dir 2>/dev/null) || return 1
  top=${paths%%$'\n'*}
  paths=${paths#*$'\n'}
  gd=${paths%%$'\n'*}
  common=${paths#*$'\n'}
  marker="$common/pr-skills-primary"
  if [ "$gd" = "$common" ]; then
    printf '%s\n' "$top"
  # A bare repository has no primary. Keep using its parent for shared files.
  elif [ ! -e "$marker" ] && [ ! -L "$marker" ] && {
    [[ "$common" = */.git ]] || [ "$(git config --file "$common/config" --bool core.bare 2>/dev/null)" = true ]
  }; then
    printf '%s\n' "${common%/*}"
  # Read through EOF, rejecting NUL and allowing just one optional final newline.
  elif [ -f "$marker" ] && [ ! -L "$marker" ] \
    && ! IFS= read -r -d '' primary < "$marker" \
    && [[ "$primary" = /* && "${primary%$'\n'}" != *$'\n'* && "$primary" != *$'\r'* ]] \
    && primary=${primary%$'\n'} \
    && [ -f "$primary/.git" ] && [ ! -L "$primary/.git" ] \
    && back=$(git rev-parse --resolve-git-dir "$primary/.git" 2>/dev/null) && [ "$back" -ef "$common" ]; then
    (cd -P -- "$primary" && pwd -P)
  else
    echo "Missing or invalid $marker. Record the primary checkout per the install guide." >&2
    return 2
  fi
}

# aos_setting_file <KEY> prints KEY's value from the local file, else the shared file, and fails when neither file
# has the key. A key that is present wins even when empty.
aos_setting_file() {
  local key="$1" file root
  local -a files=()
  if root=$(aos_primary_root "$PWD"); then
    files+=("$root/.aos-pr-skills/config/pr-skills.local.env")
  elif [ "$?" -eq 2 ]; then
    return 2
  fi
  file=$(aos_env_file "$PWD") || return $?
  files+=("$file")
  for file in "${files[@]}"; do
    if [ -f "$file" ] && grep -q "^$key=\"[^\"]*\"\$" "$file"; then
      sed -n "s/^$key=\"\([^\"]*\)\"\$/\1/p" "$file" | tail -n 1
      return 0
    fi
  done
  return 1
}

# aos_setting <KEY> [DEFAULT] prints a setting for the checkout the caller sits in: a nonempty environment value,
# else the files (aos_setting_file), else DEFAULT. aos_env.setting is the Python twin.
aos_setting() {
  local key="$1"
  if [ -n "${!key:-}" ]; then
    printf '%s\n' "${!key}"
    return 0
  fi
  aos_setting_file "$key" && return 0
  [ "$?" -eq 1 ] || return 2
  printf '%s\n' "${2:-}"
}

# aos_telemetry_mode prints shadow or off (#165). Empty or off is off. Any other value is off and warns once per
# process, as aos_env.telemetry_mode does.
AOS_TELEMETRY_WARNED=""
aos_telemetry_mode() {
  local v key
  for key in AOS_TELEMETRY_CONFIG AOS_TELEMETRY_API; do
    if { [ -n "${!key:-}" ] || aos_setting_file "$key" >/dev/null; } && [[ "$AOS_TELEMETRY_WARNED" != *"|$key|"* ]]; then
      printf 'TELEMETRY|warn|removed setting|%s\n' "$key" >&2
      AOS_TELEMETRY_WARNED="$AOS_TELEMETRY_WARNED|$key|"
    fi
  done
  v=$(aos_setting AOS_TELEMETRY) || return $?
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
