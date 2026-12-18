# Test coverage by intent

Use the [0.8.5 sources](https://github.com/airstack/pr-skills/tree/v0.8.5) for historical
fixtures. The old tests called scripts directly, inspected retired files and
parsed line protocols. The new suites exercise the public CLI, typed operations
and installed release. This is an intent map. It does not claim identical
coverage of every helper or live provider.

| Previous test families | Current suite or decision |
| --- | --- |
| Launcher, config, repo commands, protocol, required reads, paths, role prompts | [CLI](../tests/integration/test_cli.py), [installed roles](../tests/installation/test_candidate.py), [defaults](../tests/installation/test_defaults.py), [protocol](../tests/integration/test_protocol.py). Token rendering and shell wrappers retired. |
| Release notes, updater, layout, rollback, adapter validation | [Tagged release](../tests/installation/test_release.py), [paired setup](../tests/installation/test_setup.py), [transition](../tests/installation/test_transition.py). Run older layout migrations at their tags. |
| Models, picks, runtime, session identity, hooks | [Runtime](../tests/integration/test_runtime.py), [enrollment](../tests/integration/test_enrollment.py), [extension tests](../tests/installation/test_extensions.py). No live provider calls. |
| Activity, shadow, retention, telemetry | [History](../tests/integration/test_history.py), [capture](../tests/integration/test_capture.py), [telemetry](../tests/integration/test_telemetry.py), [retention](../tests/integration/test_retention.py). |
| Seat IDs, parent binding, pauses, inbox, decisions, ruler, scheduler, turn rules | [Authority](../tests/integration/test_authority.py), [seats](../tests/integration/test_seat_lifecycle.py), [mail](../tests/integration/test_seats_mail.py), [scheduler](../tests/integration/test_scheduler.py). |
| Board, tags, status, issues, PR brief, project, stack, sweep | [Board](../tests/integration/test_board_lifecycle.py), [publication](../tests/integration/test_publication.py), [tags](../tests/integration/test_tags.py), [issues](../tests/integration/test_issues.py), [project](../tests/integration/test_project.py). |
| PR review package, classification, independence, signoff | [Review](../tests/integration/test_review_landing.py), [policy changes](../tests/integration/test_review_cutover.py). |
| Landing, closing intent, conflict, generated files, known red, release, lease | [Policy](../tests/integration/test_landing_policy.py), [destination](../tests/integration/test_landing_destination.py), [workflow](../tests/integration/test_landing_run.py), [pages](../tests/integration/test_landing_pages.py). |
| Board and thread watch, waits, T3 child | [Delivery](../tests/integration/test_delivery.py), [cutover](../tests/integration/test_cutover_wakes.py), [watcher](../tests/integration/test_watcher.py), [supervision](../tests/integration/test_supervision.py). Real model wake and auto-settle need separate approval. |
| Tree creation, dirty files, links, size | [Workspace](../tests/integration/test_workspace.py). |
| Targeted reads: selectors, headings, budgets, cursors, containment, telemetry, no store creation | [Reader](../tests/unit/test_targeted_reads.py), [installed launcher](../tests/installation/test_targeted_reads.py). |
| Reports, transcripts, broker tools, cost and usage | [Reports](../tests/integration/test_reports.py) and installed adapter smoke tests. Historical transcript analysis accuracy does not qualify the release. Legacy pick attribution, fleet analysis and document-read scripts retired. |
| Old provider benchmarks, harness prompts, broker tests | Archived with v0.8.5. Use [offline runtime measurements](implementation.md) for the new stores. These do not measure model quality. |

## Scoped work from rc.12

The installed launcher switches directly after a full pause. No RC watch-mode
compatibility is needed. Earlier managed tests exercise the managed store and
operator tools. They are not evidence of scoped routing.

| Area | Evidence |
| --- | --- |
| Native arguments, receipts, account choice and forge reads | [Native](../tests/unit/test_native.py), [forge](../tests/unit/test_forge.py), [checks](../tests/unit/test_forge_ci.py) |
| Installed ordinary workflow, links, receipts and merge | [Offline five calls](../tests/installation/test_scoped_flow.py), [workflow](../tests/integration/test_scoped_workflow.py), [links](../tests/unit/test_scoped_issues.py) |
| Policy, verdicts, validation and extensions | [Policy](../tests/unit/test_scoped_policy.py), [reviews](../tests/unit/test_scoped_reviews.py), [test evidence](../tests/unit/test_scoped_evidence.py), [activation](../tests/installation/test_scoped_activation.py) |
| Grouped monitoring and shared waits | [Cost and outages](../tests/unit/test_scoped_report_cache.py), [replay](../tests/integration/test_scoped_report.py), [wait](../tests/unit/test_scoped_watch.py) |
| Board and scheduling | [Records](../tests/unit/test_scoped_board.py), [order](../tests/unit/test_scoped_scheduler.py), [queue](../tests/integration/test_scoped_queue.py) |
| Cutover | [Installed skills](../tests/installation/test_candidate.py), [transition](../tests/installation/test_transition.py), [rehearsal](../scripts/rehearse.py) |

[Live trials](../benchmarks/scoped_bench.md) measure harness delivery, independent
sessions and actual costs separately. Offline results cannot establish those.
