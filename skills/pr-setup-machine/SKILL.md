---
name: pr-setup-machine
description: Use to check local host registration and available model routes for an operator.
---

# Setup Machine

From the checkout root, use `.aos-pr-skills/aos` wherever these instructions say `aos`.

1. In an unbound operator session, inspect `aos --operator machine inspect`. Enroll a new approved host with `aos --operator machine enroll`.
2. Check the primary checkout's `.aos-pr-skills/config/config.local.json` against local availability. Keep machine inventory private and untracked.
   Update only with owner authorization. Never store credentials or silently substitute models.
3. Run `aos --operator setup check`. For a missing role use `--role` and the relevant `--harness` for native providers.
   Report missing routes and decisions needed. A file check does not prove live access.
