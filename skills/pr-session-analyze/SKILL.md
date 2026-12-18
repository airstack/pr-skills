---
name: pr-session-analyze
description: Use to diagnose local command latency and delivery problems from bounded diagnostics.
---

# Session Analyze

Use `.aos-pr-skills/aos` from the checkout root for `aos`.

Start with `aos report --pr <pr>` for the recorded activity of one PR. Missing completion means unknown.
As an authorized operator use `aos --operator events summary` and `aos --operator events trace` for the relevant event.
Identify missing coverage and separate command timings from model time. Never export transcripts or private payloads.
