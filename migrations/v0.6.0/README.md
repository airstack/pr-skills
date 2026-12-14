<!-- installer-only -->
# Upgrade the installer from v0.5.x

The v0.5.x updater stops here because its source directory moved. Leave the fleet and lock in place.
No state conversion, pause or new seat is needed. From the consumer worktree, use the tagged updater once.

```sh
checkout=$(mktemp -d)
git clone --depth 1 --branch v0.6.0 https://github.com/airstack/pr-skills.git "$checkout"
skills=$(python3 "$checkout/scripts/layout.py" skills)
uv run --script "$skills/pr-protocol/scripts/aos-skills-update.py" run v0.6.0
```

Review the diff and verify the installed tag. Commit this update before continuing to later releases.
Resume ordinary updates with the installed tool. Do not run the old client's preview as a migration plan.
The first line of this file lets the new installer distinguish this notice from a state transition.
