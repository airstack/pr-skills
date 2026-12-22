# Sourced by the release and test entry points before creating scratch files.
require_space() {
    for volume do
        df -Pk "$volume" | awk 'END {exit !($4 >= 5242880)}' || {
            echo "Need at least 5 GiB free on $volume" >&2
            exit 1
        }
    done
}
