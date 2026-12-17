# Standalone queue

Use this path only for a user-authorized queue without a director.
Have the unbound operator run `aos --operator fleet assignment admit queue`.
Only on `start`, bind a root with `aos --operator seat bind`, role `queue`, a verified route and no parent.
If another root holds the work, return the request to that root.

Once bound, run `.aos-pr-skills/aos protocol pr-queue --skill-version {{AOS_SKILLS_VERSION}}` and read the instructions.
Use `aos fleet sync --repo <repo>` to check the assigned PRs.
Dispatch owners within the approved scope. Use `aos pr review classify` for their exact heads and assigned issues.
For approved landing follow [landing supervision](../../pr-protocol/landing.md).
Release finished assignments, verify shutdown and retire children before reporting back.
