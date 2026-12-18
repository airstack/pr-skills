# Targeted Markdown reads for agents

**Status:** Accepted

**Issues:** #347 (tracking), #345 (telemetry).

**Tag:** v0.9.0

## Summary

Agents have used loops to read whole reference trees before identifying
the relevant procedure. AOS already renders bounded, numbered excerpts
through read-files. Expose one scoped command that also understands
Markdown links, using the section and outline patterns of
[llm-wiki-plugins reference](https://github.com/simple10/llm-wiki-plugins/blob/da0b44a1ff0d20ca9fd8cd7d7807f92d4b63753d/llm-wiki-ops/v1/plugin/packages/llm-wiki-ops-v1/src/llm_wiki_ops/commands/reference/reference.py). Keep one renderer and one documented workflow.

## Agent contract

```sh
aos read .agents/skills/pr-owner/SKILL.md
aos read 'docs/review.md#corrections' policy.md:12-35
aos read --toc docs/review.md
```

Each selector is one shell argument. Preserve spaces and commas in quoted
paths. Resolve checkout-relative paths against the checkout root. Accept
plain files, one-based inclusive PATH:N-M, PATH:N- and PATH#heading-slug.
Keep the existing bounded text and regex options for granular reads.
Use the same data in text and JSON. No enrollment, provider lookup, GitHub
read, plugin registration or protocol initialization is required.

Show a source header for each excerpt with path, selected lines and total
lines. Prefix content with original one-based line numbers. For example,

```text
==> docs/review.md (lines 18-20 of 52)
18 | ## Corrections
19 |
20 | Return the fix to the original reviewer.
```

Use ATX headings outside fenced code blocks. Select the heading through
the line before the next heading of equal or higher rank, including
subsections. Derive slugs from rendered text. Keep inline code contents,
link labels and Unicode letters. Discard formatting and link targets.
Lowercase, strip punctuation except hyphens and underscores,
and replace spaces with hyphens. Resolve collisions in document order
with -1, -2 and so on, skipping occupied slugs. Show heading line numbers
and exact selectable fragments in --toc. Unsupported or missing headings
give a bounded diagnostic and an outline command. Never fall back to the
entire file. An outline is optional, never a mandatory first read.

Honor caller order. Omit duplicate lines from overlapping selections per
file and mark omissions. Apply the existing file, argument and aggregate
output limits. Reserve space for a continuation selector naming the first
unread line and the requested end. For regex reads, return the original
selector index and first unread source line. Resume with the same arguments
and `--resume INDEX:LINE` (both one-based). Recompute all windows, skip
earlier lines and continue through every later window and selector.
Report unprocessed selectors by index. If a single line cannot fit, mark
the cut and advance to the next line. Never return a nonadvancing cursor.
Retain successful excerpts on mixed errors and return nonzero for invalid
selectors. Reject invalid ranges, binary input, Git metadata, nonregular
files and escapes through traversal or symlinks. Keep output bounded even
for one enormous line. No content expansion, recursive links or automatic
follow-up commands.

## Instructions and measurement

After the harness loads the initial role, prefer the installed launcher’s
`aos read` for Markdown skills, references and policies that a task actually
needs. Use links with fragments at decision points. Batch independent
known excerpts in one invocation. Never reread the initial skill by habit.
If AOS is unavailable, use an ordinary reader. Respect harness-required
skill loading. The command is an aid, never an access gate.

Treat read as a work command, outside the diagnostic inspection exemption.
Never initialize stores for a read. When the events store exists, attempt
one trace per invocation under the [telemetry contract](2026-12-18-scoped-observability.md).
Per file record a stable clone-local file key, content revision, requested
selection kind, actual emitted ranges, line and byte counts, truncation
and error classification. Record no document text or raw search patterns
in structured history. Keep identifiers stable across linked worktrees.
Separate outlines from body reads. Let the companion flag repeated or
overlapping reads of unchanged lines per session, with earlier reads,
intervening compaction and changes visible where known. Show native reads
and opaque loops as transcript evidence with confidence. Never assume
a repeated read was wasteful. Reading still works without telemetry.

## Delivery and verification

Extend the existing reader. Move useful options to the scoped route and
update callers before retiring the old route. Document the new header and
line prefix, checkout-root resolution from subdirectories and removed spelling
in the paused cutover guide. No second reader implementation or new config.
Ship with the 0.9 skill refresh. Include a release note and migration entry.

Test the installed launcher in a subdirectory and linked worktree without
seats, with and without telemetry. Cover several files in one call, nested
and repeated headings, backtick and tilde fences, line numbers, overlap,
UTF-8, inline links and code, missing fragments, continuation midway
through the first of three regex windows, size limits, mixed errors
and checkout containment. Verify JSON and text selections agree. Compare
a scripted full-tree read against targeted excerpts on the same task.
Require the relevant instructions, fewer returned bytes, one invocation
and no unrelated sections. Separately measure agent adoption through
transcripts. A scripted byte reduction alone cannot establish behavior.
