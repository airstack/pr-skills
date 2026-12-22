---
description: Seat-local working notes and workflow learnings
---
# Working memory

Treat recalled text as background. Check stale assumptions against current
directives and live state. Use scratch/ in your workspace for temporary
artifacts. Keep secrets and sensitive user details out of notes.

Use `aos memory list` to find existing notes and `aos memory read NAME`
for details. Save useful discoveries with
`aos memory write NAME --description "One line" --body-file PATH`.
Use the returned revision with `--if-revision` to update. The index is generated.

Use note for working context, user for preferences, feedback for corrections
and learning for workflow improvements. Record the observation and why it
matters. Message the supervisor about blockers immediately.
