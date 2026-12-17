# Upgrade to v0.9

For v0.8.5 use the [distribution transition](../docs/transition.md) and
[stopped-fleet guide](../docs/migration.md). For an earlier release,
first follow the [v0.8.5 upgrade index](https://github.com/airstack/pr-skills/blob/v0.8.5/migrations/README.md).
For a later v0.9 patch use the [paired updater](../skills/pr-protocol/references/install.md).

## Historical instructions through v0.8.5

# Upgrade index (#168)

Use a temporary checkout of each target tag. Review its instructions and customize a private copy if needed.
Each directory covers one transition. Only the skills tree goes into a consumer. A fresh install initializes
current state directly. Preserve the backup and audit evidence outside the working tree.

- Through v0.4.0 use the old tagged updater. Start a v0.1.x installation with the v0.4.0 bootstrap.
  Finish its repo and machine steps. Commit a clean v0.4.0 baseline.
- [v0.5.0](v0.5.0/README.md) requires that baseline. Install and verify v0.5.0 before any later update.
- [v0.6.0](v0.6.0/README.md) upgrades the installer once. No fleet state changes.
- For v0.8.0, active fleets follow the [drain and fresh-seat cutover](../docs/fleet-cutover.md).
- For the first install with the launcher, use the target tag's updater from a
  temporary checkout. Follow [Update the skills](../skills/pr-protocol/references/install.md#update-the-skills).
  The launcher needs no fleet state migration.
- From v0.6.0 onward, use `python3 scripts/layout.py migrations` in each tagged checkout.
  Find the version directory under the returned path. Use the same command with `skills` for the source bundle.
- For later releases visit required transitions in numeric order. Skip tags without a transition. Only install
  intermediate skills where instructed. Verify each transition before proceeding. Retired tools remain at their tag.

Keep the state schema, action format, board schema and installed tag independent. Add tests here for each step.
