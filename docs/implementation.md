# Integration checklist

The runtime, installed skills and suites now share one repository. The port
started from [the reviewed spike](https://github.com/airstack/pr-skills-0.9-spike/tree/0e5c593).
Keep private data outside packages and test fixtures. The [design](https://github.com/airstack/pr-skills/tree/13ab13e2c636c630a0f5d64bf97a2a56a9c24fab/docs/specs/2026-12-15-aos-architecture)
targets one Linux machine and a GitHub coordination board.

## Evidence available here

| Boundary | Reproducible check |
| --- | --- |
| Rule ownership and wire formats | [Architecture](../ARCHITECTURE.md), [command coverage](parity.md), `aos schema` and [cross-provider authority tests](../tests/integration/test_authority.py) |
| Wake on local work and observed GitHub changes | [Watcher tests](../tests/integration/test_watcher.py), [supervision tests](../tests/integration/test_supervision.py) and [scheduler tests](../tests/integration/test_scheduler.py) |
| Publication and landing | [Lost replies](../tests/integration/test_publication.py), [long evidence reads](../tests/integration/test_landing_pages.py) and [landing checks](../tests/integration/test_review_landing.py) with offline adapters |
| Diagnostics and attribution | [Optional history](history.md), [telemetry adapter](telemetry.md) and [offline captures](../README.md#replay-the-public-capture) |
| Package and writer compatibility | [Installed launcher](../tests/installation/test_install.py) and [stopped-fleet transition](migration.md) from v0.8.5 |

Beyond the three CI suites, run these from the runtime root on Linux.
The boundary probe needs bubblewrap and user namespaces. The rehearsal
needs a local pr-skills clone containing the v0.8.5 tag. Both use private
temporary fixtures.

```sh
.venv/bin/python scripts/check-boundary.py
.venv/bin/python scripts/rehearse.py --upstream .
.venv/bin/python -m benchmarks.operations
.venv/bin/python -m benchmarks.retention
.venv/bin/python -m benchmarks.scale
.venv/bin/python -m benchmarks.waits
```

The scale probe alternates between two fleets of 100 active seats. One
also contains 10,000 retired seats after compaction. It checks the active
count on each status read and reports 1,000 timings per fleet after warmup.
Use the write p95 to assess the 10% growth target. Check the allocated
file sizes too. Execution fences and compact retry records still consume
space. The waits probe measures a local burst on a shared scope. It does
not measure time to a model turn or end-to-end forge latency.

## Before a consumer cutover

1. Verify the tagged pair in a temporary checkout. Compare the
   [command map](parity.md) with the adopted patch and any local overrides.
   Test the paired upgrade and any repository reporting hooks. Verify older
   linked worktrees refuse before every external write.
2. Compare a stopped copy of the intended fleet with [migration limits](migration.md).
   Resolve unsupported state explicitly. Rehearse with the same checkout
   layout and account permissions. Keep the old fleet paused through validation.
3. Repeat performance probes on representative hardware with concurrent
   commands, a slow forge and unavailable diagnostics. Include cold launch,
   file growth, peak sidecar space and the per-client memory cost.
4. With owner approval, qualify real GitHub responses, T3 settlement during
   a wait, termination during a merge and background delivery in each
   supported harness. Check both Claude and Codex attribution. A captured
   call or a candidate signal alone cannot prove that an agent woke.
5. Keep unified watch opt-in. Verify timeout, manual opt-out and the
   independent switch before removing any temporary operating instructions.
