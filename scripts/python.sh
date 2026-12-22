#!/bin/sh
# Print the absolute interpreter path for launchers and development scripts.
set -eu

python315() {
    [ -f "$1" ] && [ -x "$1" ] || return 1
    base=$("$1" -I -S -c '
import sys
if sys.version_info[:2] != (3, 15):
    sys.exit(1)
print(sys._base_executable or sys.executable)
') || return 1
    case "$base" in
        /*) [ -f "$base" ] && [ -x "$base" ] ;;
        *) return 1 ;;
    esac
}

if [ "${AOS_PYTHON+x}" ]; then
    case "$AOS_PYTHON" in
        /*) if python315 "$AOS_PYTHON"; then
                printf '%s\n' "$AOS_PYTHON"
                exit 0
            fi ;;
    esac
    echo "AOS_PYTHON must be an absolute path to Python 3.15" >&2
else
    for name in python3.15 python3; do
        path=$(command -v "$name") || continue
        if python315 "$path"; then
            printf '%s\n' "$base"
            exit 0
        fi
    done
    echo "Python 3.15 required. Install python3.15 or set AOS_PYTHON to its absolute path." >&2
fi
exit 1
