# Harness rules

- Stop a seat with the harness's stop tool (Claude Code: `TaskStop`).
- Export each role variable in every shell call that needs it.
- **Long watches.** A background command stops at the harness's longest timeout: 2 h under Claude Code. Run a
  watch script (`pr-sweep.sh`, `pr-thread-watch.sh`) at that timeout. With `--poll`, it ends on its own first, at
  `--lifetime-m` minutes (default 115). Its last line is then `WATCH-END|rearm|state=<file>`.
  1. On that line, run the same command again in the background, as a tracked task. Never use `nohup`.
  2. The harness stopped it with no such line: arm it again the same way.

  `board.py watch` ends on its own heartbeat (pr-director `references/seats.md`, "The watch").
- **Waits (#72).** Each failed wait costs a turn at full context.
  - Never start a command with `sleep` (`sleep 60; gh pr checks`): the harness blocks it. To wait for a condition,
    loop on the check: `until <check>; do sleep 5; done`, in the foreground or as a Monitor.
  - `t3_background_wait` takes `taskIds: ["<id>"]`, an array, never `taskId`. Pass only the id of a background
    command or a Monitor that you started. Never pass an Agent, Workflow or `delegate_task` id.
  - Before you call it, check that the task still runs. When its done notice has come, or its output file shows it
    ended, read the output. Do not wait on it: T3 refuses with `None of these IDs is running`.
- **Reading a script's lines.** A wrapper on `PATH` (a `uv` shim, a spinner) can print a carriage return on stderr
  ahead of a script's first line. Trim each line before you match it, and decide by the exit code where the script
  gives one.
- **Watching under T3.** A T3 watch (`watch_pull_request`) wakes on PR comments and reviews, CI results on the
  current head and merge conflicts. It never wakes on a push alone, a label, or a comment by T3's own forge account.
  Use it only when the machine's local notes say T3 reads the forge as an account the seats do not post as. Otherwise
  never use it, `unwatch_pull_request` any that runs, and watch with the scripts.
  - Only a top-level thread can watch. A subagent uses the scripts (`references/lifecycle.md`, "Watching") or leaves it
    to its parent.
  - The watch stays on. Call it again only when a wake says it stopped (after 10 comment-only wakes in a row).
  - A wake with only your own post needs no action.
  - To wait on a label, run `pr-thread-watch.sh`. A coordinator's only watch is `pr-sweep.sh`; the director's is
    `board.py watch` (it never calls `watch_pull_request`).
  - Call `unwatch_pull_request` before you hand the work back.
- Under T3 (`T3CODE_THREAD_ID` set), link every PR you open, drafts too.
- **Seats and reads.** Under T3, start a child seat with `delegate_task`: a role skill that runs many turns or posts
  to the forge (implementer, review owner, merger, designer). Continue it with `t3_thread_send`, `mode: auto`.
  Never `mode: steer`, not even for a correction: it fails with `thread_not_sendable` once the child's turn ends,
  and `auto` steers a turn that still runs (#72). A read answers once and posts nothing (a reader, a review
  subagent, a council member): run it with the `Agent` tool in the foreground. Put parallel reads in one message.
  - **The brief's first line names the skill (#72).** Every seat brief, and every brief file it points to, opens
    with `Use the <role> skill.` (for example `Use the pr-merger skill.`). The seat loads it with the harness's skill
    tool, not by reading `SKILL.md` as a file: only a loaded skill sets the seat's role for the seat hook (its
    compaction notices). Read the file only where the harness has no skill tool. A seat with no role skill (a probe,
    a one-off run, a release): its first line names the repo policy doc to read first (`docs/agents/testing.md` for
    a suite run).
  - At dispatch, record the full thread id `delegate_task` returns in your handoff. Send only to that id. Its form:
    `thread:delegated-task:command%3Amcp%3A<cmd>%3Adelegate-task%3A<uuid>`. T3 refuses a short form
    (`delegate-task:<uuid>`, `delegated-task:<uuid>`) with `thread_not_found`.
  - A send to a child whose task finished starts a new task in it. Never send to a retired seat: start a fresh
    seat instead.
- **`T3|` lines.** Scripts cannot change a thread. `t3-thread.py`, `aos-claim-issue.py`, `create-worktree.sh` and
  `pr-merge-land.sh` print `T3|<verb>|<thread>[|<text>]`. Run each, in order, through the MCP tool `t3-thread.py`'s
  header names. The last field runs to end of line.
- **Settling.** If the project's T3 setting settles threads on merge, merging a thread's last linked PR settles it
  (it can lose background commands). `pr-merge-land.sh` first runs `t3-thread.py guard`.
  - It stops with a `T3|pin` line: run it, then merge again. The pin stays until `done`.
  - It stops with advice and no `T3|` line: stop the batch and report the `GUARD|stop` line to the user (turn the
    setting off or set `AOS_SETTLE_GUARD`). Pass `--settle-ok` only when this merge ends the thread's arc.
