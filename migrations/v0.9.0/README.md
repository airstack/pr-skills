# Switch from v0.8.5 to v0.9.0

Stop here. The old updater cannot install the paired runtime and skills.
Leave the existing installation intact. Use a separate checkout of the
released v0.9.0 tag and follow the [distribution transition](../../docs/transition.md).
For a fleet, first read the [stopped-fleet guide](../../docs/migration.md)
and preserve a verified private backup before changing any installation.

Start from v0.8.5 and switch to v0.9.0 first, even if a newer patch exists.
After verifying the transition, use the [paired updater](../../skills/pr-protocol/references/install.md)
for subsequent patches.
