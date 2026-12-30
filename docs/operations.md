# Storage, backup and restore

## Files

AOS keeps its data in one private directory, `~/.airstack/aos` by default.

```text
~/.airstack/aos/
  cli/<version>/              installed versions
  machine.json                machine alias and ID
  projects.json               registered projects
  t3/                         T3 sign-in and settings
  serve/<series>/             server for other machines, with their tokens
  link/<series>/              link to a hub, with its token and queue
  projects/<id>/
    config.jsonc              machine settings
    state/state.sqlite        current work
    events/events.sqlite      history
    messages/                 message bodies and attachments
    logs/                     command and poll logs
    backups/                  verified copies
    workspaces/               seat notes, when memory is on
```

- Use a local Linux filesystem. AOS refuses network mounts and directories inside a Git checkout.
- Keep the directory private (mode `0700`). AOS refuses unsafe links and permissions.
- Each project reserves 256 MiB, so that it can recover when the disk is full.
- Never delete `state.sqlite-wal` or `state.sqlite-shm`. They hold live data.

## Check health

```sh
aos doctor
```

It checks the launcher, version pin, settings, documents, state, backups, history, deliveries and seats. It
changes nothing and uses no network. Each problem comes with a `next` command. Use
`aos report board:main` to see the work itself.

## Retention

A cleanup pass runs in the background about every five minutes while agents wait or write. It removes
expired data in small batches. [Machine settings](configuration.md#machine-settings) lists the limits.

- Most data stays for 30 days. Logs stay for one day.
- Expiry sends no notice. It closes open messages and stops comments that AOS has not sent.
- Cleanup never removes data that an uncertain attempt or an active session still needs.

## Backups

AOS makes one verified backup per day and keeps three. A backup has the state, message files, settings and
machine identity. It has no history, logs, workspaces or T3 sign-in.

Backups are on the same disk. Copy the project directory to another machine if you must survive a disk loss.
To make a consistent copy yourself, stop all sessions first.

## Restore

Restore builds a new directory beside the stopped project. It never changes the live one.

1. Stop **all** agent sessions, waits and helpers of the project, in every checkout.
2. Choose a backup:

   ```sh
   projects="${AIRSTACK_AOS_HOME:-$HOME/.airstack/aos}/projects"
   ls "$projects/demo/backups"
   generation=<directory name>
   ```

3. Build the replacement from the primary checkout:

   ```sh
   .aos/aos project restore "$projects/demo/backups/$generation" "$projects/recovered" --ledger "$projects/demo"
   ```

   `--ledger` lets AOS compare unfinished sends with the old state. Omit it if the old database cannot be read.
4. Move the directories:

   ```sh
   mv "$projects/demo" "$projects/demo-old"
   mv "$projects/recovered" "$projects/demo"
   ```

5. Run `.aos/aos config`, `.aos/aos doctor` and `.aos/aos report board:main`.
6. Compare GitHub with the report. Work after the backup is missing from the state.
   Close each checked delivery with `aos --operator inbox resolve <id>`. Never repeat an uncertain merge or review.
7. Start the sessions again. Keep `demo-old` until you are sure.

## Move the data to another directory

1. Stop all sessions of all projects.
2. Move the whole `~/.airstack/aos` directory.
3. Set `AIRSTACK_AOS_HOME` to the new absolute path for every session and shell.
4. Run `aos config` and `aos doctor`.

## Installed versions

`aos setup list` shows installed versions and the checkouts that use them. `aos setup prune --dry-run`
shows what `aos setup prune` would remove. Keep the previous version until an upgrade has proved itself.