- **Worktree cleanup** (T3 0.1.11, `storageCleanup` in T3's settings). T3 removes a thread's tree when the PR whose
  head branch is the thread's branch merges, when the thread was settled `worktreeSettledAfterDays` ago (at once
  when the tree has no commits beyond main), or after `worktreeAfterDays` idle. A child thread counts as settled
  when its parent is. A PR link does not count. T3 keeps a tree that is dirty, detached ("no branch"), busy, or has
  an open terminal. When set (both keys are optional), `AOS_DONE_PRUNE` (`t3-thread.py done`) and `AOS_MERGE_REAP`
  (`pr-merge-land.sh`) remove a detached one when it is clean, idle and merged; they also keep a dirty or busy tree.
  - An implementer's tree ends each turn detached (pr-implementer, "Stop"), so T3 keeps it after its PR merges. Set
    `AOS_DONE_PRUNE` or `AOS_MERGE_REAP`, or remove the tree by hand.
  - A seat that owns no PR of its own (review owner, merger) settles its own thread last, when its arc or batch ends:
    `t3_thread_organize`, action `settle`, its `T3CODE_THREAD_ID`.
- **Done.** A top-level thread runs `AOS_SKILL=<your skill> t3-thread.py done "<status>"` once, when its arc is done,
  and runs its `T3|` lines. Subagents never run it.
  - `REPORT|missing`: write the session report (pr-session-report), then run `done` again.
  - `REPORT|unfinished|<role>|<path>|…`: fix the listed problems in that file, then run `done` again.
  - `--no-report` only when the owner said to skip the report.
  - `AFTER|unpin|<thread>|…`: if the `T3|unpin` call before it succeeded, run `t3-thread.py unpinned <thread>`. It
    deletes the pin record. After a failed unpin, run nothing: the record stays.
- **Compaction.** A seat compacts by sending `/compact` to its own T3 thread. The optional seat hook
  (`scripts/aos-seat-hook.py`, `references/install.md`) gives a notice at the role skill's `aos-compact-at`. When
  a role skill loads, and after each compaction, it also names `scripts/aos-read-protocol.py <role>` (#75). Repo rules:
  `docs/agents/pr-seats.md`, "Compaction".
  - **When.** After a notice, at a safe point (end of a wake, between steps). Finish a merge, dispatch or test run
    first. Your skill's "Context" step may say to hand off instead.
  1. Write your handoff or state file: all the next turn needs.
  2. `t3_thread_send` `/compact` with `threadId: $T3CODE_THREAD_ID` and `mode: queue` (`auto` would inject it as
     text). A `delegate_task` child does the same on its own thread. Only this send, and a coordinator's resume of
     an implementer that stopped with `context=<n>k compacted` (pr-coordinator), use `queue`.
  3. End the turn. Next turn: read your handoff first (the director runs Resume).
  - **After a compaction, do not load your skill again (#81).** The harness keeps the loaded skill text in context.
    A second Skill call only spends context. The hook's compaction notice says the same. A fresh session still loads
    the skill once.
  - No seat compacts another. An Agent-tool subagent cannot be compacted.
- **The primary checkout.** It owns the repo's `.git` (`git worktree list | head -1`). Every seat reads the skills,
  the scripts and `<state>/` there, so it holds no work (SKILL.md, "The primary checkout").
  1. There, never edit or add a file, never check out a branch or a commit, and never run `git checkout`, `restore`,
     `reset`, `merge`, `pull`, `stash` or `apply`. Work goes in a worktree (`docs/DEVELOPMENT.md`, "Worktrees").
  2. Allowed there: reads, `git fetch`, `git worktree add|remove`, and gitignored files (such as `<state>/` and
     `CLAUDE.local.md`).
  3. To read a file at another commit, use `git show <sha>:<path>`, never `git checkout <sha> -- <path>`.
  4. `scripts/primary-dirty.sh` names each uncommitted file there, or a branch other than `main`. `pr-sweep.sh` prints
     its `PRIMARY|DIRTY|` line before the PR lines. `matches=origin/main` means the files are already on main.
     With `AOS_PRIMARY_LINK_CHECK` set (#62), a `PRIMARY|NODE_MODULES|` line says that the primary's `node_modules`
     links point into a worktree. `git status` does not show this. The links break when that tree is removed. The
     line's `fix=` names the repair.
  5. On either line, tell the director once (or the owner, with no director). Never clean it yourself: a file can be
     another seat's work.
  6. **Under T3**, with T3's auto-pull on (`defaultAutoPull`), T3 runs `git pull --ff-only` there when the tree is
     clean, on the default branch and behind its upstream: after each merge. A pull can fail after it writes the
     files and before it moves `HEAD`. Then the merge's files show as uncommitted (`matches=origin/main`), and T3
     stops its pulls, because the tree is dirty. Seats then read old skills and scripts there.
- `t3_thread_list` and `t3_thread_search` default to this repo's T3 project; pass `projectId` for another.
