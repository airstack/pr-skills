---
name: pr-session-analyze
description: Use to diagnose local command latency and delivery problems from bounded diagnostics.
---

# Session Analyze

From the checkout root, use `.aos-pr-skills/aos` wherever these instructions say `aos`.

As an authorized operator use `aos --operator events summary` and `aos --operator events trace` for the relevant event. Identify missing coverage and separate command timings from model time. Never export transcripts or private payloads.
