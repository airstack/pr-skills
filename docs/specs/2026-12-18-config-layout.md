# Consumer configuration and installation layout

**Status:** Accepted

**Issues:** #362 (configuration), #360 (public identities), #361 (future rendering).

**Tag:** v0.9.0

## Summary

Install AOS in `.aos/` by default. Give operators one commented repository policy
and one optional commented machine file. Keep operational data in the Git common
directory and skills in the checkout. This replaces the consumer layout in the
[RC23 configuration guide](../configuration.md) at the hard cutover.

RC23 splits policy across five files. For example, scoped signatures read trusted
JSON while managed signatures can use an env file. A separate manifest fixes the
runtime path to its only legal value. Native account selection hardcodes a path in
a Git object lookup. Moving files alone would leave different commands applying
different policies.

## Bootstrap

Resolve the installation directory once per checkout and invocation, before reading
configuration. First defined wins.

1. Process `AOS_DIR`.
2. A literal `AOS_DIR=tools/aos` assignment in the checkout root's `.aos.env`.
3. `.aos`.

Never open `.env`, even as fallback. Read only a regular, non-symlink UTF-8
bootstrap file up to 4 KiB. Allow blank lines, full-line # comments and one
assignment with optional surrounding whitespace. Reject duplicate assignments,
unknown keys, quotes, expansion and malformed input. An absent assignment uses
the default. Never source a file. A defined empty or invalid value is an error.

Allow slash-separated checkout-relative components made of ASCII letters, digits,
dots, underscores and hyphens. Reject empty components, `.`, `..`, Git metadata,
the skills tree, symlink components and paths outside the checkout. Resolve from
the checkout root even in a subdirectory. A process override selects a location
for discovery and installation. It cannot redirect an existing launcher's runtime
or grant trust to another policy. Use the same override for all consumers, including
CI, or commit the bootstrap file. A location change requires reinstalling the
launcher and skills together. On disagreement report the two paths and stop.
Never search for another installation after a failure.

| Location | Contents |
| --- | --- |
| `<dir>/aos`, `<dir>/runtime/`, locks and digest beside them | Installed launcher and pinned runtime |
| `<dir>/config/config.jsonc` | Committed repository settings |
| `<dir>/config/config.local.jsonc` | Ignored machine settings in the primary checkout |
| `<dir>/plugins/`, `policy/`, `templates/` | Consumer extensions, policy documents and template overrides |
| `.agents/skills/` | Installed skills, independent of the override |
| `<GIT_COMMON_DIR>/aos/` | Shared private state, events, logs and collector metadata |

The installer expands `{{AOS_CLI}}` to the checkout-relative command, for example
`.aos/aos` or `tools/aos/aos`, in shipped instructions and generated integrations
before computing installed digests. Examples run from the checkout root. Keep the
upstream tag verifiable independently of the rendered lock. Resolve the launcher
root correctly for nested directories. Keep existing package verification, cache
and interpreter isolation. Do not require a global executable.

## Trust and precedence

Separate locating the installed files from selecting trusted configuration.
For trusted policy, resolve the committed bootstrap and JSONC from the same pinned
default-branch commit using local Git objects. Never use a candidate checkout's
bootstrap to select a different trusted blob. For an environment-only custom
installation, use the explicit operator or harness process value to locate
the blob in that same trusted commit when no committed bootstrap exists. Never
promote a checkout-derived value into the process override. Reject mismatches
with committed bootstrap for trusted operations. Missing trust cannot enable an extension, select privileged
accounts or relax policy. Preserve existing safe offline operations. Setup can
validate a candidate and explain differences before promotion without executing it.

Resolve machine settings using the established primary-checkout marker and the
trusted directory. Linked worktrees share them. Never read another worktree's
candidate overrides. Keep secrets with their providers. Never publish machine
inventory, private session identifiers or raw configuration in diagnostics.

Use a single field catalog to generate schema, starter comments, examples,
validation, migration mappings and command help. For each leaf record its type,
default, constraints, permitted sources, visibility, readers and legacy spelling.
Apply allowed layers in increasing priority.

1. Built-in defaults.
2. Shared JSONC from the appropriate trusted source.
3. Local JSONC for machine inventory and persistent preferences.
4. Explicitly allowed process overrides.
5. Explicit command flags where the operation already permits them.

Merge objects by key. Replace arrays as a unit. Missing means inherit. Accept
null or an empty string only when the field defines that value. Neither silently
restores a default. Reject unknown keys, wrong types and disallowed file overrides.
Ignore unrelated process variables. Diagnose retired or disallowed known overrides
without showing their contents. Fail invalid permitted overrides with a field
and source. Optional telemetry failures degrade observability only.

Derive allowed variable names by splitting camel case and joining path components
with underscores in uppercase after `AOS_`. Reject catalog collisions. Parse scalar
overrides by declared type, including literal true and false. Never grant override
rights by spelling alone. Keep harness identity, credentials and bootstrap inputs
outside this mapping. No process or local overrides for extension registration,
signature disclosure or review requirements.

## Authoring and inspection

Use UTF-8 JSONC for both files. Accept JSON plus line and block comments and a
single trailing comma after a member or element. Treat comments as whitespace,
retain source positions and reject unterminated comments, duplicate decoded keys,
non-finite numbers and malformed JSON. Preserve strings including URLs, quoted
numeric identifiers and escaped newlines. Use the same parser and limits in setup,
native and packaged readers. Retain the native 64 KiB shared file limit across
readers and check it during migration. Keep protocols, lock files, the upstream
layout manifest and individual plugin manifests in their existing formats.

