---
name: pr-setup
description: Use to configure repository model policy, verify an installation or prepare an approved update.
---

# Setup

From the checkout root, use `.aos-pr-skills/aos` wherever these instructions say `aos`.

1. Use the primary checkout and an unbound operator. Install only from a released tag.
2. Run `aos --operator setup doctor` to check installed files. Use `aos --operator setup check` to inspect model routes and enrollment.
3. Agree on role priorities and required reads. Propose shared policy changes in `.aos-pr-skills/config/config.json` through a PR.
   Test affected routes with `aos --operator setup check --role <role>` in the primary checkout.
4. For a new, empty fleet, have the operator [prepare the machine](../pr-setup-machine/SKILL.md) before `aos --operator fleet init --repo <repo>`.
   For an existing fleet, follow its upgrade procedure. Never initialize over unresolved work.
5. Review the release notes and migration instructions with the director. Preview `aos --operator setup update --from <directory>`.
   Apply only the approved digest with `--apply`. Recheck plugins and compatibility. Installation leaves fleet data unchanged.
6. After each update, have the director or user tell continuing agents to reread their role skill and repeat startup.
