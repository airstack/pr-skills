# Runtime: generic

Your session id and thread id: `.agents/skills/pr-protocol/scripts/aos_runtime.py session` and `… thread` print
them, or `none`.

## OP|start-seat

A seat runs a role skill for many turns and posts to the forge. Start it with your harness's subagent tool, in the
background. It ends with this session: say so when you start it.

**From a pick.** One seat per `PICK|` line of `aos-models.py pick <role>`. `PICK|harness`: pass its `slug` as the
tool's model name, and its `effort`. `PICK|self`: your own model, at its `effort`.
Without T3, a `PICK|t3` line cannot start: start nothing, and tell the user, as for a `NOTE|`.
Act on `NOTE|` and `GAP|` lines as pr-protocol `references/models.md`, "Notes" and "Gaps", says.

1. The brief's first line: `Use the <role> skill.` (pr-protocol SKILL.md, "Seat briefs").
2. Its second line: `Your first action: run .agents/skills/pr-protocol/scripts/aos-read-protocol.py <role> --launched-by <your role>, and read its output.`
3. Name the model and effort from the pick, when the harness takes them.
4. Record the id the tool returns in your handoff. You need it to message or stop the seat.

A seat that must outlive this session, or start other seats, needs T3.

## OP|start-read

A read answers once and posts nothing (a reader, a review subagent, a council member). Start it with your harness's
subagent tool, read-only, in the foreground. Start parallel reads in one message. Name the model and effort, when the
harness takes them. Record its id: a later round resumes it with the harness's message tool, when it has one. With no
such tool, start a fresh read and brief it with what the first one was told and found.

**From a pick.** One read per `PICK|` line of `aos-models.py pick <role>`. `PICK|harness`: pass its `slug` as the
tool's model name, and its `effort`. `PICK|self`: your own model, at its `effort`.
Without T3, a `PICK|t3` line cannot start: start nothing, and tell the user, as for a `NOTE|`.
Act on `NOTE|` and `GAP|` lines as pr-protocol `references/models.md`, "Notes" and "Gaps", says.

## OP|message-seat

This section covers two acts: send a message to a seat, and read a seat.

- **Send:** use your harness's tool that messages a subagent, to the id you recorded at start. A harness with no
  such tool cannot resume a seat: start a fresh seat with the same brief and its handoff file.
- **Read a seat** (is it alive, what did it last say): use the harness's status or output view of the subagent, or
  the answer it returned. Never send a message to read a seat: a send wakes or resumes it.

## OP|stop-seat

Stop the seat with your harness's stop tool, by the id you recorded at start. Then check that it stopped.

## OP|background

Run the command as a background task that the harness tracks: you need its id and a notice when it ends. Never use
`nohup` or a trailing `&`. A background task stops at the harness's longest timeout: run it with that timeout.

- **Long watches.** Run a watch script (`pr-sweep.sh`, `pr-thread-watch.sh`) at that timeout. With `--poll`, it ends
  on its own first, at `--lifetime-m` minutes (default 115). Its last line is then `WATCH-END|rearm|state=<file>`.
  1. On that line, run the same command again in the background, as a tracked task.
  2. The harness stopped it with no such line: arm it again the same way.
- `board.py watch` ends on its own heartbeat (pr-director `references/seats.md`, "The watch").
- To stop a background task: the harness's stop tool, with its id.

## OP|wait

Each failed wait costs a turn at full context (#72).

- Never start a command with `sleep`. To wait for a condition, loop on the check: `until <check>; do sleep 5; done`,
  in the foreground.
- To wait for a background task: check that it still runs. When its done notice has come, or its output file shows
  it ended, read the output. Do not wait on it.

## OP|watch-pr

Watch with the scripts. One PR: `.agents/skills/pr-protocol/scripts/pr-thread-watch.sh --poll 60 <pr>`, in the
background as a tracked task (pr-protocol `references/lifecycle.md`, "Watching"). To wait on a label, use it too.
Stop the watch before you hand the work back.

## OP|compact

Use your harness's command that compacts this session, if it has one. If not, this session cannot compact
itself: write your handoff, end the turn, and
go on. The harness compacts on its own when the context fills. Either way, read your handoff first after it.

## OP|link-pr

UNSUPPORTED: there is no thread to link a PR to.

## OP|settle

There is no thread to settle. At the end of your arc, stop every background task you started, and end with nothing
running. A merge never settles a session here, so `pr-merge-land.sh` runs no settle guard.

## OP|schedule

UNSUPPORTED: this runtime has no scheduled tasks.

## OP|discover

List the models your harness can run: its own list command, if it has one, else its docs. Report each model id as
the harness names it.

## OP|smoke-test

Start one read-only subagent on the route's model, in the foreground, at its lowest effort, with the task "Reply OK". A pass is
the reply `OK`. Any error is a failure: keep its text.
