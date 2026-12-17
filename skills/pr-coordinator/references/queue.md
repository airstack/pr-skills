# Standalone queue

Use this path only for a user-authorized queue without a director.
On T3, run `.aos-pr-skills/aos protocol pr-queue --skill-version {{AOS_SKILLS_VERSION}}`.
Read through `END PROTOCOL` without filtering. Use the printed binding. Outside T3 have the operator check
`aos --operator fleet assignment admit queue` and bind a verified queue root only on `start` before this call.
Dispatch owners within the approved scope. Use `aos pr review classify` for their exact heads and assigned issues.
For approved landing follow [landing supervision](../../pr-protocol/landing.md).
Release finished assignments, verify shutdown and retire children before reporting back.
