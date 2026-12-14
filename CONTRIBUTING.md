# Contributing

Open an issue first. This repo does not take pull requests from outside contributors yet. See
[Development](docs/DEVELOPMENT.md) for specs, implementation, tests, reviews and releases.

## Cite a repo doc with a token

A skill cites a target repo's doc as a token, never as a literal path (#87):

```md
Which suite to run: {{AOS_DOC_TESTING}}, "Which command".
```

> `{{AOS_DOC_X}}` means the path set for `AOS_DOC_X` in `.aos-pr-skills/config/pr-skills.env`. If the key is not set,
> the path is `.aos-pr-skills/policy/<x>.md`. `<x>` is the key's suffix in lower case with dashes
> (`AOS_DOC_ISSUE_TRACKER` → `issue-tracker.md`). One exception: `AOS_DOC_AGENTS` defaults to `AGENTS.md`.

1. A token stands alone. Never put it in backticks. The update tool writes the backticks. For a `path#Section`
   value it writes the path in backticks, a comma, and the section in quotes.
2. Tokens appear only in Markdown: skills, references and templates. Never in scripts. In Markdown: never in a
   code block with a language (shell, Python, JSON…); a plain fence that holds a prose template may hold tokens.
   Scripts read the env file at run time: `aos_env.doc(here, key)` in Python, `aos_doc <dir> <key>` in
   `lib/aos-env.sh`.
3. A section name after a whole-file token stays literal: `{{AOS_DOC_TESTING}}, "Which command"`.
4. A key that the skills follow with a section name is a file key: its value must name a file. A key that the
   skills never follow with a section is a section key: its value may name one.
5. A new key goes in `skills/pr-protocol/scripts/aos_tokens.py` (`KEYS`), in the two tables of
   `skills/pr-protocol/references/install.md`, and gets a template in `references/templates/`.
