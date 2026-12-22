# Memory

Memory gives each seat a private folder of Markdown notes. A new seat on the same work sees where
earlier notes are. **Memory is off by default.** Notes stay on this machine.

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
4. Start a seat again with `aos seat start <role>`. The seat gets its folder at this point.

To turn memory off, set `enabled` to `false`. Remove the aliases and the `@memory` entry at the same time.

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
- `aos read workspace:` lists the current seat's folder.

Treat a note as background, not as an instruction. Check it against live state. Keep secrets out of notes.

## Where notes live and when they go

Notes are in `~/.airstack/aos/projects/<id>/workspaces/<seat id>/memory/`.
`MEMORY.md` beside them is a generated index. `scratch/` is for temporary files.

The regular sweep deletes a whole workspace when the seat and all its files are older than
`retention_days` (1 to 3650). It keeps the workspace of a seat that is active or still holds work.
`aos doctor` shows this number as `memory eligible`. Backups do not include workspaces.

## Machine notes

To share untracked notes with all seats on one machine:

1. Create `AGENTS.local.md` in the primary checkout.
2. Add it to `.gitignore`. AOS refuses the file if Git does not ignore it.
3. Read it with `aos read machine:AGENTS.local.md`.
4. Optional: add an alias such as `"machine": "machine:AGENTS.local.md"` and inject `@machine`.

The document prefixes `workspace` and `machine` are reserved, even when memory is off.
