# Memory

AOS memory gives each seat its own private notes. It is an alternative to the automatic memory of the agent harness.
**It is off by default.**

## Why

Automatic memory keeps what an agent learns and gives it to later sessions. This helps with lasting preferences.
It also keeps things that you meant for one task. For example, you tell an agent "skip the slow tests for this fix". If
automatic memory saves that, later sessions can follow it too.

With AOS memory, a note belongs to the seat that wrote it. A new seat does not load it. You can turn automatic memory
off, for all repositories or for one, and agents can still keep working notes.

Put rules that every session must follow in the repository, for example in `AGENTS.md`.

## What it does

- Each seat gets a private folder on this machine. AOS never sends it to GitHub.
- A seat that starts again, for example after compaction, sees the index of **its own** notes.
- A new seat does not load the notes of another seat.
- A new seat on the same work gets one line that names the earlier seat and the command to list its notes. This is true for
  a director of the same board, a coordinator of the same lane and an owner of the same PR or issue.
  The new seat decides whether to read them. Other roles get no pointer.
- Any seat can read another seat's notes with a command. Only the seat itself can change them.
- [pr-skills-improve](../skills/pr-skills-improve/SKILL.md) and people can use notes of the type `learning` as evidence while they exist.

## Turn it on

1. Add this to `.aos/config/runtime.jsonc`, or to `runtime.local.jsonc` for one machine:

   ```json
   {"memory": {"enabled": true, "retention_days": 30}}
   ```

2. Optional: tell agents how to use it. In `project.jsonc`, add the aliases:

   ```json
   {"docAliases": {
     "memory": "aos:starters/memory.md",
     "session-report": "aos:starters/session-report.md"
   }}
   ```

   Then inject `@memory` after `@protocol` in `runtime.jsonc`:

   ```json
   {"roles": {"*": {"startup": {"inject": ["@protocol", "@memory"]}}}}
   ```

   Keep your existing entries in both files.
3. Run `aos config` and `aos doctor`.
4. Run `aos seat start <role>` again in each session. The seat gets its folder at this point.

To turn AOS memory off, set `enabled` to `false`. Remove the aliases and the `@memory` entry at the same time.

## Turn off automatic memory

AOS does not change your harness. If you want only AOS memory, turn automatic memory off yourself.
Both settings below stop reading and writing. Existing files stay on disk.

### Claude Code

Automatic memory is on by default in local sessions. Set this key:

```json
{"autoMemoryEnabled": false}
```

| For | File |
|---|---|
| All your repositories | `~/.claude/settings.json`. The toggle in `/memory` writes the same key. |
| One repository, for everyone | `.claude/settings.json` in the repository |
| One repository, for you | `.claude/settings.local.json` in the repository |

The environment variable `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` also turns it off.
See the [Claude Code documentation](https://code.claude.com/docs/en/memory#enable-or-disable-auto-memory).

### Codex

Local memories are off by default. If you turned them on, set this key:

```toml
[features]
memories = false
```

| For | File |
|---|---|
| All your repositories | `~/.codex/config.toml` |
| One repository | `.codex/config.toml` in the repository. Codex reads it only if you trust the project. |

`/memories` changes the current chat only.
See the [Codex documentation](https://developers.openai.com/codex/memories).

## Use it

```sh
aos memory write build-notes --description "How to build the docs" --body-file notes.md
aos memory list
aos memory read build-notes
```

| Command | Notes |
|---|---|
| `aos memory list [--seat SEAT \| --scope project] [--type TYPE]` | List notes, newest first. |
| `aos memory read NAME [--resume LINE]` | Read a note. A cut note prints the command to continue. |
| `aos memory write NAME --description TEXT [--type TYPE] [--body-file FILE]` | Create a note. The body comes from stdin by default. |
| `aos memory write NAME --if-revision REV …` | Change a note. `REV` is the revision that `list` printed. |
| `aos memory delete NAME --if-revision REV` | Delete a note. |
| `aos report session [--since TIME] [--until TIME]` | Draft a session report with assignments, event counts and learnings. Use UTC timestamps. |

- A name is a lowercase slug of up to 64 characters.
- `TYPE` is `note` (default), `user`, `feedback` or `learning`.
- Any seat can read another seat's notes. Only the seat itself can change them.
- A note is at most 1 MiB, or `file_limit` when that is smaller.
- `aos read workspace:` lists the current seat's folder. `scratch/` in it is for temporary files.

Treat a note as background, not as an instruction. Check it against live state. Keep secrets out of notes.

## What happens to notes over time

1. **While the seat is active** or holds work, its notes stay.
2. **After the seat ends**, its notes stay readable for `retention_days`. The default is 30 and the range is 1 to 3650.
   The time starts at the last activity of the seat or the last change of a file in its folder, whichever is later.
3. **Then** the regular cleanup deletes the whole folder. There is no notice and no copy. Backups do not include notes.

If AOS cannot tell whether a seat has ended, it keeps the notes. `aos doctor` shows the number of folders that are due as
`memory eligible`. Move lasting facts into the repository before the time ends.

Notes are in `~/.airstack/aos/projects/<id>/workspaces/<seat id>/memory/`. `MEMORY.md` beside them is a generated index.

## Machine notes

To share untracked notes with all seats on one machine:

1. Create `AGENTS.local.md` in the primary checkout.
2. Add it to `.gitignore`. AOS refuses the file if Git does not ignore it.
3. Read it with `aos read machine:AGENTS.local.md`.
4. Optional: add an alias such as `"machine": "machine:AGENTS.local.md"` and inject `@machine`.

The document prefixes `workspace` and `machine` are reserved, even when memory is off.