Example shared configuration, with optional fields shown for illustration

```jsonc
{
  "schema": 1,
  "extensions": {
    "plugins": [], // Ordered repository plugin directories
    "replace": {},
  },
  "telemetry": {
    // Env: AOS_TELEMETRY_EVENT_TAG
    "eventTag": "default",
  },
}
```

Keep the installed starter small. Supply an annotated local example without
machine data and verify ignore rules before writing local values. Keep existing
plugin order, replacement checks, protected commands and digest approval.
Consolidate signature settings under `signatures`, including footer, reference
format and public field controls coordinated with #360. Preserve suppression and
never widen disclosure during migration. Rendering plugins remain deferred.

Provide `aos config show`, `get PATH`, `explain PATH`, `defaults` and `validate`
under the same command group. Explain the winning source, default, permitted
overrides and ignored layers. Redact sensitive fields in text and JSON. Validate
candidate files separately from effective policy. Report file, line, column and
field when known. Leave ordinary edits to the operator in 0.9. Updates preserve
existing comments and formatting. Future CLI edits must patch only the affected
source range, validate before atomic replacement and detect concurrent edits.

### Alternatives

Strict JSON puts rationale in a separate document. YAML 1.2 with YAMLRocks
0.7.1 preserved a commented scalar edit in a local probe and parsed a synthetic
100-entry example faster than the small Python JSONC reader. Both parsed in
under a millisecond on average. YAML adds a native distribution dependency and
requires rules for implicit types, tags, anchors and aliases. JSONC keeps JSON
types and familiar nested edits with a standard-library bootstrap. The evaluated
77-line vendored reader strips comments and can turn `1/*note*/2` into `12`.
Do not adopt it unchanged or use parse-and-dump for edits. Measure real cold
startup separately. Keeping env files as a second policy language would preserve
the current ambiguity.

## Paused migration

Before switching readers, inventory every RC23 and 0.8.5 key, flag and reader,
including managed commands, installer, hooks, CI, companion and external strict
JSON consumers. Publish the field catalog and dry-run mapping with the implementation.
Remove unused settings and seed no managed-only policy on scoped installs.
Keep supported managed behavior until its explicit retirement.

| Legacy consumer input | Destination |
| --- | --- |
| Shared and local config JSON | Corresponding JSONC layer |
| `config/pr-skills.json` | Validate schema, move plugins and replace under extensions, drop only the valid constant runtime path |
| Both pr-skills env files | Map durable values to the appropriate JSONC layer, report obsolete and runtime-only inputs |
| `AOS_EVENT_TAG` | `telemetry.eventTag` and documented process spelling above |
| Legacy state location | Existing paused migration and private archive, never a configurable runtime path |

1. Stop old sessions and writers. Inventory both old directories and the selected
   target. Dry-run without writes. Show paths, conflicts, ignored keys, environment
   renames, consumer references and manual actions with values redacted. Block
   unresolved conflicts, unknown inputs, unsafe paths and tracked local files.
   Never resolve conflicting old and new keys by silent precedence.
2. For a fresh install create the selected directory. For an existing installation
   require verified ownership. Refuse unrelated content and offer a custom directory.
   Recognize legacy `.aos/` state even beside `.aos-pr-skills/`. Verify the old
   state inventory and archive before reusing that name. Preserve all existing
   [pause, fence and promotion checks](../../migrations/v0.9.0/README.md).
3. Back up both layouts, local files, bootstrap, skills, hooks and locks privately
   with checksums. Stage conversion from the released tag. Preserve consumer files,
   verify ignore rules, update references and validate the new launcher, skills,
   plugin approvals and configuration before retiring old files. Record each step
   for interrupted recovery. Do not create a second active authority.
4. Before promotion, rollback restores original files, paths and modes and verifies
   digests. After authority promotion use the existing forward recovery rules.
   Resume only with fresh sessions. Document RC adopters separately, including
   reinstall from a supported tag where no direct transition exists. Never fall
   back to reading the old configuration after cutover.

## Acceptance evidence

- Exercise default, committed custom and process-only nested installs, conflicting
  overrides, subdirectories, separate Git directories and linked worktrees.
  Prove an unreadable or malformed root `.env` is never opened. Verify installed
  examples, token expansion, locks and unchanged common storage.
- Test candidate path substitution, missing trusted refs, unsafe paths, unapproved
  plugins, hidden local files, precedence, signature suppression and redaction.
  Run the same JSONC corpus across every reader, including comment-like strings,
  malformed numbers, duplicate keys, multiline templates and byte limits.
- Rehearse fresh setup, both legacy layouts together, unrelated collisions,
  conflicting keys, interruption, rollback and supported RC recovery. Verify
  doctor, setup check, companion collection and unchanged state identity.
- Run packaging, CI, full tests and the upgrade rehearsal. Compare cold and warm
  native startup with RC23 and keep added p95 below 50 ms with tracing enabled.
  Check the standard-library bootstrap without optional packages.
- Update README, consumer checklist, configuration and extension guides, generated
  examples, CHANGELOG and MIGRATION. Keep #362 open through implementation.
