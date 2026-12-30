# Troubleshooting

Start here:

```sh
aos doctor
aos report board:main
aos events log --level error
```

`aos doctor` prints a `next` command for each problem. `events log` needs [command logs](telemetry.md#command-logs).

## Installation

| Message | What to do |
|---|---|
| `Python 3.15 required` | Install Python 3.15, or set `AOS_PYTHON` to its absolute path. |
| `Python 3.15 unavailable at …` | Restore Python at that path. Or stop the sessions of that version, remove `~/.airstack/aos/cli/<version>` and run `scripts/install.sh` again. |
| `AOS <version> unavailable` | Another machine changed the pin, or the version was removed. Run the command in the message. |
| `pin X · running Y · incompatible` | For a series, run `aos setup update`. For an exact pin, run `aos setup update X`. |
| `No AOS <series> selected` | Run the install command in the message from the release checkout. |
| `Invalid AOS selection` | The selection is unreadable or the release is missing. Run the install command in the message, then `.aos/aos setup update`. The command can name an older patch. Prune removes nothing until you repair the selection. |
| `Release tag vX moved` | Do not install it. Report it to the maintainers. |
| `Need at least 5 GiB free` | Free disk space. |
| `Use a private local home` | Set `AIRSTACK_AOS_HOME` to a directory on a local disk. |
| `Unrecognized launcher: …/.aos/aos` | A different tool owns this file. Move it away and install again. |
| `cites docs.docs · missing_dir` | The repository has no `docs/` directory. Create it, or change `docs` in `project.jsonc`. |
| `Local skill conflicts: …` | You edited these skill files. Save your edits elsewhere, restore the files and repeat the command. |
| `State schema N. This runtime needs …` | This state belongs to a pre-release. Move the project directory aside and start with fresh state. |

## Work does not move

To see what a session did, run `aos seat trace @alias`. It needs `pr-telemetry`. See [Trace a session](commands.md#trace-a-session).

**A seat does not react.** Look at it in `aos seat list`. After a T3 restart, `cancelled` seats need a message in their thread. See [Seat status](seats.md#seat-status).
Wake its thread or reassign its work with `aos board assign … --from @alias`.

**A command returns `FENCED`.** Another session took over the seat, or someone retired it. Do not start a second
writer. If this session is the correct one, run `aos seat takeover @alias`. After a retirement, run
`aos seat start <role>`.

**A command returns `PAUSED` or `MERGE_LOCKED`.** The message names the holder and scope. A user or supervisor
lifts a pause with `aos board resume`.

**A command returns `UNCERTAIN`.** Do not repeat it. See [Other changes cannot wait](github.md#other-changes-cannot-wait).

**A comment does not appear on GitHub.** See [Comments can wait](github.md#comments-can-wait).

**Reports are old.** Look for `rate limited` or `source-down` in the report. Polls run only while an agent
waits or writes. See [Rate limits](github.md#rate-limits).

**A seat shows `unreachable since`.** Its machine does not answer. The seat and its work stay as they are. See
[During an outage](multi-machine.md#during-an-outage) and [Problems](multi-machine.md#problems) with several machines.

**`aos setup update` refuses an older release because of a machine or a service.** See [Go back](multi-machine.md#go-back).

**`GitHub account unavailable`.** Run `gh auth status`. Sign in to the account that `aos config` shows for the role.

**A command returns `STATE_BUSY` or `BUDGET`.** The machine is busy or a process that holds the database is
stopped. AOS already tried again. The write that failed changed nothing. Follow the `next` text of the error. Usually you run the
command again. If it repeats, look for a suspended `aos` process and resume or end it. There are three exceptions:

- `BUDGET` with a `bound` value is a size limit, for example more than 256 mentions in one post. The same command
  fails again. Make the request smaller.
- `aos memory write` and `aos memory delete` can change the file before the error. The `next` text then tells you to
  check the note. Do not repeat the command.
- If an earlier step of the command was saved, the `next` text says so. Check the result first. For example, a second
  `aos inbox send` can send the message twice.

## Known limits

### Two sessions can share one thread

A restart or a scheduled prompt can start a second session on one harness thread. AOS detects this when it
can, but not always. If you get a duplicate notice:

1. Find the session that receives turns.
2. Stop the background wait of the other session.
3. In the correct session, run `aos seat takeover @alias` and then `aos inbox`.
4. Check `aos report @alias` for uncertain attempts before the next write.

### Nothing watches the root director

Other seats have a supervisor that gets an alert when they stop. The first director has none.
Check a long-running director yourself.

### GitHub can omit parts of a diff

GitHub lists at most 3,000 files and can omit large patches. `aos pr diff` reports what is missing and prints
the Git commands for the full diff.

### History does not show the full cost

AOS history covers AOS commands only. It has no token use and no work outside AOS. A missing event does not mean
that nothing happened.

### Credentials come only from gh

AOS reads tokens from `gh`. It does not use other password stores.

### Linux only

AOS depends on Linux file locks and process data. It stops on an unknown filesystem.

## Report a problem

Open an [issue](https://github.com/airstack/pr-skills/issues). Add the output of `aos --version` and the error
text. Remove private repository names, session IDs and paths first. For a security problem, use GitHub's
private vulnerability report and not a public issue.
