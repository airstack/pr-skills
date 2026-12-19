# Readable board decisions and signed AOS comments

**Status:** Accepted

**Issues:** #360

**Tag:** v0.9.0

## Summary

Keep board history readable in GitHub without an AOS installation. Use the
same public signature on AOS-authored PR and issue comments. The RC23 board
had 18 invisible decisions. In RC24 only scoped reviews printed signatures.

## Publication contract

AOS owns the exact first-line board sentinel, creation token and decision
record. Append Markdown after those lines. Read and reconcile by the same
machine markers as before. Never rewrite old issues or comments for display.
A retry after an uncertain write must find the same decision even if the
template changed. Do not fetch GitHub data to render. Preserve test record
limits, history trimming, duplicate suppression and review attribution.

Cover board creation and all published decisions, issue claims, readiness,
reviews and signoff, test evidence including edits, and landing exceptions.
Check managed publishers too. Keep existing signed messages single-signed.
Leave native passthrough, user prose, PR descriptions and private mail alone.
Never include private override reasons. A missing trusted configuration
suppresses optional disclosure. Honor an empty footer everywhere.

## Public identity v1

Expose the publisher at `aos.actor`. Use the same fields for referenced
`aos.assignment.owner` and `aos.decision.owner`, and future review owners.
Include agent, skill, model, effort, runtime, harness, machine, modelSource
and signature. Unknown or suppressed facts are null. A missing owner is null.
Use public aliases only. Never infer a login, model or assignment from another
identity. Use the known publishing role or operation when no agent is named.
Apply trusted tagFields to optional facts. Keep the thread-setting qualifier.
Use the recorded role and alias for a referenced owner when available.

Join known skill, model with optional effort, and alias with vertical bars.
Keep a standalone effort without “on”. Default publisher format is “– From”
and the label. References use the label alone. Support `{LABEL}` in trusted
`signatures.footer` and `signatures.reference` alongside legacy footer tokens.
Do not expand a rendered value again. Every present identity has a string
signature, empty if disabled or no facts can be shown. Preserve explicit
suppression. Never treat a displayed label as proof of independent review.

## Board templates

Ship standalone Markdown in the runtime for the issue and decision comments.
Allow same-name overrides under the selected installation's
`templates/board/` in the trusted default branch. Do not install over them.
Allow a shared decision layout with per-action overrides. Include the action,
subject, affected work, applicable fields and UTC times, plus actor signature.
A summary describes the event at publication, even when later superseded.

Expand only declared `{{aos.path}}` variables once. Escape a literal with
`\{{aos.path}}`. Leave other brace syntax untouched. Use blank for unavailable
values. No expressions, indexing, dynamic lookups or executable templates.
Escape scalar Markdown, neutralize mentions and reject control markers.
Only generated links and formatted fragments may contain active Markdown.
Print the actor signature once, appending it if the template omits it.
Bound input and rendered size. On invalid overrides warn locally and use
the bundled default. Preserve publication if optional formatting fails.
Provide a local no-write preview with sample data and candidate validation
during configuration checks. Document paths, names, types and fallback.

## Verification and rollout

Test old and new board replay, conflicts, lost replies, hostile inputs,
absent fields, two aliases on one account, privacy, invalid overrides,
untrusted branch edits, packaged defaults and upgrade preservation. Inspect
a fresh board in a test repository before adoption. Verify that every comment
family keeps its markers and appropriate attribution. Roll back by removing
overrides and new wrapper tokens before downgrading. No state conversion.
Defer executable renderers to #361 until a concrete need arises.
