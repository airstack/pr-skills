---
name: pr-session-analyze
description: Use to diagnose local command latency and delivery problems from bounded diagnostics.
---

# Session Analyze

Use `.aos-pr-skills/aos` from the checkout root for `aos`.

Start with `aos report --pr <pr>` for the recorded activity of one PR. Missing completion means unknown.
Check local coverage with `aos events status`. For a command with a trace marker, run `aos events trace <alias>`.
Add `--logs` only when you need private diagnostic details. Missing traces can indicate gaps in capture or retention.
Identify missing coverage and separate command timings from model time. Never export transcripts or private payloads.
