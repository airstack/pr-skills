# From draft to port

[Design overview](README.md) · [Current integration checklist](../../implementation.md)

These are acceptance requirements, not results. Keep implementation in the spike until the owner approves the upstream port. Never exercise a live fleet as a side effect of tests.

## Build in vertical slices

1. **Catalog and help.** Inventory every current leaf, provider, authorized actor, write class, help and released alias. Validate the proposed tree against [installed call sites](../../parity.md). Keep old behavior while replacing route registration. Start with one small plugin and one shared group.
2. **One invocation path.** Implement typed options, results, preview, tracing and composition for the sample plugin. Prove dry-run isolation before allowing runtime extensions. Move commands out of shared command directories as their contracts pass.
3. **One installed workflow.** Package the runtime and example plugin with the stable launcher. Exercise one assigned merger and supervisor with disposable repositories and a fake forge. Compare the consolidated and granular paths under interruption. Only then shorten skill text.
4. **Remaining surfaces.** Port the full catalog, installer and compatibility checks. Rehearse update, failed activation, recovery and paused migration before any consumer trial. Keep the 0.8.x release line independent.

## Acceptance matrix

| Suite | Required evidence |
|---|---|
| Unit, catalog | Explicit namespaces, multi-mount and hooks-only manifests, same name with new namespace, distinct names in one group, invalid paths, normalized duplicates, unknown targets and bad versions. Every bundled handler has a write declaration. |
| Unit, invocation | Defaults and explicit values, deep freeze, protected arguments and env, hook order, refusal, failed after hook, timeout, cycles through aliases, bounded nesting, redaction and JSON output. |
| Integration, preview | Repeat preview with absent state and populated state. Compare files, history, write calls, processes, leases and acknowledgments. No changes. Exercise unsupported hooks, planned values, unknown outputs, nested writes and an attempted child mode change. Trace alone performs one authorized write. |
| Integration, landing | Default branch named development, non-default authorized target, disallowed target, same-SHA retarget, ordinary tip movement, gate failure, comment objection, hold during checks, expired lease, interrupted publication, successful merge plus failed report and duplicate retry. Zero extra merges. Only the supervisor advances. |
| Integration, guidance | With, without and after removal of the repo plugin, prove zero irrelevant version reads, correct instructions, no implicit bump and fresh guidance after compaction. A changed required protocol contribution invalidates completion. |
| Installation | Verify explicit order, unlisted plugin ignored, stale checkout isolation, broken plugin recovery, changed winner, accepted and rejected upgrades, protected routes and power loss at activation. Reuse approved cached code under a clean environment. |
| Compatibility | Run installed calls with previous skill arguments and parsers. Check refusal before incompatible writes. Preserve CLI streams, retry identity, watcher and SDK contracts. Verify compatible builds can overlap and test stopped-fleet migration separately. |

Use the existing unit, integration and installation suites. Keep common checks table-driven. Use fake clocks, simulated GitHub responses and disposable checkouts. Keep expensive release rehearsals separate from the default suite.

## Decision evidence

Compare with the current spike on identical hardware and fixtures. Report cold help and command startup, warm p95, memory, hook overhead, forge calls and bytes, process launches and CI wall time. Apply the upstream [performance budgets](https://github.com/airstack/pr-skills/blob/13ab13e2c636c630a0f5d64bf97a2a56a9c24fab/docs/specs/2026-12-15-aos-architecture/spike.md#provisional-budgets). Flag regressions before promotion.

Count required reads, agent-issued commands and output size on routine success and recovery. Target one foreground landing command per grant after binding and required reads. No second agent command for journaling, and no additional release guidance for a repository without that feature. Distinguish a scripted call count from measured model turns. Live harness testing and any consumer changes require separate approval.

## Review counterexamples to retain

- Exercise the same granular hook directly and through a workflow. Test conflicting argument edits, implicit preview with trace, nested SDK and script write attempts, disabled diagnostic history and the maximum accepted trace depth.
- Simulate a lost response and a same-head retarget after preflight. Verify the actual destination before reporting success or advancing. Interrupt a CI wait before intent, resume the same live grant, then kill the command after intent. Count merge requests and supervisor actions separately.
- Remove a required protocol page, change its content without changing the role version, and submit an obsolete completion directly. A failed optional contribution must never suppress the requirement.
- Change a plugin on a PR branch, land its source, then activate the reviewed digest while an old invocation runs. Verify no restart, no mixed invocation and no execution of unapproved files. Test stale approval, missing cached bytes and a plugin importing an undeclared dependency.
- Provide a disposable SDK fixture with fake services so a repository can test proposed commands without activating them. Measure whole-workflow agent cost including supervisor calls, rearming, recovery and child launches.

- Run writing before and after hooks, including a failed parent after successful preparation, and a verified merge followed by a lost bump reply. Verify separate receipts, child-only recovery, no duplicate release and no writes on preview.
- Install with live grants, unread mail, a stopped watcher, stale markers and unavailable state. Start a new compatible call while an older call finishes. Verify no mandatory pause or first-use pin refusal. Confirm a conversion requires its own explicit step.
- Exercise stale-record repair with a warning, scoped force, changed revision and forced preview. Confirm force cannot pass through to a child, clear a real hold or turn an uncertain merge into a retry.
