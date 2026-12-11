# Token efficiency, batch 1.1 (v0.4.0)

**Status:** Draft

**Issues:** #151 (tracking), #143, #150, #142, #140, #149, #145, #147, #144, #148, #141 (point 1 only), #119 (the
ruler entry). Not here: #146, #141 points 2–4, batch 2 (#123).

**Tag:** v0.4.0. It is a minor tag, not a patch: it has breaking changes and new config keys (AGENTS.md, "Release").

## Summary

Batch 1 (v0.3.0) cut fleet tokens by about half per merged PR. The first digest on it found the parts that did not
reach their seats, and some bugs. This release fixes them:

1. **Bugs:** a digest false alarm (#143), a second `/compact` on a fresh summary (#150), a watch that runs blind
   (#142), a second director session in one thread (#140), and seats in stale worktrees that run an old hook (#149).
2. **Required reads from config** (#145): `aos-read-protocol.py` prints each role's required reads in full, from
   `config.json`, and registers the seat for the hook. Per-role settings move into the role entries.
3. **A lean `pr-implementer`** (#147): the required reads and the process. No spec sweep, no build steering.
4. **Less steering on how to start agents** (#144): the runtime says which tool starts an agent. The skills say only
   what the fleet knows.
5. **A read nudge from the hook** (#148), built so other harnesses can add their own hook adapters.
6. **One channel per report** (#141, point 1), and **the ruler takes the `"*"` compact point** (#119).

## Evidence

The v0.3.0 numbers are in #151 (one fleet, 13.5 hours, against the same span on v0.2.0). The parts this release acts on:

- Seats with no skill load got no role, so no compaction: 11 % of fleet tokens, 68 % of them past the max (#145).
- Seats in worktrees on an older tag ran the v0.2.0 hook: 23 % of fleet tokens (#149).
- `read-files` was called 2 times. Runs of 3 or more single read-only turns are about a fifth of implementer and
  ruler turns (#148).
- The ruling seat compacted 54 times in 13.5 hours at the built-in 100 K. A cost model puts its best point near
  140 K (#119).

Found while writing this spec:

- **#150, the cause.** The 4 small compactions on v0.3.0 (two long-lived seats) each went the same way:
  1. The hook queued `/compact aos-seat-hook: …`.
  2. T3 held it while seat messages kept the thread busy.
  3. At the next stop, the max notice said "Compact now" again, with the send steps.
  4. The seat sent a plain `/compact`. Both ran: the second one on a context of 9–14 K.

  Two older cases (v0.2.0) show one queued send that T3 delivered twice.
- **Claude Code hooks.** A `PreCompact` hook can block a compaction (exit 2, or `decision: "block"`), and gets
  `trigger` and the `/compact` text. A `PostToolBatch` hook fires once per batch of tool calls, with all of them in
  `tool_calls`, and can add context. Tested on Claude Code 2.1.339: two parallel `Read` calls gave one batch with
  two calls; one `Read` alone gave a batch with one call.
- **Hook speed.** The hook takes about 100 ms today even when it does nothing (dev box, median). Python's start is
  about 31 ms. The rest is imports (`aos_models`, about 50 ms) and one `aos-workspace.sh fleet` process (about
  49 ms) to find the seats directory.

## Goals

- Every seat with a role gets its compaction values, however its skill was loaded.
- `aos-read-protocol.py` is driven by config: a repo decides what each role reads, down to a section.
- No skill text contradicts what a runtime tells its agent about starting agents.
- The hook never slows a seat in a way it can feel, and a hook event for one harness does not shape the core.
- Each fix has a test that fails without it.

## Non-goals

- Cutting re-reads after a compaction (#146).
- The event log, telemetry reader, seat stats and watcher (batch 2, #123).
- A per-role cut of pr-protocol `SKILL.md` into files. Section entries (§7) give the same cut.
- Porting the existing Bash scripts and the existing POSIX-only modules (see "Platforms").

## Platforms

The tools must not depend on one platform. They may have a faster path for one platform, but only with a
standard-library Python path that works everywhere.

**The rule for this release.** Every module this release creates or rewrites runs on Linux, macOS and Windows:
`aos_seatrec.py`, `aos_hook.py`, `aos_hook_claude.py`, `aos-seat-hook.py`, `aos-read-protocol.py`, `aos_protocol.py`,
and the hook's read of the seat records. In detail:

- **Locks.** `aos_seatrec.locked()` uses `fcntl.flock` on POSIX and `msvcrt.locking` on Windows, with the same timeout
  and give-up behavior. Today `aos_seats.locked()` uses `fcntl` only, so the hook cannot run on Windows.
- **Process checks (§4).** Never `os.kill(pid, 0)`: on Windows, `os.kill` ends the process. Each platform reads the
  parent id and start time through the standard library, with no process start:
  - Linux: `/proc/<pid>/stat`;
  - macOS: `libproc` `proc_pidinfo` through `ctypes`;
  - Windows: `kernel32` through `ctypes` (`CreateToolhelp32Snapshot` for the parent id, `OpenProcess` and
    `GetProcessTimes` for the start time);
  - any other system, or a read that fails: no `pid`, so the record is "unverified" (§4).
- **The harness process.** The hook does not assume the parent's parent. It walks up from its own parent and skips
  shell processes (`sh`, `bash`, `dash`, `zsh`, `cmd.exe`, `powershell.exe`, `pwsh`), at most 4 steps. The first
  other process is the harness. On Linux with Claude Code 2.1.339 this is the parent's parent (§4). The build checks
  the chain on Windows.
- **Paths.** `pathlib` everywhere. Output paths (`==>` headers, `SEAT|`, `READ|`) use `/`, so the output is the same
  on every platform, and tests can compare it.
- **Files.** Atomic writes use `os.replace`, which works on Windows. Text files are read and written as UTF-8, with
  `newline=""` where line ends matter for the line numbers.
- **The hook command.** `install.md` gives the settings entry for POSIX shells (as today), and the Windows form the
  build confirms (Claude Code on Windows runs hook commands through a shell; the build records which one, and the
  form that starts `aos-seat-hook.py` with Python there).
- **The read nudge (§10).** The built-in `shell` pattern also counts Windows reads (`type`, `findstr`,
  `Get-Content`, `Select-String`), and the strip list also removes `2>nul` and `>nul`.

**Existing code this release only patches** keeps its present platform needs: `board_watch.py` and `board_core.py`
(`fcntl`, `os.kill`), `aos-project.py`, the `fcntl` use in `aos_models.py`, and the 18 Bash scripts in
`pr-protocol/scripts/`. Issue #153 lists them for a port. New code added to them in this release (for example the
`SKILLS|stale` check, §5) goes in a Python function that the script calls, not in Bash.

**CI.** A new CI job runs the tests of the modules above on `windows-latest` and `macos-latest` (the hook, the seat
records, `aos-read-protocol.py`, `read-files`). The full suite stays on Linux.

## 1. Digest: match a read to the pick that fits it (#143)

**Problem.** `aos_picks.pick_for()` takes the newest pick record for the session's skill in the window. A review owner
picks `review-reader` and `security-reader` in one command. Both reads match the newest record, so the normal read is
compared with the security pick.

**Rule.** For each session, in order of its first turn:

1. Take the pick records for its skill in `[first − MATCH_S, first]`. When the session's PR is known, only the
   records for that PR.
2. A record fits when its printed model and effort match what the session ran (`same_model`, and equal effort).
3. When some records fit: pair the session with the newest fitting record that no earlier session took. When every
   fitting record is taken, the newest fitting record.
4. When no record fits: the newest record, and the session is an unrecorded deviation row, as today.

A deviation record (`kind: deviation`) fits on its `used` route.

**UTC.** `analyze_fleet.py` prints `since` and `until` with a `Z` but from a local time. Convert both to UTC before the
format, in the header, the front matter and the file stem.

**Files:** `pr-protocol/scripts/aos_picks.py` (`pick_for` gets the session's model, effort and taken set, or a new
`match_picks()` pairs all sessions at once), `pr-session-analyze/scripts/analyze_fleet.py`.

**Tests** (`pr-session-analyze/tests/test_analyze_fleet.py`):

- Two picks for one PR (`review-reader` medium, `security-reader` high), two reads that ran as picked: no
  unrecorded rows.
- The same, with one read at `low`: one row.
- Two reads that both ran at `high` with one `high` record: the second takes the same record, no row.
- A window given in a non-UTC zone prints UTC times in the header and the front matter.

## 2. The seat hook: adapters, speed, and the compaction guard (#150)

This section changes the hook's structure. #148 (§10) and #149 (§5) build on it. The first hook PR (#150) does the
restructure.

### Layout

- `aos-seat-hook.py`: the entry. It picks the copy of the scripts to run (§5), then calls the core. It holds no rules.
- `aos_hook.py`: the core. It sees only neutral events and returns neutral results.
- `aos_hook_claude.py`: the Claude Code adapter. It turns Claude Code's input JSON into a neutral event and the
  result into Claude Code's output (`hookSpecificOutput`, exit 2 for a block). Claude Code's details stay here:
  `agent_id` marks a subagent, `stop_hook_active`, tool names (`Read`, `Bash`, `Grep`, `Glob`), the transcript format.
- A new harness adds one adapter file. The core does not change.

The command a settings entry runs:

```
aos-seat-hook.py [--harness claude] <event>
```

- `--harness` defaults to `claude`, so the entries a repo has today keep working.
- Neutral events: `skill`, `expansion`, `stop`, `pre-compact`, `post-compact`, `tool-batch`, `tool`. The old name
  `session-compact` stays as an alias of `post-compact`. The retired names (`prompt`, `record`, `subagent-stop`) stay
  accepted and do nothing.
- A neutral result is: text for the model, a block with a reason, or nothing.
- An adapter whose harness cannot block ignores a block result.

### Speed

Every hook blocks the agent until it ends. Rules:

1. **Lazy imports.** The event decides what loads. `tool-batch` and `tool` load only the standard library and the
   seat record module. They never load `aos_models`. Today `aos_seats` imports `aos_models` at load time
   (`MAX_FACTOR = aos_models.COMPACT_MAX_FACTOR`), so the record code moves out:
   - a new module, `aos_seatrec.py`, holds only the standard library: `record_path`, `load`, `save`, `locked`,
     `prune`, the seats directory from files, and the PID check (§4);
   - `aos_seats` imports `aos_seatrec` and keeps its public names (`aos_seats.load` and the rest still work);
   - `aos_seats` imports `aos_models` inside the functions that need it (`compaction_for`, `policy`), not at load
     time. `MAX_FACTOR` becomes a constant in `aos_seatrec` (1.2), and a test checks that it equals
     `aos_models.COMPACT_MAX_FACTOR`.
2. **No process starts on any hook path.** The seats directory is found from files, as `aos_seats._seats_dir_read()`
   does it today, not with `aos-workspace.sh fleet`. `aos_seatrec.record_path()` defaults to that file-only directory,
   and makes it when it is missing. `aos_seats.seats_dir()` (the one that starts `aos-workspace.sh`) is no longer used
   on a hook path. This also takes about 50 ms off every `stop`.
3. **Settings travel in the seat record.** The registration (§7) and each `stop` copy the role's compaction values
   and nudge settings into the record. `tool-batch` reads one small JSON file and writes it back. It does not parse
   `config.json`.
4. **Locks.** `tool-batch` and `tool` wait at most 50 ms for the record's lock, then skip: a missed nudge is the
   worst case. The compaction events keep their 2 s wait.
5. **Fail open.** Any error: no output, exit 0. This does not change.

Target: `tool-batch` about 35 ms median (close to Python's start), the other events about 50 ms.

### The compaction guard (#150)

Two changes, one for each path to a second `/compact`:

1. **The notice while the hook's `/compact` waits.** The record gets `autoQueuedAt` (UTC time) with `autoQueued`.
   While both are set and less than 15 minutes old, a `stop` past the max gives this notice in place of "Compact
   now":

   > Seat notice (aos-seat-hook): your context is <n>k. The hook's `/compact` is still queued: it runs when the
   > thread is free. Do not send another. Write your handoff, then end your turn.

   After 15 minutes with no compaction, the hook clears `autoQueued` and may queue again: a lost send must not
   leave a seat past its max for good.
2. **Block a compaction that comes too soon.** `post-compact` records `lastCompactAt` (UTC time). `pre-compact`
   blocks a manual compaction when all of these hold:
   - the trigger is `manual`;
   - this session compacted less than 10 minutes ago (`lastCompactAt`);
   - the context now is below the role's `compactAt`.

   The context comes from the transcript (`context_size`, which reads a compaction's `postTokens`). The block reason
   is one line:

   > aos-seat-hook: /compact dropped: this session compacted <m> min ago, and its context (<n>k) is below the compact
   > point for <role> (<at>k).

   Tested on Claude Code 2.1.339 with no T3: a `PreCompact` hook that exits 2 on `/compact keep it short`
   (`trigger: manual`, `custom_instructions: "keep it short"`) stopped the compaction. No compaction was written,
   and Claude Code printed `Compaction blocked by PreCompact hook: [<command>]: <stderr>`. The build repeats this
   with a `/compact` that T3 queued, and records what T3 shows.

   This covers both observed paths: the hook's late `/compact` and the seat's own second one, and a send that T3
   delivers twice. An automatic compaction is never blocked. A session with no record is never blocked. To turn the
   guard off on a machine: `AOS_COMPACT_GUARD=off` in the environment.

`runtime/t3.md`, `OP|compact`: the line "When it says it queued `/compact`, do not queue a second" stays. No new rule
text: the notice and the guard do the work.

**Files:** `pr-protocol/scripts/aos-seat-hook.py`, new `aos_hook.py` and `aos_hook_claude.py`, `aos_seats.py`
(`nudge_text`, record fields), `references/install.md` (the settings table: `--harness`, `post-compact`).

**Tests** (`pr-protocol/tests/`, driving the real hook with fake transcripts, as today):

- A `stop` past the max with `autoQueued` set and fresh: the "still queued" notice, no send.
- The same with `autoQueuedAt` 16 minutes old: the hook queues again.
- `pre-compact`, manual, 3 minutes after a compaction, context 12 K, `compactAt` 150 K: exit 2 and the reason line.
- The same with the trigger `auto`, or 11 minutes after, or a context of 160 K: no block.
- `AOS_COMPACT_GUARD=off`: no block.
- `--harness claude` and no `--harness` give the same output for every event. `session-compact` still works.
- `tool-batch` runs with `aos_models` and `subprocess` replaced by modules that raise on use (no import, no process).
- No event starts a process (fake `subprocess` that records calls), except the `stop` that sends `/compact`.
- `scripts/hook-bench.py` (new, not a test) prints the median time per event. The PR records its numbers.

## 3. `board.py watch`: no blind watch (#142)

**What the code does today.** The loop already exits 3 after two failed polls in a row. So a watch that ran blind
must have had a clean poll between failures, or the director armed it again in the same broken environment. The build
first reproduces the report with `gh` off the `PATH` and records what happens. The fix below holds either way.

**Fix:**

1. **A missing command ends the watch at once.** A poll that fails because a command is not found prints
   `WATCH-EXIT|instrument|<command> not found` and exits 3. It does not wait for a second poll.
2. **The arm checks first.** Before the first poll, the watch checks that `gh` and `git` resolve (`shutil.which`).
   One does not: the same `WATCH-EXIT|instrument|…` line, exit 3. So an arm in a broken `PATH` fails where the
   director sees it.
3. **`--status` shows the last error.** Each `WATCH-ERROR` writes `last_error` and `last_error_at` into `watch.json`.
   `--status` prints `WATCH-RUNNING|pid=…|session=…|thread=…|started=…|last_error=<UTC time> <what>` when the
   running watch has one. A clean poll clears it.
4. **The dead-man's switch reads it.** The switch prompt (`pr-director/references/seats.md`) treats a `WATCH-RUNNING`
   line with a `last_error` less than 10 minutes old as a fault: load the skill and follow `wake.md`.

Exit 3 now means "an instrument failed": two failed polls in a row, or a command not found. The header of
`board_watch.py` and `wake.md` say so.

**The other two error paths.** `board_sync()` (`WATCH-ERROR|board-sync|…`) and `beat()` (`WATCH-ERROR|heartbeat|…`)
print an error and go on. They never count toward exit 3, and that stays: a failed project sync or heartbeat does not
make the watch blind, because the board reads still run. Their errors do go into `last_error` (point 3), so `--status`
and the dead-man's switch see them. A "not found" from either path ends the watch, as in point 1.

**Files:** `pr-protocol/scripts/board_watch.py`, `pr-director/references/seats.md`, `pr-director/references/wake.md`.

**Tests** (`pr-protocol/tests/test_board.py`, `-k watch`): `gh` not on the `PATH` at arm time: the exit line and
code 3, no `WATCH-ARMED`. A collect that raises "gh not found" on poll 2: exit 3 after that poll. `--status` during a
run with one failed poll shows `last_error`. A clean poll after it clears it.

## 4. The director keeps one session (#140)

**Why the fresh session goes.** The director runs only under T3 (`NEEDS_T3`). T3 sends every thread message to the
thread's own session. A scheduled run with `freshSession: true` starts a second session that gets no thread
messages: it wakes only from its own background tasks. A `/compact` it sends runs in the first session. Killing the
first session does not move the messages to the second one, so there is no sure way to hand over.

**Change:**

1. `pr-director/references/seats.md`: the section "A fresh session" goes. A rotation does this:
   1. Write the state file and the Log, with `wakes: 0`.
   2. Run `aos-prune.py`, and put its `PRUNE|summary` line in the Log.
   3. Write the session report. It covers the time since the last rotation.
   4. Do `OP|compact`.
2. `pr-director/SKILL.md`: the lines that name a fresh session at rotation say "compact" instead (the Context step,
   and "Which part to run", line 45). "Which part to run" keeps the `session:` check, now for a second session left
   from before this tag. `pr-director/references/session-report.md` ("before the fresh session") says "before the
   compaction at rotation".
3. **What "live" means.** Each hook write puts the harness's process id and its start time in the seat record
   (`pid`, `pidStart`). The hook's own parent is a shell (`/bin/sh -c <command>`) that ends with the hook, so the
   harness is the first process above the hook that is not a shell ("Platforms"). Tested on Claude Code 2.1.339 on
   Linux: hook → `/bin/sh -c …` → `claude`, so the parent's parent. No process starts for the read:
   - **Linux:** `/proc/<pid>/stat` (parent id and start time).
   - **macOS:** `ctypes` and `libproc`'s `proc_pidinfo` with `PROC_PIDTBSDINFO` (`pbi_ppid`, `pbi_start_tvsec`).
     Standard library only.
   - **Windows:** `kernel32` through `ctypes` ("Platforms").
   - **Anywhere else, or a read that fails:** the record gets no `pid`.

   Each state has its own effect:

   | Record | State | `SEAT\|duplicate` | Resume | Hook at `stop` |
   | :--- | :--- | :--- | :--- | :--- |
   | `pid` and `pidStart` match a running process | live | printed | tells the owner, arms nothing | no `/compact`, the notice |
   | `pid` set, the process is gone or its start time differs | not live | not printed | arms the watch | compacts |
   | no `pid`, written in the last 30 minutes | unverified | printed with `\|unverified` | tells the owner, **arms the watch** | compacts, and the notice names the other session |
   | no `pid`, older | not live | not printed | arms the watch | compacts |

   A crash or a restart leaves a record whose process is gone, so it is not live, however new it is. The start time
   stops a reused process id from counting. An unverified record never blocks anything: it can be a restart, so
   Resume arms the watch and the owner ends the other session if there is one.
4. **A duplicate-session line.** `board.py sweep` reads the seat records. When two records name the same thread and
   both are live (or one is unverified), it prints `SEAT|duplicate|thread=<id>|role=<role>|sessions=<a>,<b>`, with
   `|unverified` when either one is. `wake.md` gets one row: tell the owner which sessions share the thread. For a
   verified duplicate, arm nothing until one remains.
5. **Resume checks `session:`.** When the state file's `session:` is another session and that session's record is
   live, Resume says so to the owner and does not arm the watch. When the record is unverified, Resume says so to the
   owner and arms the watch.
6. **The hook checks before it compacts.** At `stop`, when another session's live record names the same thread, the
   hook does not queue `/compact`. Its notice says: "Another session (<id>) is live in this thread. A `/compact` you
   send may run there. Tell the owner, and do not compact." With an unverified record, the hook compacts as usual and
   adds: "Another session (<id>) wrote a record for this thread in the last 30 minutes. If it still runs, tell the
   owner."

The owner ends an extra session by hand. The spec gives no kill step: the skills cannot tell which session T3 routes
to.

**Files:** `pr-director/SKILL.md`, `pr-director/references/seats.md`, `pr-director/references/wake.md`,
`pr-director/references/session-report.md`, `pr-protocol/scripts/board.py`, `aos_seatrec.py`, `aos_seats.py`,
`aos_hook.py`.

**Tests:**

- Two live records for one thread: `sweep` prints `SEAT|duplicate`.
- A fresh record whose `pid` is dead: no `SEAT|duplicate`, Resume arms the watch, and the hook compacts.
- A record with a live `pid` but another `pidStart` (a reused id): not live.
- A record with no `pid`, 29 minutes old: `SEAT|duplicate|…|unverified`, Resume tells the owner and arms the watch,
  and the hook compacts. 31 minutes old: no line.
- The macOS reader, with a fake `libproc` (`ctypes` stand-in) that gives a parent id and a start time: the record
  gets `pid` and `pidStart`. A fake that fails: no `pid`. On Linux, the `/proc` reader.
- The hook with a live second record: no send, the notice.
- A text test: no `freshSession` in `pr-director/`.

## 5. Which copy of the hook runs (#149)

A worktree runs the hook from its own checkout. A tree on a long-lived branch keeps an old hook after the repo
updates. A tree can also be newer than main, when it updated pr-skills before main did.

**The rule:** the entry (`aos-seat-hook.py`) picks one copy of the scripts, then imports the core from that copy.

- **`newest` (the default):** read the tag (`tag vX.Y.Z`) in the tree's lock and in the primary checkout's lock. Run
  the copy with the newer tag. Equal tags, or a tag that will not parse: the tree's copy. So a branch that changes the
  hook tests its own copy. Each lock is found by the same rule as everywhere else (`aos_env.lock_file`):
  `AOS_SKILLS_LOCK` from the environment, then from the fleet config, else `.aos-pr-skills/config/pr-skills.lock`.
- **`primary`:** always the primary checkout's copy.
- **`tree`:** always the tree's own copy.
- **A path:** a fixed `pr-protocol/scripts` directory.

The setting is per machine, in `config.local.json` (gitignored, in the primary checkout):

```json
"seatHook": { "run": "newest" }
```

`AOS_SEAT_HOOK_LOCAL=1` in a session's environment forces the tree's copy for that session.

**How it switches, fast.** Before any fleet module loads, the entry:

1. loads the tree's `aos_env.py` (standard library only) under a private module name
   (`importlib.util.spec_from_file_location("_aos_seat_hook_env", …)`), so no module named `aos_env` is in
   `sys.modules` after this step;
2. finds both locks with its `lock_file()`, and reads `config.local.json`;
3. puts the chosen copy's directory first on `sys.path`, and imports `aos_hook` from there;
4. passes its own directory (the tree's `pr-protocol/scripts`) to the core as `own_scripts`.

No second process starts. The cost is under 1 ms.

**Safety:**

- The chosen copy imports only from its own directory. Before the switch, the entry puts no fleet module in
  `sys.modules` under its usual name.
- **A notice names the tree's commands.** A notice that names a script (`aos-read-protocol.py` after a skill load or
  a compaction) builds the path from `own_scripts`, never from the core's `__file__`. So a seat in a stale tree runs
  the tree's `aos-read-protocol.py`, and reads the tree's required reads and runbook.
- A chosen copy with no `aos_hook` module (an older tag), a missing path, or an import error: the tree's own copy
  runs, and the hook adds one notice per session: "aos-seat-hook: the <run> copy of the hook could not run; this
  session uses its own copy."
- Only the hook switches. The tree's scripts and skill text stay the tree's: they must match each other.

**Trees on v0.3.0 or older** have the old entry, so they cannot switch. For them, `pr-sweep.sh` (it runs in the primary
checkout) calls a Python check (`aos_seatrec.py stale-trees`, standard library only) that reads each worktree's lock and
prints `SKILLS|stale|<tree>|tree=<tag>|primary=<tag>` when the tree's tag is older. pr-coordinator: on that line, tell
the seat in that tree to merge main.

**Files:** `aos-seat-hook.py`, `aos_models.py` (`MACHINE_KEYS` gets `seatHook`; `pr-setup-machine` keeps the key
when it writes the file), `pr-protocol/scripts/pr-sweep.sh`, `pr-coordinator/SKILL.md` (one table row),
`references/install.md`.

**Older checkouts:** an older `aos-setup.py check` reports an unknown machine field as `stale`. This happens only on a
machine that sets `seatHook`. The default needs no key.

**Tests:** a fake primary and tree with locks `v0.4.0` and `v0.4.1`: `newest` runs the newer copy each way round
(each copy's core writes its own marker). Equal tags: the tree's copy. `primary`, `tree`, a path, and
`AOS_SEAT_HOOK_LOCAL=1`. A chosen copy with no `aos_hook`: the tree's copy and the notice. `pr-sweep.sh` with a stale
tree prints the `SKILLS|stale` line. After a switch to the primary's copy, the skill-load and post-compact notices
name the tree's `aos-read-protocol.py`. `AOS_SKILLS_LOCK` set to another lock file changes the tag the entry reads.
After the switch, `sys.modules["aos_env"]`, if loaded, comes from the chosen copy.

## 6. Per-role settings live in the role entry

`compaction` (v0.3.0) and `requiredReads` (§7) are per role. Batch 1 kept compaction in its own top-level section,
because a role entry is taken whole and every role key would then repeat. This release moves both into the role entry,
with their own merge rules, so a role key is written once.

```json
"roles": {
  "*":           { "models": ["@top"], "effort": "medium",
                   "compaction": { "compactAt": "150k", "autoCompact": false } },
  "implementer": { "models": ["<model>"],
                   "compaction": { "autoCompact": true },
                   "requiredReads": [".agents/skills/pr-protocol/SKILL.md#Operations", "…", "@runbook",
                                     "docs/testing.md#Checks before a push"] },
  "ruler":       { "compaction": { "compactAt": "120k" } }
}
```

This example shows the form, not values for any repo.

### Merge rules

| Part | Keys | Merge |
| :--- | :--- | :--- |
| Route | `models`, `need`, `effort`, `via`, `differFrom` | Whole, as today. New: an entry with no `models` counts as no entry for the route (see below). |
| Compaction | `compaction`: `compactAt`, `compactMax`, `autoCompact` | Key by key: built-in `"*"`, built-in role, the repo's `"*"`, the repo's role. |
| Required reads | `requiredReads` | Whole list: the repo's role, else the repo's `"*"`, else the built-in role, else the built-in `"*"`. An `"@builtin"` entry inserts the role's built-in list at that place. |

**The route, resolved.** `role_entry()` keeps its fallback order, and skips any entry with no `models`:

1. the repo's entry for the role;
2. for `security-reader` only: the repo's `review-reader` entry (#113, as today);
3. the repo's `"*"` entry;
4. the built-in entry for the role;
5. the built-in `"*"` entry (`BUILTIN_ENTRY` today). It always has `models`, so the order always ends in a route.

Most built-in role entries hold `requiredReads` and no `models`, so step 4 is often skipped and step 5 gives the route,
as `BUILTIN_ENTRY` does today. The first of these that has `models` gives the whole route. So `"ruler": { "compaction":
{…} }` has the same route as a repo with no `ruler` entry. `"security-reader": { "requiredReads": […] }` still takes
`review-reader`'s route.

**Adding to the built-in reads.** A repo that wants to add one section for every role, and keep each role's own list,
writes `"*": { "requiredReads": ["@builtin", "docs/fleet.md#Lanes"] }`. `"@builtin"` expands to the role's built-in
list (the built-in role entry, else the built-in `"*"`), which ends in `@runbook`. A list with no `"@builtin"` replaces
the built-in list whole, for a repo with its own protocol. `"@builtin"` inside a built-in list is an error.

- **`role_hash()`** hashes the resolved route: the route keys of the entry that the steps above chose. A change to
  `compaction` or `requiredReads` gives no `SETUP|policy-changed`, and approvals stand. A change to `"*"`'s route
  changes the hash of every role that takes its route from `"*"`, as today. An entry with only route keys hashes as
  before.
- **`lint`:** a role entry may hold the route keys, `compaction` and `requiredReads`. An entry with any route key
  must have `models`, as today. An entry with only `compaction` or `requiredReads` is valid.
- **The top-level `compaction` section** still works in v0.4.0. Its values come between the built-in layers and the
  role entry's (built-in `"*"`, built-in role, top-level `"*"`, `roles."*".compaction`, top-level role, the role
  entry's). `lint` gives a note for it. Migration `0004-roles-compaction` moves it into the role entries in the next tag
  after v0.4.0 (§13).
- `SCHEMA` stays 1. Every new key is inside a role entry or at the top level, and the old-checkout effects below are
  the cost.

### Older checkouts

Every checkout reads `config.json` from the primary checkout. A worktree on v0.3.0 or older reads the new file with
old scripts:

- its `lint` refuses `compaction` and `requiredReads` in a role entry;
- its `role_hash()` hashes them, so the owner's approvals do not apply there;
- its `pick` takes an entry with no `models` as the whole entry, so the route breaks for that role there.

Seats in those trees are launched seats (`--launched-by`): a setup error gives `SETUP|broken|go`, and they go on.
To keep this small, a repo moves its values into the role entries only once its trees run v0.4.0 or later (the
migration is `manual:` in v0.4.0, §13).

## 7. Required reads from config (#145)

### The command

```
aos-read-protocol.py <role skill> [--launched-by <role>] [--harness <h>] [--t3 yes|no]
                     [--list] [--page N] [--max-chars N] [--as <signature>] [--preview]
```

Every run prints the role's required reads in full and registers the seat. There is no index mode: the page cap
replaces it.

- `--harness claude|codex|grok|antigravity` and `--t3 yes|no` replace detection. Order: a flag, then an env var
  (`AOS_RUNTIME`, `AOS_T3`), then detection. An unknown harness is a usage error (exit 2) that lists the names.
- `--list`: the resolved entries and the source of each (`built-in`, `config.json *`, `config.json <role>`), with no
  text.
- `--page N`: page N. `--max-chars N`: the page cap (default 25000, under Claude Code's 30 K Bash output limit).
- `--as <signature>`: also write this thread's identity record (`aos_seats.py identity set`).
- `--preview`: read-only. It shows what the agent would see. It writes no file, runs no machine migration and
  registers nothing.

### Output

```
RUNTIME|harness=claude|t3=yes
SETUP|…                                      the setup check, as today
SEAT|registered|role=pr-implementer|roleKey=implementer|compactAt=150k|compactMax=180k|autoCompact=true
==> .agents/skills/pr-protocol/SKILL.md#Operations (lines 18-27 of 214)
    18	## Operations
…
==> .aos-pr-skills/runtime/claude-t3-pr-implementer-3f9a1c2e.md (44 lines)
…
==> docs/testing.md#Checks before a push (lines 88-131 of 240)
…
READ|done|files=<n>|chars=<n>
```

- Line numbers are in the `read-files` form.
- A page that is cut ends with `PAGE|<n>/<m>|next=<the same command> --page <n+1>`, at a line boundary. A single line
  longer than the cap prints alone on its page. Page 2 and later print no `SETUP|` and no `SEAT|` line, and do no
  writes. The last page ends with `READ|done`.
- A missing file or heading: `READ|missing|<entry>|<why>`, and the run goes on. Exit stays 0. `aos-setup.py check`
  reports it.
- With `--preview`: `SEAT|preview|…` with the values a real run would register, and `MIGRATE|due|<id>|machine|<what>`
  for a machine migration that is due.
- With no session id (`aos_runtime.session_id()` empty): `SEAT|none|no session id`, and the run goes on.

### Entries

- `"<path>"`: the whole file. The path is from the repo root.
- `"<path>#<heading>"`: from the Markdown heading with that exact text (any level), to the line before the next
  heading of the same or a higher level.
- `"@runbook"`: the role's runbook. The script writes it as today
  (`<aos dir>/runtime/<harness>[-t3]-<role>-<hash8>.md`: the harness's opening part, the T3 opening part under T3,
  one `## OP|` section per op in the role's row of the Roles table, `## TOOLS`, `RUNBOOK|end`) and prints its text
  under a header with its path.
- Entries print in list order. A repeated entry prints once.
- **Never list the agent instructions file** (the file `AOS_DOC_AGENTS` names, or `CLAUDE.md`): the harness loads it
  in every session. `lint` and `aos-setup.py check` give a note for it. `install.md` says to leave out the files it
  imports too.

### Built-in lists

The Roles table in pr-protocol `SKILL.md` loses its references column. Its ops column stays: the ops decide what the
runbook holds. Each role's built-in list goes in the built-in role entry in `aos_models.py`. Rule for each list:

1. The pr-protocol `SKILL.md` sections the role's skill cites, plus `Operations` (what `OP|` means).
2. The references the role needs. Today's references column is the start. The build checks each one against the
   role's skill and keeps it only when the skill relies on it.
3. `@runbook` last.

The implementer's list:

```json
[".agents/skills/pr-protocol/SKILL.md#Operations",
 ".agents/skills/pr-protocol/SKILL.md#Script lines",
 ".agents/skills/pr-protocol/SKILL.md#Signatures",
 ".agents/skills/pr-protocol/SKILL.md#Posting a tag",
 ".agents/skills/pr-protocol/SKILL.md#The PR plan",
 ".agents/skills/pr-protocol/SKILL.md#Compaction",
 ".agents/skills/pr-protocol/SKILL.md#Deviation",
 ".agents/skills/pr-protocol/SKILL.md#Formatting",
 "@runbook"]
```

That is about 7 K characters with the runbook, against about 19.5 K today (all of `SKILL.md`, `tags.md` and the
runbook). `tags.md` goes: the implementer posts only `hold`, `finding-ack` and `hold-clear`, through `aos-tag.sh`,
which builds and checks the comment.

**The extra ops.** Some rows of the Roles table have ops their skill does not cite: the designer's `message-seat`,
the coordinator's `watch-pr`, the review owner's `background` and `watch-pr`, work-on-issue's `message-seat` and
`start-seat`. The build keeps an op when the role's skill or one of its required reads cites it, and removes it
otherwise.

**A guard against cutting too much.** When a role's skill cites pr-protocol `SKILL.md`, "X", the role's list must hold
that section, or the whole file. A test checks the built-in lists. `aos-setup.py check` checks a repo's lists:
`SETUP|reads|note|<role> cites "<X>"; its requiredReads leave it out`.

### Registration

A run that is not a preview writes this session's seat record (the record the hook reads): `role`, `roleKey`, the
compaction values, the nudge settings (§10), `thread`, `session`, `cwd`, and `source: "read-protocol"`.

- **Only seat roles register.** A role of kind `read` in `ROLES` (`review-reader`, `security-reader`, `council`,
  `reader`, `security-slice`) prints `SEAT|none|read role` and writes nothing. An `Agent` subagent shares its parent's
  session id. Its parent may have no record yet (the owner's own session, or a seat with no role skill). If the read
  registered, the parent's session would become a review reader, and the hook would send it compaction notices or
  queue `/compact` there. A read in its own thread still registers as today: it loads `pr-review-subagent` with the
  Skill tool, and the hook (which skips subagent events by `agent_id`) sets its role.
- When the record already holds another role, the run changes nothing and prints `SEAT|kept|role=<that role>`.
- A role skill loaded with the Skill tool still registers through the hook, as today.

**The hook falls back to the identity record.** At `stop` with no seat record, the hook reads this thread's identity
record. When it names this session, the hook registers the seat from its `skill`. So a seat that only ran
`aos_seats.py identity set` gets its compaction too.

### First action

Each role skill's First action becomes one line, for example:

> **First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-implementer` (your brief adds
> `--launched-by`), and read its output. On a `PAGE|…|next=` line, run the next command.

The seat brief's second line (`runtime/*.md`, `OP|start-seat`) and the hook's notices (on a skill load and after a
compaction) name the same command. "Read each file it lists, whole, with your Read tool" goes everywhere.

### `--help`

The help gives the usage above, one line per flag, and at the bottom:

```
Reads env:  AOS_RUNTIME, AOS_T3 (detection), T3CODE_THREAD_ID, CLAUDE_CODE_SESSION_ID (thread and session ids),
            AOS_PR_SKILLS_ENV, AOS_SKILLS_DIR, AOS_SEATS_DIR (paths)
Writes (not with --preview):
            ignored setup files in the primary checkout, when a pr-skills update needs them changed
              (aos-skills-migrate.py --machine; it only creates or copies files, and prints MIGRATE| lines)
            <aos dir>/runtime/<harness>[-t3]-<role>-<hash8>.md       the runbook
            <aos dir>/fleet/seats/<session>.json                     the seat record
            <aos dir>/fleet/seats/thread-<hash>.json                 the identity record (--as only)
Exit: 0 printed; 1 unknown role, unsupported role, or a setup stop; 2 usage or a broken read.
```

The build takes the env list from the code. A test checks that each env var the script reads is in the help.

**Files:** `aos-read-protocol.py`, `aos_protocol.py`, `aos_models.py` (built-in role entries, merge, lint, hash),
`aos_seats.py`, `aos_hook.py`, `pr-protocol/SKILL.md` (the Roles table; the opening "Read all of this file, then each
file … lists" becomes "Your required reads come from `scripts/aos-read-protocol.py <your role skill>`"; "Seat briefs"
drops "only a loaded skill sets the seat's role for the seat hook", because the command also sets it), each role
skill's First action,
`runtime/*.md` (`OP|start-seat` brief line), `references/install.md` ("requiredReads"), `aos-setup.py`.

**Tests:**

- A seat with no Skill load that ran the command gets the compaction notice at `stop` (#145).
- Output over the cap pages with `next=`. Page 2 has no `SEAT|` line.
- A repo entry (`path#Heading`) in `config.json` appears in the output with its line range. A repo list replaces the
  built-in one.
- `"*": { "requiredReads": ["@builtin", "<section>"] }`: the implementer and the director each print their own
  built-in list, their own runbook, then the section. With no `"@builtin"`, both print only the section.
- A repo with no `roles`: the implementer's route is the built-in `"*"` route. A built-in role entry with `models`
  (a role whose route differs from `"*"` today, such as `council`) keeps its own route.
- An entry with no `models` takes its route from `"*"`. `"security-reader"` with only `requiredReads` takes
  `review-reader`'s route. A `compaction`-only change keeps `role_hash()`. A route change in `"*"` changes the hash
  of a role whose entry has no `models`.
- `--preview` leaves the fleet and runtime dirs unchanged.
- One test per harness, with `--t3` yes and no, checks the list and the runbook sections.
- `aos-read-protocol.py pr-review-subagent` in a session with no record: `SEAT|none|read role`, no record written.
- A record with another role: `SEAT|kept`, no change.
- The hook registers from the identity record.
- The cite guard on every built-in list.
- An entry that names the agent instructions file: the note.

## 8. `pr-implementer` (#147)

Keep the required reads (§7) and the process. Remove the spec sweep, the `domain.md` pointer and the build steering.
The model decides how to build.

**Removed:**

- Build step 2's spec sweep (`grep -rl <term>` all the specs) and its `{{AOS_DOC_DOMAIN}}` pointer.
- "Put a new test in the cheapest tier that catches the bug".
- "A subagent may check the PR body's claims before you build."
- The "Turns" paragraph. #148 moves that rule to the hook and the repo instructions (§10).

**Added:** "Check the PR body's claims against the code. The PR and its brief name the design to build. Do not search
other specs."

**The new text:**

````md
---
name: pr-implementer
description: >
  Use when you are the implementer for an assigned PR in the PR fleet —
  building to its draft scope, pushing commits, marking it ready for review,
  or answering review findings on your own PR thread.
---

# PR Implementer

## Overview

Build one PR to its draft scope, mark it ready, and stop. Each fix round is a fresh turn: your dispatcher wakes you
with finding ids; read the findings on the forge.

**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-implementer` (your brief adds `--launched-by`),
and read its output. On a `PAGE|…|next=` line, run the next command. Scripts: `../pr-protocol/scripts/`.

**Announce at start:** "I'm using the pr-implementer skill."

## Setup

1. Mint the signature `<id>[pr-implementer|<model>:<effort>]@<machine>`. Export `AOS_AGENT` and
   `AOS_SKILL=pr-implementer` only in a shell call that posts or writes. Under T3, record them once now
   (`../pr-protocol/scripts/aos_seats.py identity set '<signature>' pr-implementer`) and leave them out of reads; with
   no T3, export them in every fleet command (pr-protocol SKILL.md, "Script lines", #118).
2. Arm no monitor: a monitor holds your hand-back until it ends.
3. One PR at a time.

## Build

1. Read the draft PR's body and thread once.
2. Check the PR body's claims against the code. The PR and its brief name the design to build. Do not search other
   specs.
3. Build on the PR's branch. When a linked issue has a `From: <file>` line ({{AOS_DOC_ISSUE_TRACKER}}, "Backlog
   files"), delete the quoted line from that file in this PR.
4. Run the checks in {{AOS_DOC_TESTING}}, "Checks before a push", in the foreground. Quote each result line.
   Run no more than that section and "Test economy" allow: a whole suite on a push loads every other seat.
   Follow {{AOS_DOC_TESTING}}, "Running a suite" and "Reporting a run", and "Move and rename PRs" when tests
   moved. Never background the full suite. Push each commit once its checks pass: a draft with only its opener commit
   reads `NOSTART` at 45 minutes.
5. Put a closing keyword (`Closes`, `Fixes`, `Resolves`) only on the body's link lines. In prose write "see #<n>",
   never "fix #<n>", "fixes #<n>" or "closes #<n>": the forge reads those as a close.
6. Push the last commit. On that head, run the PR body's `Test plan:` line (`../pr-protocol/SKILL.md`, "The PR
   plan"); quote each result line. No such line: {{AOS_DOC_TESTING}}, "Test economy". Your diff reached a
   higher class than the line says: run the higher plan, and say so in your stop line.
7. Run `../pr-protocol/scripts/check-closing-intent.sh <pr> --expect "<the issues the PR closes>"` and fix what it
   names. Then `gh pr ready`, and Stop.

A decision you cannot make goes in your report as NEEDS_CONTEXT, never on the thread (nobody routes it).

## Fix rounds

Post every act with `../pr-protocol/scripts/aos-tag.sh <pr> <action> --body-file <f>` (`--head`, `--ids`).

1. Post `action=hold` before touching anything.
2. `git switch <the PR's branch>` ("Resumed turns", below).
3. Fix, rerun the Build step 4 checks, and push. A defect this PR's own change caused goes in a separate commit
   that names that change.
4. Post `action=finding-ack` with `ids=` (the forge comment ids you answered) and `head=`.
5. Post `action=hold-clear` with `head=`.

Ack a reviewer's fix commit only after reading its diff; name its sha. Every `head=` is `git rev-parse HEAD`, pasted.

**Resumed turns.** Your last turn ended detached ("Stop"). Before any commit in a resumed turn (a fix round, a
conflict merge, a stack base merge), run `git switch <the PR's branch>`. When git says another worktree holds the
branch, stop and say so: that seat owns the PR.

Never merge another PR's branch into yours, except a stacked PR's own base (before you build, and for a conflict).

**Conflict the merger reopened:** ONE merge commit of the PR's OWN base on top of the signed-off head:

```sh
B=$(gh pr view <pr> --json baseRefName --jq .baseRefName)
git fetch -q origin "$B"
git merge "origin/$B"
```

1. Resolve, `git add <the conflicted paths>` (never `-a`), commit. Nothing else: that shape earns a resolution
   verify instead of a round.
2. When main touched a file this PR renamed, grep the new path for the old name before you commit.
3. In the `hold-clear`, paste every path `git diff-tree --cc --name-only <merge>` prints, marked resolution or
   carried.

Self-review is running the checks; never a review subagent.

## Handoff

After every push and round, append to `$(../pr-protocol/scripts/aos-workspace.sh <pr>)/handoff-pr-implementer.md`:
done, head, next step, open questions.

## Context

After a seat notice (past your role's `compactAt`), compact in place (#71). The same seat takes the next round.
- At ready or the end of a fix round: finish "Stop" first (push, `git switch --detach`). Append to your handoff, do
  `OP|compact` (pr-protocol SKILL.md, "Compaction"), and add `context=<n>k compacted` to your stop line.
  When the hook says it queued `/compact` itself, do not queue a second: append and stop with the same line.
  When the section says this session cannot compact itself, add `context=<n>k not-compacted` instead.
- The compaction could not be queued: add `context=<n>k over-compact-at` instead. A fresh implementer takes the next
  round.
- Mid-build: push what passes, append to your handoff, then compact.
- A resumed turn after a compaction: read your handoff first, then do what the resume asks. The harness keeps the
  skill text in context: do not load the skill again with your skill loader; work from the text you have.

## Stop

Stop at ready and at the end of every fix round, with nothing running. After the last push of every turn, run
`git switch --detach`, so the next seat can check out the branch. Report one line: PR, head oid, state, each check's
result line; plus one line per deviation (pr-protocol, Deviation).

**Run end** (#103). When the runtime gives your last message to your parent, do not also send it to your parent as a
message. Send a message during a run only for a question or a blocker that cannot wait.

Never end a turn on a plan or a "next:" line (#84). Nobody reads it as a wake: no PR or push shows on the sweep,
so the seat sits idle. End a turn only on one of these: a push, an opened or ready PR, a reported blocker
(BLOCKED or NEEDS_CONTEXT), or a named long run with its ETA. You know the next step: do it in this turn.

## Never

- Force-push after the PR opens; it orphans every standing `head=`.
- Ack a finding you have not read to its end.
````

**Check:** the `pr-coordinator` implementer brief template names the spec and its sections when there is one. The
build checks it and adds the line if it is missing. `{{AOS_DOC_DOMAIN}}` stays in the skills that still cite it
(designer, coordinator, review). `test_doc_tokens`, `test_literal_refs` and `test_skill_paths` pass.

**Files:** `pr-implementer/SKILL.md`, `pr-coordinator` (brief template, if needed).

**Tests:** a text test: `pr-implementer/SKILL.md` has no `grep -rl`, no `AOS_DOC_DOMAIN`, and has the
"Do not search other specs" line.

## 9. Starting agents: the runtime decides the tool (#144)

**Problem.** Our runtime parts map each `PICK|` line to a tool (`PICK|t3` → `delegate_task`). T3's own prompt gives
another rule (the native subagent tool for the same provider and settings it can set; `delegate_task` otherwise).
When the two conflict, the agent follows one, and the digest calls it a deviation. Restating a runtime's rule also
goes stale when the runtime changes.

**Rule for the skill text.** Say only what the fleet knows, and leave the choice of tool to the runtime:

- **What to start:** `pick`'s model, effort, options and instance.
- **The brief:** its first two lines, "Read-only: change no files, post nothing." for a read, the PR and head.
- **What to record:** the id each seat or read returns, so a later round or a stop can find it.
- **A fleet fact that changes a runtime default**, in one line with its reason (for example: "This machine's T3 reads
  the forge as the seats' own account, so a T3 PR watch does not wake on their comments: watch with
  `pr-thread-watch.sh`.").
- **A route the runtime cannot serve:** start nothing, and say so, as for a `NOTE|`.

**Removed:**

| Where | Text that goes |
| :--- | :--- |
| `runtime/t3.md`, `OP\|start-read` | The `PICK\|t3` → `delegate_task` steps, the `delegate_task` fields, "Read the answer with `task_status`", and "Resume a T3 child" with `t3_thread_send`. |
| `runtime/t3.md`, `OP\|start-seat` | The per-line tool mapping. The facts stay: the full thread id form T3 needs for a send, a tree of its own for a child seat that builds, titles, `clientRequestId`, and that the owner's fleet setup asks for top-level seats (director, coordinators). |
| `runtime/claude.md`, `OP\|start-read` and `OP\|start-seat` | The `Agent` tool steps and `subagent_type` choices. The facts stay: never `fork` (it carries your whole context), a kept reader pays only with a 1-hour subagent cache, an `Agent` subagent cannot be compacted, a background subagent ends with this session. |
| `references/models.md` | "under T3 a read never runs on your own harness (`PICK\|harness`), only as a T3 child (#91)". The Picks table says what each line names, not which tool starts it. |
| `pr-review-owner/SKILL.md`, Setup 2 | The `sleep 5` loop. New: "Your reads answer in your turn, or as a wake: your runtime says which." |
| `pr-review-owner/SKILL.md`, round 3 | "Every later round RESUMES each round-1 reader". New: "A later round resumes a reader when your runtime can, else starts a fresh one with the Resume block." |
| `pr-review-owner/SKILL.md:133` | "Wait for it in-turn (`gh pr checks <pr>`, polled)". It points to `OP\|watch-pr`. |

`OP|watch-pr` keeps the polled script watch as a fleet fact with its reason (above). The `generic.md`, `codex.md`,
`grok.md` and `antigravity.md` sections get the same sweep.

**`pick`.** `route_line()` gives a read a native line (`PICK|harness`, with `slug` and `effort`) when all of these
hold:

- the route is on the caller's own T3 instance;
- the model is in this machine's `harnessModels` list for the caller's harness;
- the route's T3 options hold only `effort`.

Any other read gets `PICK|t3`. A seat always gets `PICK|t3` under T3. Today a read gets the native line only on the
caller's own model, which is why review reads on another model of the same instance got `PICK|t3`. The line names
where a model can run. The runtime still picks the tool.

**Files:** `runtime/t3.md`, `runtime/claude.md`, `runtime/generic.md`, `runtime/codex.md`, `runtime/grok.md`,
`runtime/antigravity.md`, `references/models.md`, `pr-review-owner/SKILL.md`, `aos_models.py` (`route_line`).

**Tests:**

- `pick review-reader` under T3: same instance and same model; same instance, another model in `harnessModels`; the
  same with an option other than `effort`; another instance; another provider. The first two print `PICK|harness`,
  the rest `PICK|t3`.
- A text test: in every runtime file, no line in `OP|start-seat` or `OP|start-read` that names a `PICK|` kind also
  names a subagent tool (`delegate_task`, `Agent`, `spawn_agent`, `SendMessage`, `task_status`, `t3_thread_send`).
- A text test: no `sleep` loop in `pr-review-owner/SKILL.md`.

## 10. Read batching: a hook nudge (#148)

Prose alone did not change seats: `read-files` was called twice in 13.5 hours.

### The config

A top-level `nudges` key. It is not under `tools`: an older `lint` refuses an entry in `tools` that has no `run`, and
it ignores an unknown top-level key. The nudge applies to every seat, so it repeats no role key.

```json
"nudges": {
  "read-batch": {
    "off": false,
    "after": 3,
    "gapMinutes": 20,
    "reads": { "kinds": ["read", "search"],
               "shell": "^\\s*(cat|sed -n|head|tail|grep|rg|ls|wc|git (show|diff|log|blame)|type|findstr|Get-Content|Select-String)\\b" },
    "text": "Batch independent reads in one call: `read-files a.ts:10-80 b.ts`, or parallel tool calls."
  }
}
```

- The built-in entry is the one above. A repo entry replaces it key by key. `"read-batch": null` or `"off": true`
  turns it off.
- `reads` uses neutral kinds, not tool names: each adapter maps its tools to `read`, `search`, `shell`, `edit` or
  `other`. Claude Code: `Read` → `read`; `Grep`, `Glob` → `search`; `Bash` → `shell`.
- `shell` is a regex on the command. Before the match, the core removes:
  - redirections that write nothing: `2>/dev/null`, `>/dev/null`, `&>/dev/null`, `2>nul`, `>nul`, `2>&1`, `1>&2`;
  - one leading `cd <path> &&`.

  After that, a command with a write (`>`, `>>`, `tee`) never counts. So `cat f 2>/dev/null`, `grep x f 2>&1` and
  `cd d && cat f` count as reads, and `cat f > g` does not.
- **Known limit:** other compound commands (`a; b`, `a | b`, `a && b` with no `cd`) are matched on their first
  command only. A chain such as `cat f | head` counts as a read, and `echo x && cat f` does not. The nudge only gives a
  hint, so a wrong count costs at most one extra or one missed hint. The digest metric uses the same rule.
- `lint` checks the types, and that `shell` compiles.

### The count

- A batch counts as a single read when it holds exactly one call and that call is a read (a `read` or `search` kind,
  or a `shell` command that matches).
- A single read adds 1 to `readRun` in the seat record. Any other batch sets `readRun` to 0.
- When `readRun` reaches `after` and `lastNudge` is at least `gapMinutes` old: the hook adds `text` as context once,
  sets `lastNudge` and sets `readRun` to 0.
- It never nudges on every call: at most once per `gapMinutes` per seat.
- Only seats with a seat record count (a role registered by a skill load or by §7). The nudge does not need T3: the
  T3 check stays on the compaction events only.

### Hook events

- `tool-batch`: one batch with all its calls. Claude Code: `PostToolBatch`.
- `tool`: one call, for a harness with only a per-call hook. With a turn id in the input, the core groups the calls by
  it. With none, the core cannot tell a parallel call from a single one, and the read nudge stays off for that
  harness. It never nudges on a guess.

Settings entry for Claude Code (`.claude/settings.json`, `hooks`):

```json
"PostToolBatch": [
  { "hooks": [ { "type": "command",
                 "command": "\"${CLAUDE_PROJECT_DIR:-.}/.agents/skills/pr-protocol/scripts/aos-seat-hook.py\" --harness claude tool-batch",
                 "timeout": 5 } ] }
]
```

`install.md` gives the minimum Claude Code version for `PostToolBatch`. The build finds it and checks that an older
version does not refuse the settings file.

### The repo-instructions line

`pr-setup` proposes one line for the repo's agent instructions file ({{AOS_DOC_AGENTS}}). The repo picks the wording
and any emphasis:

> Batch independent reads: one call for several files or ranges (`read-files`), or parallel tool calls. Do not read
> one file per turn.

### The digest

`analyze_fleet.py` adds the read-chain metric per role: the share of turns in runs of 3 or more single read-only
turns. The #151 release check uses it.

**Files:** `aos_hook.py`, `aos_hook_claude.py`, `aos_models.py` (built-in `nudges`, merge, lint), `aos_seats.py`,
`pr-setup/SKILL.md`, `references/install.md`, `pr-session-analyze/scripts/analyze_fleet.py`.

**Tests:**

- Three single reads in a row: one nudge. A fourth: none (the gap). A parallel batch between them resets the run.
- A `shell` read with `>`: not a read.
- `off: true`: no nudge.
- `tool` events with no turn id: no nudge.
- The digest metric on a fixture.

## 11. One channel per report (#141, point 1)

The `lane-report` is the record. A message to the director only wakes it.

- `pr-coordinator/references/board-mode.md`, "Reports": "Post the `lane-report`. Send the director a message only for
  urgent news, as one line: `lane-report <comment id>: <the urgent point>`. Never repeat the report's text in a
  message." `aos-tag.sh` prints the comment id.
- `pr-director` "Messages": "Ask seats for reports on the board, not by message. A standing report order goes on the
  board too."

**Files:** `pr-coordinator/references/board-mode.md`, `pr-director/SKILL.md`. **Tests:** a text test for the one-line
form.

## 12. The ruler takes the `"*"` compact point (#119)

The built-in role entries (§6) give `ruler` no `compaction`. The ruler takes the `"*"` default (150 K), close to its
measured best point (about 140 K). A repo can still set its own.

`pr-director/references/seats.md` (the ruling-seat launch: "the `ruler` role has its own effort and compact point")
becomes "the `ruler` role has its own effort; its compact point is the `"*"` one unless the repo sets one".
`pr-ruler/SKILL.md` and `install.md` name no 100 K value, so they do not change.

**Tests:** `test_aos_models.py`'s ruler test (it asserts `compaction(None, "ruler")["compactAt"] == 100_000`) asserts
the `"*"` value. A repo `ruler` entry, top-level or in the role entry, still wins.

## 13. Release notes

### `CHANGELOG.md`, `## v0.4.0`

**Breaking:**

- The built-in `ruler` compact point is the `"*"` one, `150k` (was `100k`). (#119)
- `aos-read-protocol.py` prints the required reads in full, from `config.json`. It no longer prints a `READ|<path>`
  index. Every role skill's First action and every seat brief's second line changed. (#145)
- The implementer's built-in required reads are sections of pr-protocol `SKILL.md` and the runbook, not all of
  `SKILL.md` and `tags.md`. Other roles' lists follow the same rule. (#145)
- New hook entry for the read nudge, `PostToolBatch` (settings snippet in §10). A repo that leaves it out gets no
  nudge. (#148)
- The director no longer starts a fresh session at rotation: it compacts. (#140)
- Under T3, a read on the caller's own instance with a model the native tool can run gets `PICK|harness`. The runtime
  parts no longer say which tool starts an agent. (#144)
- `pr-implementer` no longer has the spec sweep or the build steering. (#147)
- A manual `/compact` less than 10 minutes after a compaction, on a context below `compactAt`, is blocked. (#150)

**Interface:**

- `aos-read-protocol.py`: `--harness`, `--t3`, `--list`, `--page`, `--max-chars`, `--as`, `--preview`; the lines
  `SEAT|registered`, `SEAT|kept`, `SEAT|preview`, `SEAT|none`, `PAGE|`, `READ|missing`, `MIGRATE|due`. (#145)
- `config.json`: `requiredReads` (with `@runbook` and `@builtin`) and `compaction` in role entries; a role entry with
  no `models`; top-level `nudges`. (#145, #148)
- Seat records: `pid` and `pidStart`, `lastCompactAt`, `autoQueuedAt`, `readRun`, `lastNudge`. (#140, #150, #148)
- `config.local.json`: `seatHook`. Env: `AOS_SEAT_HOOK_LOCAL`, `AOS_COMPACT_GUARD`. (#149, #150)
- `aos-seat-hook.py --harness <h>`; events `tool-batch`, `tool`, `post-compact`. (#148, #150)
- `board.py watch`: `WATCH-EXIT|instrument|…`, `last_error=` on `--status`. `board.py sweep`: `SEAT|duplicate`.
  `pr-sweep.sh`: `SKILLS|stale`. (#142, #140, #149)

**Fixed:** #143 (deviation matching, UTC header), #150, #142, #140, #149.

### `MIGRATION.md`, `## v0.4.0`

- manual: add the `PostToolBatch` hook entry to `.claude/settings.json` (#148), and pass `--harness claude` in the
  other entries (optional).
- manual: add the read-batching line to the agent instructions file, if wanted (#148).
- manual: a repo that wants the old ruler point sets it in the top-level form, `"compaction": { "ruler": {
  "compactAt": "100k" } }`, not in the role entry: a tree on v0.3.0 or older would take a `ruler` entry with no
  `models` as its whole route (§6, "Older checkouts") (#119).
- manual: a repo may move its top-level `compaction` into the role entries once its trees run v0.4.0. The next tag ships
  migration `0004-roles-compaction` (`auto:`) for this (#145).
- manual: a repo may set `requiredReads` per role (#145).
- manual: tell each seat in a worktree on an older tag to merge main (`SKILLS|stale`, #149).
- manual: end any second director session in a thread by hand (`SEAT|duplicate`, #140).

## 14. Build order

One PR per item or small group. Each PR closes its issue, has its tests, and runs the full suite before ready. #151's
checkboxes follow the merges.

1. #143.
2. #150, with the hook restructure (§2).
3. #142.
4. #140.
5. #149.
6. #145 with §6.
7. #147.
8. #144.
9. #148.
10. #141 point 1 and the ruler change (§12).
11. The release PR: `CHANGELOG.md`, `MIGRATION.md`, then the tag `v0.4.0`.

## Open points

- The minimum Claude Code version for `PostToolBatch` (§10): the build finds it.
- #142's exact cause: the build reproduces it first (§3).
- Which extra ops in the Roles table stay (§7): the build decides each by the cite rule.

## Review decisions

Settled with the owner before this draft:

- The runtime decides which tool starts an agent. The skills say only fleet facts, each with its reason (#144).
- `aos-read-protocol.py` always prints the required reads, with no `--startup` flag. Everything it prints comes from
  config. `--preview` is the only read-only switch, and `--harness` and `--t3` replace detection.
- The key is `requiredReads`. It never lists the agent instructions file.
- `compaction` and `requiredReads` live in the role entries. `"*"` is the default; there is no separate default key.
  `role_hash()` covers only the resolved route.
- A repo's `requiredReads` replaces the built-in list. `@runbook` stands for the runbook, and `@builtin` for the
  role's built-in list.
- #148 uses `PostToolBatch` and a top-level `nudges` key. The hook has a harness adapter layer and a neutral core.
- The director's fresh session goes (#140).
- The hook runs the newest copy by default, set per machine in `config.local.json` (#149).
- The hook takes no process and no heavy import on the per-batch path.
- The release is v0.4.0, a minor tag: it has breaking changes and new config keys.

Settled in review round 1 (#152):

- Only seat roles register through `aos-read-protocol.py`. A read role prints `SEAT|none|read role` (§7).
- "Live" means the harness process (the hook's parent's parent) still runs, with the same start time. The
  30-minute rule applies only to a record with no `pid` (§4).
- After the hook switches copies, its notices name the tree's `aos-read-protocol.py`. The entry finds each lock with
  `aos_env.lock_file`, loaded under a private module name (§5).
- The seat record code moves to `aos_seatrec.py` (standard library only), and `aos_seats` imports `aos_models` lazily
  (§2).
- The ruler line in `MIGRATION.md` uses the top-level `compaction` form (§13).
- `@builtin` adds to a role's built-in reads, so a repo's `"*"` list need not replace every role's list (§6).
- `board_sync()` and `beat()` errors go into `last_error` but do not count toward exit 3 (§3).
- The read check ignores redirections that write nothing and one leading `cd <path> &&`. Other compound commands are a
  known limit (§10).
- `role_hash()` hashes the resolved route, and an entry with no `models` (`security-reader` too) takes its route from
  the next entry in the fallback order (§6).
- The `PreCompact` block was tested on Claude Code 2.1.339 with no T3. The build repeats it with a `/compact` that T3
  queued (§2).

Settled with the owner after review round 2:

- Every module this release creates or rewrites runs on Linux, macOS and Windows. A faster path for one platform
  needs a standard-library fallback. Existing POSIX-only code goes to a separate issue ("Platforms").

Settled in review round 2 (#152):

- The route's fallback order ends in the built-in `"*"` entry, so a built-in role entry with only `requiredReads`
  still resolves a route (§6).
- macOS reads the harness process with `libproc` through `ctypes`. A record with no `pid` is "unverified": it is
  reported, but it never stops Resume or a compaction (§4).
