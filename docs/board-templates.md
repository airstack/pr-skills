# Board display templates

AOS keeps the board identifier and creation token at the top of its issue.
Each decision comment starts with its own hidden record. The Markdown below
it describes the work at publication time. Later decisions can supersede it.
Use `aos report --fleet` to see the current view. Leave hidden records intact.

## Customize the display

Put UTF-8 files under `.aos/templates/board/` (use the selected installation
directory if customized). Start with the bundled [issue](../aos/plugins/scoped/templates/board/issue.md)
and [decision](../aos/plugins/scoped/templates/board/decision.md) layouts.
For example, save the following as `assign.md`.

```md
### Assignment for {{aos.decision.work}}

{{aos.assignment.owner.signature}} has until {{aos.decision.until}}.

{{aos.actor.signature}}
```

Run `aos config validate` to check the candidate files, then
`aos board preview assign` to preview sample data locally. Use
`aos board preview issue` for the opening post. No board or GitHub access
is needed. Preview uses checkout settings and sample identities.

Publication uses the local tracking tip of the default branch
(`origin/HEAD`) for both settings and overrides. Fetch after merging changes.
The board issue uses `issue.md`. For a comment, AOS first looks for
`<action>.md`, then `decision.md`, then the bundled template. Actions are
`assign`, `handoff`, `release`, `hold`, `pause`, `resume`, `drain`, `queue`,
`dequeue`, `landed`, `plan`, `group`, `defer`, `priority` and `ruling`.

## Values

Write `{{aos.path}}` with the exact field name. Missing values expand to blank.
Use `\{{aos.actor.agent}}` for literal braces. Other brace syntax stays unchanged.
There are no expressions, indexing, loops or recursive substitutions.

- `aos.actor` identifies the publisher. `aos.decision.owner` identifies the
  recorded owner. Assignments also expose `aos.assignment.owner`. Each offers
  string fields `agent`, `skill`, `model`, `effort`, `runtime`, `harness`,
  `machine`, `modelSource` and `signature`. Only public facts are available.
  AOS appends the actor signature if omitted. Use it at most once.
  Configure publisher and owner formats with `signatures.footer` and
  `signatures.reference` respectively. An empty footer hides the publisher signature.
- Under `aos.decision`, `action`, `scope`, `subject`, `id`, `prior`, `setter`,
  `role`, `lane`, `topic`, `default`, `decision`, `condition`, `repo`, `target`,
  `head` and `method` are escaped strings. `priority` is numeric. `auto` and
  `user` are booleans. `at`, `until` and `review_at` are UTC timestamps.
- `aos.decision.pr`, `issues` and `depends` render GitHub number references.
  `aos.decision.work` summarizes the affected work and `aos.decision.details`
  supplies a Markdown list of applicable fields.

Each file may contain up to 8192 bytes. The display may contain up to
32,000 characters. AOS rejects HTML comment delimiters, duplicate actor
signature tokens, unknown variables and symlinks. Invalid overrides trigger
a local warning and the bundled display. If rendering fails entirely, AOS
can still publish the hidden record. Overrides survive upgrades. Remove them
to restore the defaults. Existing comments stay unchanged.
