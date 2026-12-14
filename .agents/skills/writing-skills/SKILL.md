---
name: writing-skills
description: Use when adding, changing, splitting or retiring a distributed pr-* skill in pr-skills, or diagnosing repeated dispatch mistakes in its briefs.
---

# Write a distributed role

Read [Development](../../../docs/DEVELOPMENT.md). Work from the repository root.
Find the distribution with `python3 scripts/layout.py skills`. Leave development tools upstream.

1. State the observed mistake and the action that would fix it. Find a recorded example or
   [write a pressure case](references/behavior.md) before editing. Keep the control and draft.
2. [Choose the smallest change](references/authoring.md). Check the [shipped contracts](references/contracts.md)
   for every affected role, shared script and caller.
3. Run the focused [offline gates](references/benchmarks.md). Compare a committed candidate to
   the released control. Run the full suite once at landing.
4. Report the change, checks, sample counts and gaps in the PR. Without observations, mark live
   behavior pending. Never run a live test, judge, cold read or retry without explicit owner approval.
