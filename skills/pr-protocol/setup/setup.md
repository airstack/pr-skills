# Configure this checkout

Use `.aos-pr-skills/aos` for `aos` in the primary checkout. Stay unbound.
For inspection, report gaps without changing files, enrollment or fleet state.

1. If the launcher is absent, follow [installation](install.md) from the approved release.
   Otherwise run `aos --operator setup doctor` and `aos --operator setup check`.
   For a Claude discovery warning, follow [link repair](install.md#restore-claude-skill-discovery).
2. Skip repository setup when shared policy is ready unless the user requested changes.
   Agree on role priorities and required reads before proposing changes to `.aos-pr-skills/config/config.json` through a PR.
3. Check [this machine](machine.md) even when the repository is ready.
   Report any missing roles and verify affected routes with `aos --operator setup check --role <role>`.
4. Only for an explicitly requested new fleet, confirm there is no existing state before running
   `aos --operator fleet init --repo <repo>`. Preserve unresolved work.

## Update an installation

For a requested update, review the release notes and migration instructions.
Preview `aos --operator setup update --from <directory>` with a prepared tagged release.
Apply only the approved digest with `--apply`. Recheck compatibility and plugins.
End old sessions for the scoped cutover. Start fresh sessions with the new role skills.
For later in-place updates, the director or user must tell continuing agents to reread their skills.
