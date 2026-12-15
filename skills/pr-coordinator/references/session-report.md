# Coordinator session report

Additions to pr-session-report's sections. Write it at stand-down, before `t3-thread.py done`.

## Numbers

Count from your handoff file ([Handoff](../SKILL.md#handoff)), only entries after this
report's `started:`, and from the forge. Mark unavailable counts as unknown. Do not poll owners for statistics.

```
lane: <name, or "single">
mode: <single | board>
prs_ready: <PRs that reached signoff>
merge_batches: <grants for a standalone queue only>
landing_stops: <STOP results, by kind: conflict, red, generated, notes>
owner_dispatches: <distinct PR owners launched>
transport: <forwarded launch requests or message IDs>
owner_recoveries: <resumed assignments after receiver loss>
review_rounds: <rounds across all PRs>
nostart_or_timeout: <NOSTART or TIMEOUT flags you answered>
reds_on_main: <a red on main after one of your merges>
```

## Biting: what to look for

- An idle seat, and why.
- A script that answered the wrong question, failed, or needed a re-run.
- A skill step you worked around, or whose words misled a child.
- A round a better brief would have saved.

## Lanes and the director

Name in Biting any directive that cost your lane time, and in Proposals any change the director's skill
needs.
